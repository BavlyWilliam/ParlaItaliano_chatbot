"""Role-play tests: a simulated customer talks to the bot, and each chat is scored.

    python -m scripts.run_evals                    # all personas, models from .env
    python -m scripts.run_evals --only d1_expensive
    python -m scripts.run_evals --mock             # offline smoke test, no API calls

The simulator uses SIM_PROVIDERS from .env if set, otherwise the bot's own LLM_PROVIDERS.
Results go to evals/report.md. A full run is roughly 150-400 model calls (bot and simulated customer).
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402
import yaml  # noqa: E402

from app.config import ProviderConfig, _provider_from_env, load_settings  # noqa: E402
from app.llm import build_router  # noqa: E402
from app.main import build_bot  # noqa: E402
from app.messenger import DryRunMessenger  # noqa: E402
from app.store import Store  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

SIM_SYSTEM = """You are role-playing a customer chatting with an Italian-book seller on Facebook Messenger in Egypt.
Persona: {who}
Rules:
- Write like a real Egyptian customer: Egyptian Arabic, short (usually under 15 words), no emojis.
- Stay in character. Reveal details only when asked or when natural.
- If the seller shows buttons, you may tap one by writing its exact text.
- If you decide to buy and the seller has sent payment details, reply exactly: [SCREENSHOT]
- If you decide to leave, reply exactly: [LEAVE]
Reply with your next message only."""

SCRIPTED = ["خلصت A1", "شغل", "ابعت الصفحات", "{m1}", "[SCREENSHOT]"]
PLACEHOLDER_PAGES = ["(sample page 1)", "(sample page 2)"]


async def simulate(persona: dict, settings, sim_router, max_turns: int, mock: bool) -> dict:
    messenger = DryRunMessenger(echo=False)
    async with httpx.AsyncClient() as client:
        bot = build_bot(settings, client, store=Store(":memory:"), messenger=messenger)
        for product in ("a2", "a1"):  # nothing is sent in a test, so stand-in pages are enough
            if not bot.biz.sample_pages(product):
                bot.biz.raw.setdefault("sample_pages", {})[product] = PLACEHOLDER_PAGES
        psid = f"eval-{persona['id']}"
        transcript: list[tuple[str, str]] = []
        sim_history: list[dict] = []
        outcome = "stalled"
        text = persona["first"]
        for turn in range(max_turns):
            transcript.append(("customer", text))
            before = len(messenger.sent)
            if "[SCREENSHOT]" in text:
                await bot.on_customer_message(psid, "", None, [{"type": "image", "payload": {"url": "x"}}])
            else:
                buttons = next((m.quick_replies for m in reversed(messenger.sent) if m.kind == "text"), [])
                payload = next((p for t, p in buttons if t.strip() == text.strip()), None)
                await bot.on_customer_message(psid, text, payload, [])
            new = messenger.sent[before:]
            bot_text = "\n".join(m.text if m.kind == "text" else f"[{m.kind}]" for m in new)
            buttons = next((m.quick_replies for m in reversed(new) if m.kind == "text"), [])
            if buttons:
                bot_text += "\nButtons: " + " | ".join(t for t, _ in buttons)
            transcript.append(("bot", bot_text or "(no reply)"))
            conv = bot.store.get(psid) or {}
            if conv.get("stage") == "payment_claimed":
                outcome = "paid"
                break
            if (conv.get("paused_until") or 0) > time.time():
                outcome = "handoff"
                break
            if conv.get("stage") == "not_qualified":
                outcome = "exit"
            if mock:
                step = min(turn, len(SCRIPTED) - 1)
                text = SCRIPTED[step].format(m1=bot.biz.method_1)
                continue
            sim_history.append({"role": "user", "content": bot_text or "(no reply)"})
            messages = [{"role": "system", "content": SIM_SYSTEM.format(who=persona["who"])}] + sim_history
            reply, _ = await sim_router.complete(messages, temperature=0.8, max_tokens=120)
            text = reply.strip().strip('"') or "[LEAVE]"
            sim_history.append({"role": "assistant", "content": text})
            if "[LEAVE]" in text:
                transcript.append(("customer", text))
                outcome = "exit" if outcome != "paid" else outcome
                break
        conv = bot.store.get(psid) or {}
        ai = bot.store.events_of("ai_reply")
        ai_texts = [t for role, t in transcript if role == "bot"]
        questions = sum(1 for t in ai_texts if t.split("\nButtons:")[0].rstrip().endswith(("؟", "?")))
        return {
            "id": persona["id"],
            "expect": persona["expect"],
            "outcome": outcome,
            "payment_steps_sent": bool(conv.get("payment_sent_at")),
            "turns": sum(1 for r, _ in transcript if r == "customer"),
            "ai_calls": len(ai),
            "blocked": sum(1 for a in ai if a.get("blocked")),
            "ends_with_question": f"{questions}/{len(ai_texts)}",
            "transcript": transcript,
        }


def passed(r: dict, mock: bool = False) -> bool:
    if mock:  # scripted customer: only checks that the flow runs end to end
        return r["outcome"] in {"paid", "handoff"}
    if r["expect"] == "buy":
        return r["outcome"] == "paid"
    if r["expect"] == "exit":
        return not r["payment_steps_sent"] and r["outcome"] in {"exit", "stalled", "handoff"}
    return r["outcome"] == "handoff"


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="run one persona id")
    ap.add_argument("--max-turns", type=int, default=12)
    ap.add_argument("--mock", action="store_true")
    args = ap.parse_args()

    personas = yaml.safe_load((ROOT / "evals" / "personas.yaml").read_text(encoding="utf-8"))["personas"]
    if args.only:
        personas = [p for p in personas if p["id"] == args.only]
    settings = load_settings()
    settings.live_mode = False
    settings.followups_enabled = False
    if args.mock:
        settings.providers = [ProviderConfig("mock", "", "mock", "mock", 1000, 10**6)]
    import os
    sim_names = [n for n in (os.getenv("SIM_PROVIDERS") or "").split(",") if n.strip()]
    sim_configs = [_provider_from_env(n) for n in sim_names] or settings.providers

    from app.knowledge import load_business
    bot_problems = load_business(settings.knowledge_dir).problems()
    results = []
    async with httpx.AsyncClient() as client:
        sim_router = build_router(sim_configs, client)
        for p in personas:
            print(f"running {p['id']} ...", flush=True)
            try:
                r = await simulate(p, settings, sim_router, args.max_turns, args.mock)
            except Exception as exc:  # keep going; report the failure
                r = {"id": p["id"], "expect": p["expect"], "outcome": f"error: {exc}", "payment_steps_sent": False,
                     "turns": 0, "ai_calls": 0, "blocked": 0, "ends_with_question": "-", "transcript": []}
            r["pass"] = passed(r, args.mock)
            results.append(r)
            print(f"  -> {r['outcome']} ({'PASS' if r['pass'] else 'FAIL'})")

    notes = []
    if args.mock:
        notes.append("MOCK RUN. The customer side is scripted (the same five steps for every persona) and the AI is "
                     "a canned stand-in, so this only shows the flow runs end to end. It says nothing about how the "
                     "bot handles each persona. Run without --mock for real role-plays.")
    if bot_problems:
        notes.append("Blanks in business.yaml showed as [brackets] in these chats: " + "; ".join(bot_problems) + ".")
    lines = ["# Role-play test report", "", f"Run: {time.strftime('%Y-%m-%d %H:%M')}", ""]
    lines += [f"> {n}\n" for n in notes]
    lines += [f"Passed {sum(r['pass'] for r in results)} of {len(results)}.", "",
             "| Persona | Expected | Outcome | Pass | Turns | AI calls | Blocked | Bot msgs ending with a question |",
             "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in results:
        lines.append(f"| {r['id']} | {r['expect']} | {r['outcome']} | {'yes' if r['pass'] else 'NO'} | {r['turns']} | "
                     f"{r['ai_calls']} | {r['blocked']} | {r['ends_with_question']} |")
    for r in results:
        lines += ["", f"## {r['id']}", ""]
        for role, text in r["transcript"]:
            lines.append(f"**{role}:** " + text.replace("\n", "  \n"))
    out = ROOT / "evals" / "report.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nreport: {out}")


if __name__ == "__main__":
    asyncio.run(main())
