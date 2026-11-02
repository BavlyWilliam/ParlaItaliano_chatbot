"""The AI part: builds the prompt, asks the model, and checks the answer before it is used."""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

from .guardrails import check_reply
from .knowledge import Business
from .llm import LLMError, LLMRouter, parse_json_reply

log = logging.getLogger("parla.brain")

STAGES = {"qualifying_level", "qualifying_reason", "qualifying_need", "matching", "closing", "awaiting_payment",
          "not_qualified", "human"}
ACTIONS = {"none", "send_offer", "send_samples", "send_test", "send_payment_steps", "handoff_human", "notify_human"}
LEVELS = {"finished_a2", "finished_a1", "studying_a1", "beginner", "unknown"}
REASONS = {"work", "study", "travel", "school", "concentrix", "italy", "class", "busy", "other", "unknown"}
PRODUCTS = {"a2", "a1", "bundle", "conv", "conv_b1", "concentrix", "italy", "unknown"}
NEEDS = {"speaking", "grammar", "both", "unknown"}

OUTPUT_SPEC = """# Output
Return only one JSON object and nothing else:
{"reply": "<your message in Egyptian Arabic>",
 "stage": "<qualifying_level | qualifying_reason | qualifying_need | matching | closing | awaiting_payment | not_qualified | human>",
 "action": "<none | send_offer | send_samples | send_test | send_payment_steps | handoff_human | notify_human>",
 "level": "<finished_a2 | finished_a1 | studying_a1 | beginner | unknown>",
 "reason": "<work | study | travel | school | concentrix | italy | class | busy | other | unknown>",
 "need": "<speaking | grammar | both | unknown>",
 "product": "<a1 | a2 | bundle | conv | conv_b1 | concentrix | italy | unknown>",
 "note": "<one short English line for the human team>"}
Actions: send_offer once you know their level, their goal and what they need most (speaking, grammar or both), or
when they ask for the price or the packages for the third time. Keep "reply" to one line that sums up their
situation in their own words, the kind of summary they would answer «بالظبط» to, with no question; the code then
sends the right offer (the book package, or sessions one at a time) with its price and its next step. Set level,
reason, need and product with it. If you know the goal but not the need, set the goal and action none: the code
asks the need question. Never write a price yourself in your first two messages of a chat.
send_samples only after they agree to see pages (the code sends the images).
send_test when they want the free written level test or ask for its link; keep "reply" to one short word like
"تمام." because the code sends the test with its link button. Never write a link yourself: links are removed.
send_payment_steps ONLY after they clearly say they want to book or pay («عايز أحجز», «معاكم», «أدفع إزاي») or name
a payment method; keep "reply" to one short line like "جميل جداً." because the code sends the exact amount and
payment details. Seeing the sample pages, «تمام», «لا» or silence are NOT a yes: never ask how they will pay then.
product: bundle = both books (A1 + A2, 8 sessions); conv = conversation sessions A1/A2;
conv_b1 = conversation B1; concentrix = Concentrix interview practice; italy = living in Italy with no basics.
The code quotes the price of the product you set, so set it whenever they say which one they want.
handoff_human as the playbook says. notify_human when they promise to pay later without a time, or give the
student's name and WhatsApp number for the centre."""


@dataclass
class Decision:
    reply: str
    action: str = "none"
    stage: str | None = None
    level: str | None = None
    reason: str | None = None
    product: str | None = None
    need: str | None = None
    note: str = ""
    provider: str = ""
    blocked: list[str] = field(default_factory=list)
    fixes: list[str] = field(default_factory=list)
    ends_with_question: bool = False


def _pick(value, allowed: set[str]) -> str | None:
    value = str(value or "").strip().lower()
    return value if value in allowed else None


class Brain:
    def __init__(self, business: Business, router: LLMRouter, temperature: float = 0.4,
                 max_tokens: int = 600, max_chars: int = 500, tz: str = "Africa/Cairo", max_wait: float = 45.0):
        self.business = business
        self.router = router
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.max_chars = max_chars
        self.tz = ZoneInfo(tz)
        self.max_wait = max_wait

    def system_prompt(self, conv: dict, latest: str) -> str:
        values = self.business.values()
        examples = self.business.pick_examples(conv.get("cell"), latest)
        rendered = "\n\n".join(f"Example ({e.id}):\n{e.render(values)}" for e in examples) or "(none)"
        state = (
            f"stage: {conv.get('stage') or 'new'} | ad cell: {conv.get('cell') or 'unknown'} | "
            f"level: {conv.get('level') or 'unknown'} | reason: {conv.get('reason') or 'unknown'} | "
            f"need: {conv.get('need') or 'unknown'} | "
            f"product: {conv.get('product') or 'unknown'} | samples sent: {bool(conv.get('samples_sent'))} | "
            f"payment details sent: {bool(conv.get('payment_sent_at'))}"
            + (f" (by {self.business.method(int(conv['pay_method'])).name})" if conv.get("pay_method") else "")
        )
        if (conv.get("stage") or "new") == "new":
            state += (
                "\nThis is the first message you see. If it reads like an answer to a question you can't see, "
                "they are probably replying to the private reply sent to their comment, which asked whether they "
                "start Italian from zero or studied before. Continue from there."
            )
        now = datetime.now(self.tz).strftime("%A %H:%M")
        return (
            f"{self.business.playbook_text()}\n\n# What you know\n{self.business.facts_block()}\n\n"
            f"# Conversation state\n{state}\nCairo time now: {now}. Team hours: "
            f"{values['hours_start']} to {values['hours_end']}.\n\n"
            f"# Worked examples (adapt the moves; never copy facts that don't fit)\n{rendered}\n\n{OUTPUT_SPEC}"
        )

    def messages(self, conv: dict, history: list[dict]) -> list[dict]:
        latest = next((h["text"] for h in reversed(history) if h["role"] == "customer"), "")
        msgs = [{"role": "system", "content": self.system_prompt(conv, latest)}]
        for h in history:
            role = "user" if h["role"] == "customer" else "assistant"
            text = h["text"] or ""
            if msgs and msgs[-1]["role"] == role and role != "system":
                msgs[-1]["content"] += "\n" + text
            else:
                msgs.append({"role": role, "content": text})
        if msgs[-1]["role"] != "user":
            msgs.append({"role": "user", "content": "(no new message; continue naturally)"})
        return msgs

    async def decide(self, conv: dict, history: list[dict]) -> Decision:
        msgs = self.messages(conv, history)
        raw, provider = "", ""
        # A burst of chats (an ad going live) can fill the free per-minute limit. Waiting up to max_wait seconds
        # for a free slot beats handing the chat to a person for 12 hours. Out of daily budget: no waiting.
        deadline = time.monotonic() + self.max_wait
        attempt = 0
        while True:
            attempt += 1
            try:
                raw, provider = await self.router.complete(msgs, self.temperature, self.max_tokens)
                break
            except LLMError as exc:
                log.warning("model call failed (attempt %s): %s", attempt, exc)
                wait = self.router.seconds_until_available()
                if wait is None:
                    break
                wait = max(wait, 2.0) + 0.5
                if time.monotonic() + wait > deadline:
                    break
                await asyncio.sleep(wait)
        if not provider:
            return Decision(reply="", action="handoff_human", note="no model available", provider="none")

        data = parse_json_reply(raw)
        reply = str(data.get("reply") or "").strip()
        action = _pick(data.get("action"), ACTIONS) or "none"
        decision = Decision(
            reply=reply,
            action=action,
            stage=_pick(data.get("stage"), STAGES),
            level=_pick(data.get("level"), LEVELS),
            reason=_pick(data.get("reason"), REASONS),
            product=_pick(data.get("product"), PRODUCTS),
            need=_pick(data.get("need"), NEEDS),
            note=str(data.get("note") or "")[:300],
            provider=provider,
        )
        if not reply and action not in {"send_payment_steps", "handoff_human", "send_samples", "send_test"}:
            decision.action = "handoff_human"
            decision.note = f"empty or unreadable model output: {raw[:200]}"
            return decision
        if not reply:
            return decision

        allow = {"audio"} if self.business.a1_has_audio and self.business.a2_has_audio else set()
        guard = check_reply(reply, self.business.product_prices(), self.max_chars, allow_claims=allow,
                            a1_has_audio=self.business.a1_has_audio,
                            session_prices=self.business.session_prices())
        decision.fixes = guard.fixes
        if guard.blocked:
            decision.blocked = guard.violations
            decision.note = f"blocked {guard.violations}; draft was: {reply[:200]}"
            decision.reply = ""
            decision.action = "handoff_human"
            return decision
        decision.reply = guard.text
        decision.ends_with_question = guard.ends_with_question
        return decision
