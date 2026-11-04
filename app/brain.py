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
ACTIONS = {"none", "send_offer", "send_samples", "send_demo", "send_test", "send_payment_steps", "request_call",
           "handoff_human", "notify_human"}
LEVELS = {"finished_a2", "finished_a1", "studying_a1", "beginner", "unknown"}
REASONS = {"work", "study", "travel", "school", "concentrix", "italy", "class", "busy", "other", "unknown"}
PRODUCTS = {"a2", "a1", "bundle", "conv", "conv_b1", "concentrix", "italy", "unknown"}
NEEDS = {"speaking", "grammar", "both", "unknown"}

OUTPUT_SPEC = """# Output
Return only one JSON object and nothing else:
{"reply": "<your message in Egyptian Arabic>",
 "stage": "<qualifying_level | qualifying_reason | qualifying_need | matching | closing | awaiting_payment | not_qualified | human>",
 "action": "<none | send_offer | send_demo | send_samples | send_test | send_payment_steps | request_call | handoff_human | notify_human>",
 "level": "<finished_a2 | finished_a1 | studying_a1 | beginner | unknown>",
 "reason": "<work | study | travel | school | concentrix | italy | class | busy | other | unknown>",
 "need": "<speaking | grammar | both | unknown>",
 "product": "<a1 | a2 | bundle | conv | conv_b1 | concentrix | italy | unknown>",
 "note": "<one short English line for the human team>"}
Actions: send_offer once you know their goal (why they want Italian), their level and what they need most (speaking,
grammar or both), or when they ask for the price or the packages for the third time. Keep "reply" to one line that sums up their
situation in their own words, the kind of summary they would answer «بالظبط» to, with no question; the code then
sends the right offer (the book package, or sessions one at a time) with its price and its next step. Set level,
reason, need and product with it. Whatever you learn (goal, level, need), set it and use action none: the code asks
the next missing question with one-tap buttons. Never write a price yourself in your first two messages of a chat.
send_demo when they want to see or hear before deciding: a demo, a trial or sample session, sample pages, a minute
of audio, «أجرب الأول», «أشوف الشرح/المحاضر». Keep "reply" to one short line with no question (for a trial session:
the sessions are live with Prof. Marco, not recorded videos); the code sends two pages of the book and an Audio Books
track in Prof. Marco's voice, then asks what they think.
send_samples only after they agree to see pages after the offer (the code sends the images and the audio).
send_test when they want the free written level test or ask for its link; keep "reply" to one short word like
"تمام." because the code sends the test with its link button. Never write a link yourself: links are removed.
request_call when they ask to talk to Prof. Marco or a person, or to be called: keep "reply" to one short line with no
question; the code asks for their WhatsApp number and the time that suits them (morning or evening), and Prof. Marco
calls them.
send_payment_steps ONLY after they clearly say they want to book or pay («عايز أحجز», «معاكم», «أدفع إزاي») or name
a payment method; keep "reply" to one short line like "جميل جداً." because the code first asks for their name and
WhatsApp number, then sends the exact amount and payment details. Seeing the sample pages, «تمام», «لا» or silence are NOT a yes: never ask how they will pay then.
product: bundle = both books (A1 + A2, 8 sessions); conv = conversation sessions A1/A2;
conv_b1 = conversation B1; concentrix = Concentrix interview practice; italy = living in Italy with no basics.
The code quotes the price of the product you set, so set it whenever they say which one they want.
handoff_human as the playbook says. notify_human when they promise to pay later without a time, or give the
student's name and WhatsApp number for the centre."""


# 2 Nov 2026: a lead quoted 350 on 24 Oct came back; the model copied 350 from the chat and the guard blocked it,
# so the customer got the "team is closed" message and nothing else.
PRICE_NOTE = ("Older messages in this chat may show prices that are no longer valid (for example 350 or 600). "
              "Only the prices in «What you know» are current. Never repeat an old amount; if the customer was "
              "told a different amount before, say plainly that the price is now the current one.")
PRICE_RETRY = ("Your draft was not sent: {problems}. The current prices are: {prices}. Older amounts in the chat "
               "are no longer valid. Write the same reply again with the current price only, in the same JSON format.")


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


def _still_to_learn(conv: dict) -> str:
    """What the bot doesn't know yet, in the order it asks (5 Nov 2026): their goal, their level, their need."""
    out = []
    if not conv.get("reason") or conv.get("reason") == "unknown":
        out.append("their goal (why they want Italian)")
    if conv.get("level") not in {"beginner", "studying_a1", "finished_a1", "finished_a2"}:
        out.append("their level")
    if conv.get("need") not in {"speaking", "grammar", "both"}:
        out.append("what they need most (speaking, grammar or both)")
    return ", then ".join(out)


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

    def _hours_line(self, values: dict) -> str:
        if self.business.always_open:
            return "The team answers at any time; never tell the customer about opening hours."
        return f"Team hours: {values['hours_start']} to {values['hours_end']}."

    def system_prompt(self, conv: dict, latest: str) -> str:
        values = self.business.values()
        examples = self.business.pick_examples(conv.get("cell"), latest)
        rendered = "\n\n".join(f"Example ({e.id}):\n{e.render(values)}" for e in examples) or "(none)"
        state = (
            f"stage: {conv.get('stage') or 'new'} | ad cell: {conv.get('cell') or 'unknown'} | "
            f"level: {conv.get('level') or 'unknown'} | reason: {conv.get('reason') or 'unknown'} | "
            f"need: {conv.get('need') or 'unknown'} | "
            f"product: {conv.get('product') or 'unknown'} | demo/sample pages sent: {bool(conv.get('samples_sent'))} | "
            f"payment details sent: {bool(conv.get('payment_sent_at'))}"
            + (f" (by {self.business.method(int(conv['pay_method'])).name})" if conv.get("pay_method") else "")
        )
        if (conv.get("stage") or "") == "awaiting_details":
            state += ("\nThey said yes. You asked for their name and WhatsApp number before the transfer details; the "
                      "code sends the details once the number arrives. Answer their question in one line, then ask "
                      "again for their name and WhatsApp number. Don't set send_payment_steps.")
        missing = _still_to_learn(conv) if (conv.get("stage") or "new") in {"new", "qualifying_level",
                                                                           "qualifying_reason", "qualifying_need"} else ""
        if missing:
            state += f"\nStill to learn before any offer: {missing}."
        if (conv.get("stage") or "new") == "new":
            state += (
                "\nThis is the first message of the chat: start your reply with «أهلاً بحضرتك، أنا المساعد الشخصي "
                "لـ Prof. Marco Ashraf في Parla Italiano.», answer what they asked in one or two lines, then ask what "
                "makes them want to learn Italian. If it reads like an answer to a question you can't see, they are "
                "probably replying to the private reply sent to their comment, which asked what makes them want to "
                "learn Italian. Continue from there."
            )
        now = datetime.now(self.tz).strftime("%A %H:%M")
        return (
            f"{self.business.playbook_text()}\n\n# What you know\n{self.business.facts_block()}\n\n"
            f"# Conversation state\n{state}\nCairo time now: {now}. {self._hours_line(values)}\n\n"
            f"# Prices\n{PRICE_NOTE}\n\n"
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
        if not reply and action not in {"send_payment_steps", "handoff_human", "send_samples", "send_demo", "send_test",
                                        "request_call"}:
            decision.action = "handoff_human"
            decision.note = f"empty or unreadable model output: {raw[:200]}"
            return decision
        if not reply:
            return decision

        guard = self._guard(reply)
        if guard.blocked and all(v.startswith("price") for v in guard.violations):
            # Only a wrong amount (usually an old price still in the chat): one rewrite with the current prices
            # beats handing the chat to a person for hours.
            retried = await self._retry_price(msgs, raw, guard.violations)
            if retried:
                data2 = parse_json_reply(retried)
                reply2 = str(data2.get("reply") or "").strip()
                guard2 = self._guard(reply2) if reply2 else None
                if guard2 is not None and not guard2.blocked:
                    log.info("price rewrite accepted (first draft: %s)", guard.violations)
                    decision.fixes = [*guard2.fixes, f"rewrote {guard.violations}"]
                    reply, guard = reply2, guard2
        decision.fixes = decision.fixes or guard.fixes
        if guard.blocked:
            decision.blocked = guard.violations
            decision.note = f"blocked {guard.violations}; draft was: {reply[:200]}"
            decision.reply = ""
            decision.action = "handoff_human"
            return decision
        decision.reply = guard.text
        decision.ends_with_question = guard.ends_with_question
        return decision

    def _guard(self, reply: str):
        allow = {"audio"} if self.business.a1_has_audio and self.business.a2_has_audio else set()
        return check_reply(reply, self.business.product_prices(), self.max_chars, allow_claims=allow,
                           a1_has_audio=self.business.a1_has_audio,
                           session_prices=self.business.session_prices())

    async def _retry_price(self, msgs: list[dict], raw: str, problems: list[str]) -> str:
        prices = ", ".join(f"{k.upper()} {v}" for k, v in self.business.product_prices().items() if v)
        fix = msgs + [{"role": "assistant", "content": raw},
                      {"role": "user", "content": PRICE_RETRY.format(problems="; ".join(problems), prices=prices)}]
        try:
            text, _ = await self.router.complete(fix, self.temperature, self.max_tokens)
            return text
        except LLMError as exc:
            log.warning("price rewrite failed: %s", exc)
            return ""
