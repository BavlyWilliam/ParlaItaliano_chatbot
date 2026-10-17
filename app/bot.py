"""The conversation engine.

Fixed steps (price card, qualifying buttons, samples, payment details, payment claims) run as code, so the
money moments never depend on a model. Free text goes to the Brain. A person can take over any chat by
replying from the Business Suite inbox; the bot then stays quiet in that chat.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from . import intents
from .brain import Brain, Decision
from .config import Settings
from .guardrails import normalize_digits, normalize_text
from .knowledge import PLACEHOLDER, Business
from .messenger import BOT_TAG
from .notifier import Notifier
from .store import Store, hash_id

log = logging.getLogger("parla.bot")

# Only the ads' pre-filled question carries a cell code: "عايز أعرف سعر كتاب A2 – C3".
# A level the customer mentions ("عندكم C1؟") must not be counted as an ad cell.
CELL_RE = re.compile(r"\bA2\s*[–—-]\s*C\s?([1-5])\b", re.IGNORECASE)
OPENER_HINTS = ("سعر", "بكام", "كام", "price", "تفاصيل", "a2", "parla", "عايز اعرف", "معلومات")  # normalized

LEVEL_PAYLOADS = {"LEVEL_DONE": "finished_a1", "LEVEL_STUDYING": "studying_a1", "LEVEL_BEGINNER": "beginner"}
ICEBREAKER_WINDOW = 180  # seconds: a second suggested question this soon after the card is already answered
PAYING_STAGES = {"awaiting_payment", "payment_claimed", "paid"}
REASON_PAYLOADS = {
    "REASON_WORK": "work",
    "REASON_STUDY": "study",
    "REASON_TRAVEL": "travel",
    "REASON_SCHOOL": "school",
    "REASON_OTHER": "other",
}
SILENT_STAGES = {"payment_claimed", "paid"}
SHARE_KINDS = {"fallback", "share", "template"}  # a shared post or link: read it like a text message
PLACEHOLDERS = tuple(v for v in PLACEHOLDER.values() if v)
UNFILLED_RE = re.compile(r"\{[a-z_0-9]+\}")  # a template key that business.yaml doesn't define


class Bot:
    def __init__(self, settings: Settings, business: Business, store: Store, messenger, brain: Brain,
                 notifier: Notifier):
        self.s = settings
        self.biz = business
        self.store = store
        self.messenger = messenger
        self.brain = brain
        self.notifier = notifier
        self.tz = ZoneInfo(business.hours.get("timezone", "Africa/Cairo"))
        self._locks: dict[str, asyncio.Lock] = {}

    def reload(self, business: Business) -> None:
        """Use freshly loaded knowledge files without restarting."""
        self.biz = business
        self.brain.business = business

    # ------------------------------------------------------------------ webhook entry points
    async def handle_webhook(self, payload: dict) -> None:
        if not isinstance(payload, dict) or payload.get("object") not in (None, "page"):
            return
        for entry in payload.get("entry") or []:
            if not isinstance(entry, dict):
                continue
            for event in entry.get("messaging") or []:
                if isinstance(event, dict):
                    await self._safe(self.handle_messaging(event))
            for change in entry.get("changes") or []:
                if isinstance(change, dict) and change.get("field") == "feed":
                    await self._safe(self.handle_feed(change.get("value") or {}))

    async def _safe(self, coro) -> None:
        try:
            await coro
        except Exception:  # one bad event must not stop the others
            log.exception("event failed")

    async def handle_messaging(self, event: dict) -> None:
        message = event.get("message")
        if message and message.get("is_echo"):
            await self._on_echo(event)
            return
        psid = (event.get("sender") or {}).get("id")
        if not psid or psid == self.s.page_id:
            return
        referral = event.get("referral") or (message or {}).get("referral") or (event.get("postback") or {}).get("referral")
        if message:
            if self.store.seen(message.get("mid")):
                return
            payload = (message.get("quick_reply") or {}).get("payload")
            await self.on_customer_message(psid, message.get("text") or "", payload,
                                           message.get("attachments") or [], referral)
        elif event.get("postback"):
            pb = event["postback"]
            if self.store.seen(pb.get("mid")):
                return
            await self.on_customer_message(psid, pb.get("title") or "", pb.get("payload"), [], referral)

    async def _on_echo(self, event: dict) -> None:
        """A message the Page sent. Ours: ignore. A person's: step back. Meta's own automations: ignore."""
        message = event["message"]
        psid = (event.get("recipient") or {}).get("id")
        if not psid or self.store.seen(message.get("mid")):
            return
        app_id = str(message.get("app_id") or "")
        if message.get("metadata") == BOT_TAG or (self.s.app_id and app_id == self.s.app_id):
            return
        self.store.event(psid, "echo", {"app_id": app_id})
        if app_id and app_id in self.s.echo_ignore_app_ids:
            return
        now = time.time()
        conv = self.store.get(psid)
        last_c = (conv or {}).get("last_customer_at")
        if last_c and now - last_c < self.s.automation_echo_seconds:
            # An ad greeting or an instant reply arrives within seconds of the customer's message; a person can't.
            self.store.event(psid, "echo_ignored", {"app_id": app_id})
            return
        self.store.get_or_create(psid)
        if not last_c:
            # No customer message on record: a chat from before the bot, or a greeting sent just before the
            # customer's first message. Treat it as a person; the next customer message undoes it if it comes
            # within seconds (see _undo_automation_pause).
            self.store.kv_set(f"echo_first:{psid}", f"{now}")
        self.store.add_message(psid, "human", message.get("text") or "[attachment]")
        self.store.update(psid, paused_until=now + self.s.human_pause_hours * 3600, last_bot_at=now, person_owns=1)
        self.store.event(psid, "human_took_over", {"app_id": app_id})

    def _undo_automation_pause(self, psid: str, now: float, text: str, referral: dict | None) -> None:
        """A Page message right before an ad click's first message was the ad's greeting, not a person.
        Only an ad start counts (a referral or the ad's pre-filled question): in an older chat, a quick
        "تمام مستنيك" after a person's message must not bring the bot back."""
        stamp = self.store.kv_get(f"echo_first:{psid}")
        if stamp is None:
            return
        self.store.kv_delete(f"echo_first:{psid}")
        ad_start = bool(referral) or bool(CELL_RE.search(normalize_digits(text or "")))
        if ad_start and now - float(stamp) < self.s.automation_echo_seconds:
            self.store.update(psid, paused_until=0, person_owns=0)
            self.store.event(psid, "echo_was_automation", {})

    # ------------------------------------------------------------------ comments
    async def handle_feed(self, value: dict) -> None:
        if not self.s.comments_enabled or self.store.kv_get("paused") == "1":
            return
        if value.get("item") != "comment" or value.get("verb") != "add":
            return
        sender = (value.get("from") or {}).get("id")
        if not sender or sender == self.s.page_id:
            return
        post_id = value.get("post_id", "")
        if self.s.comment_post_ids and not any(post_id.endswith(p) or p in post_id for p in self.s.comment_post_ids):
            return
        comment_id = value.get("comment_id")
        if not comment_id or self.store.seen(f"comment:{comment_id}"):
            return
        known = self.store.get(sender)  # works when Meta uses the same id for comments and Messenger
        if known and known.get("stage") not in (None, "new"):
            self.store.event(sender, "comment_skipped", {"stage": known.get("stage")})
            return
        text = self.biz.text("first_reply")
        result = await self.messenger.private_reply(comment_id, text) or {}
        psid = result.get("recipient_id")
        if psid:  # their answer will arrive in Messenger: continue from the question we just asked
            conv = self.store.get_or_create(psid, source="comment")
            if conv.get("stage") == "new":
                self.store.add_message(psid, "bot", text)
                self.store.update(psid, stage="qualifying_level", product="a2", last_bot_at=time.time())
        if self.s.comment_public_reply:
            await self.messenger.comment_reply(comment_id, self.biz.text("comment_public_reply"))
        self.store.event("", "comment_replied", {"post": post_id})

    # ------------------------------------------------------------------ main flow
    async def on_customer_message(self, psid: str, text: str, payload: str | None, attachments: list,
                                  referral: dict | None = None) -> None:
        lock = self._locks.setdefault(psid, asyncio.Lock())
        async with lock:
            await self._on_customer_message(psid, text, payload, attachments, referral)

    async def _on_customer_message(self, psid: str, text: str, payload: str | None, attachments: list,
                                   referral: dict | None) -> None:
        now = time.time()
        conv = self.store.get_or_create(psid, source="ad" if referral else "page")
        self._undo_automation_pause(psid, now, text, referral)
        text = (text or "").strip()
        kinds = {a.get("type") or "file" for a in attachments}
        if attachments and all((a.get("payload") or {}).get("sticker_id") for a in attachments):
            text, attachments, kinds = "تمام", [], set()  # a like/sticker after a question usually means "yes"
        elif kinds and kinds <= SHARE_KINDS:
            text, attachments, kinds = (text or "[shared a post]"), [], set()
        shown = text or ("[" + ",".join(sorted(kinds)) + "]" if kinds else "")
        self.store.add_message(psid, "customer", shown)
        fields: dict = {"last_customer_at": now, "followups_sent": 0}
        if referral and conv.get("source") != "ad":
            fields["source"] = "ad"
        cell = None if conv.get("cell") else self._detect_cell(text, referral)
        if cell:
            fields["cell"] = cell
        self.store.update(psid, **fields)
        if cell:
            await self._label(psid, cell)
        conv = self.store.get(psid) or conv
        paying = bool(conv.get("payment_sent_at") or conv.get("screenshot_at"))
        signal = intents.payment_signal(text, paying) if text and not payload else None

        if self.store.kv_get("paused") == "1":
            return
        if (conv.get("paused_until") or 0) > now or conv.get("stage") in SILENT_STAGES:
            if signal:  # a person owns this chat, but money talk can't wait for the unanswered-chat timer
                await self.notifier.alert(f"PAYMENT: {self._lead(psid)} wrote about a payment while a person owns "
                                          f"the chat. Answer from the inbox.")
            return

        if not payload and text:
            payload = self._typed_button(conv, text)

        if attachments:
            await self._on_attachments(psid, conv, kinds)
            return
        if payload:
            await self._on_payload(psid, conv, payload)
            return
        if signal:
            await self._on_payment_signal(psid, conv, signal)
            return
        if text and await self._route_text(psid, conv, text):
            return
        await self._ask_brain(psid)

    async def _route_text(self, psid: str, conv: dict, text: str) -> bool:
        """Fixed answers for what the week of 11-17 Oct showed people ask most. True if it answered."""
        stage = conv.get("stage") or "new"
        if conv.get("payment_sent_at") and not conv.get("screenshot_at"):
            promise = intents.promise_to_pay(text, asked_when=stage == "awaiting_payment" and not conv.get("promise_at"))
            if promise:
                await self._on_promise(psid, conv, text, promise["when"])
                return True
        if stage == "offline_lead" and intents.has_phone(text):
            await self._on_offline_details(psid)
            return True
        if self.store.kv_get(f"test_sent:{psid}") and intents.finished_test(text):
            self.store.kv_delete(f"test_sent:{psid}")
            await self._say(psid, self.biz.text("test_done"))
            await self._handoff(psid, "TEST: says they finished the level test. Check the Form result and tell "
                                      "them A1 or A2", say=False)
            return True
        if intents.wants_bundle(text) and stage not in PAYING_STAGES and conv.get("product") != "bundle":
            self.store.update(psid, product="bundle")  # the AI answers; the code will quote the bundle price
        topics = intents.opener_topics(text)
        if "offline" in topics and stage not in PAYING_STAGES | {"offline_lead"}:
            await self._offline_card(psid)
            return True
        if "test" in topics and stage in {"new", "qualifying_level", "qualifying_reason", "matching"} \
                and not topics & {"price"}:
            await self._send_test(psid)
            return True
        if stage == "new" and (topics or self._looks_like_opener(text)):
            await self._first_reply(psid, daily="daily" in topics)
            return True
        card_at = float(self.store.kv_get(f"card_at:{psid}") or 0)
        if intents.is_icebreaker(text) and time.time() - card_at < ICEBREAKER_WINDOW:
            # A second suggested question right after the card: it's already answered. Add only what's missing.
            if "daily" in topics and not self.store.kv_get(f"daily_sent:{psid}"):
                await self._say(psid, self.biz.text("daily_line"))
                self.store.kv_set(f"daily_sent:{psid}", "1")
            self.store.event(psid, "icebreaker_already_answered", {"topics": sorted(topics)})
            return True
        return False

    # ------------------------------------------------------------------ fixed steps
    async def _first_reply(self, psid: str, daily: bool = False) -> None:
        text = self.biz.text("first_reply")
        if daily:  # «هل يمكنني الحصول على دروس إيطالي أونلاين كل يوم؟»: answer it in the same card
            head, _, question = text.rpartition("\n")
            text = f"{head}\n{self.biz.text('daily_line')}\n{question}" if head else text
            self.store.kv_set(f"daily_sent:{psid}", "1")
        await self._say(psid, text, self.biz.quick_replies("level"))
        self.store.kv_set(f"card_at:{psid}", f"{time.time()}")
        self.store.update(psid, stage="qualifying_level", product="a2")

    async def _offline_card(self, psid: str) -> None:
        await self._say(psid, self.biz.text("offline_card"))
        self.store.update(psid, stage="offline_lead")
        await self._label(psid, "Offline")

    async def _on_offline_details(self, psid: str) -> None:
        key = "offline_got_details" if self.within_hours() else "offline_got_details_closed"
        await self._say(psid, self.biz.text(key))
        await self._handoff(psid, "OFFLINE: the student's name, age and WhatsApp number came in. "
                                  "Send the centre schedule on WhatsApp", say=False)

    async def _send_test(self, psid: str) -> None:
        if not self.biz.placement_test_url:
            await self._handoff(psid, "wants the free level test; links.placement_test_url is empty. Send the link")
            return
        await self._say(psid, self.biz.text("test_link"))
        self.store.kv_set(f"test_sent:{psid}", f"{time.time()}")
        if ((self.store.get(psid) or {}).get("stage") or "new") == "new":
            self.store.update(psid, stage="qualifying_level")
        self.store.event(psid, "test_link_sent", {})

    async def _on_promise(self, psid: str, conv: dict, text: str, when: set[str]) -> None:
        """They chose a time to pay. Confirm it and remind them then, with the amount and the details."""
        now = time.time()
        at, said = intents.promise_time(when, datetime.fromtimestamp(now, self.tz))
        last_c = conv.get("last_customer_at") or now
        if at is None or at.timestamp() - last_c > 23 * 3600:
            # Past Meta's 24-hour window: only a person can write then (from the inbox, up to 7 days).
            await self._say(psid, self.biz.text("ask_screenshot"))
            self.store.update(psid, promise_said=text[:80], note=f"promised to pay: {text[:80]}")
            await self.notifier.alert(f"PROMISE: {self._lead(psid)} said they'll pay \"{text[:60]}\". That is past the "
                                      f"24-hour window: follow up by hand from the inbox on that day.")
            return
        await self._say(psid, self.biz.text("promise_ack", when=said))
        self.store.update(psid, promise_at=at.timestamp(), promise_said=text[:80],
                          note=f"promised to pay {said}")
        self.store.event(psid, "promise", {"when": sorted(when), "at": at.strftime("%a %H:%M")})
        await self._label(psid, "Promised")

    async def _on_payload(self, psid: str, conv: dict, payload: str) -> None:
        if payload in LEVEL_PAYLOADS:
            level = LEVEL_PAYLOADS[payload]
            if level == "beginner":
                self.store.update(psid, level=level, product="a1", stage="matching", qualified=1)
                await self._label(psid, "Qualified")
                await self._say(psid, self.biz.text("a1_offer"), self.biz.quick_replies("samples_a1"))
            else:
                self.store.update(psid, level=level, product="a2", stage="qualifying_reason")
                await self._say(psid, self.biz.text("ask_reason"), self.biz.quick_replies("reason"))
        elif payload in REASON_PAYLOADS:
            self.store.update(psid, reason=REASON_PAYLOADS[payload], stage="matching", qualified=1, product="a2")
            await self._label(psid, "Qualified")
            await self._say(psid, self.biz.text(f"match.{payload}"), self.biz.quick_replies("samples_a2"))
        elif payload == "LEVEL_UNSURE":
            await self._send_test(psid)
        elif payload == "OFFLINE":
            await self._offline_card(psid)
        elif payload == "SEND_TEST":
            await self._send_test(psid)
        elif payload in {"SAMPLES_A2", "SAMPLES_A1"}:
            await self._send_samples(psid, "a1" if payload.endswith("A1") else "a2")
        elif payload.startswith("PAY_") and payload[4:].isdigit():
            await self._send_payment_steps(psid, int(payload[4:]))
        elif payload == "QUESTION":
            await self._say(psid, self.biz.text("question_prompt"))
        elif payload == "NOT_NOW":
            await self._say(psid, self.biz.text("not_now"))
        else:  # unknown payload: let the model read the button title as text
            await self._ask_brain(psid)

    async def _send_samples(self, psid: str, product: str) -> None:
        pages = self.biz.sample_pages("a1" if product in {"a1", "bundle"} else "a2")
        self.store.update(psid, stage="closing", product=product)
        if not pages:
            await self._handoff(psid, f"wants {product.upper()} sample pages; none are configured. Send them by hand",
                                open_key="samples_missing")
            return
        try:
            await self._say(psid, self.biz.text("samples_caption"))
            for page in pages[:3]:
                await self.messenger.send_image(psid, page)
        except Exception:
            log.exception("sending sample pages failed")
            await self._handoff(psid, f"sending {product.upper()} sample pages failed. Send them by hand",
                                open_key="samples_missing")
            return
        self.store.update(psid, samples_sent=1)
        await self._say(psid, self.biz.choice_close(), self.biz.quick_replies("payment"))

    async def _send_payment_steps(self, psid: str, method_index: int) -> None:
        if not 1 <= method_index <= len(self.biz.methods):  # e.g. an old button after a method was removed
            await self._say(psid, self.biz.choice_close(), self.biz.quick_replies("payment"))
            return
        conv = self.store.get(psid) or {}
        sent = await self._say(psid, self.biz.payment_text("payment_steps", conv.get("product"), method_index))
        if not sent:
            return
        self.store.update(psid, stage="awaiting_payment", payment_sent_at=time.time(), pay_method=str(method_index))
        await self._label(psid, "Price sent")

    async def _on_attachments(self, psid: str, conv: dict, kinds: set[str]) -> None:
        if "audio" in kinds:
            await self._say(psid, self.biz.text("voice_note"))
            # Voice notes waited 3.5 hours on 15 Oct. The bot can't hear them, so a person must, soon.
            await self.notifier.alert(f"VOICE: {self._lead(psid)} sent a voice note. Listen and answer from the inbox.")
            return
        if kinds & {"image", "file"} and conv.get("payment_sent_at"):
            await self._say(psid, self.biz.text("screenshot_received"))
            self.store.update(psid, stage="payment_claimed", screenshot_at=time.time(), person_owns=1,
                              paused_until=time.time() + self.s.human_pause_hours * 3600)
            method = self.biz.method(int(conv.get("pay_method") or 1)).name
            await self.notifier.alert(f"PAYMENT: screenshot from {self._lead(psid)} ({method}). "
                                      f"Check the transfer, send the PDF, and mark it paid.")
            return
        await self._say(psid, self.biz.text("image_unknown"))
        await self._handoff(psid, f"customer sent {', '.join(sorted(kinds))}", say=False)

    async def _on_payment_signal(self, psid: str, conv: dict, signal: str) -> None:
        if signal == "paid_claim" and conv.get("payment_sent_at"):
            await self._say(psid, self.biz.text("ask_screenshot"))
            self.store.update(psid, person_owns=1)  # no more "reminder to pay" follow-ups
            method = self.biz.method(int(conv.get("pay_method") or 1)).name
            await self.notifier.alert(f"PAYMENT: {self._lead(psid)} says they paid by {method}; no screenshot yet.")
            return
        key = "payment_issue_open" if self.within_hours() else "payment_issue_closed"
        why = "says the book didn't arrive" if signal == "not_received" else "says they paid (no payment details sent here)"
        await self._handoff(psid, f"PAYMENT: {why}", open_key=key, closed_key=key)

    # ------------------------------------------------------------------ AI step
    async def _ask_brain(self, psid: str) -> None:
        conv = self.store.get(psid) or {}
        await self.messenger.typing(psid)
        history = self.store.history(psid, self.s.history_messages)
        decision: Decision = await self.brain.decide(conv, history)
        self.store.event(psid, "ai_reply", {
            "provider": decision.provider, "action": decision.action, "stage": decision.stage,
            "blocked": decision.blocked, "fixes": decision.fixes,
        })
        latest = self.store.get(psid) or conv  # a person may have replied while the model was writing
        if (latest.get("paused_until") or 0) > time.time() or self.store.kv_get("paused") == "1":
            self.store.event(psid, "reply_dropped", {"why": "a person took over while the model was writing"})
            return
        if decision.stage == "human":  # never a stage the bot stays in: a hand-over is an action
            decision.stage = None
            if decision.action != "handoff_human":
                decision.action = "handoff_human"
        updates = {k: v for k, v in {
            "stage": decision.stage, "level": decision.level if decision.level != "unknown" else None,
            "reason": decision.reason if decision.reason != "unknown" else None,
            "product": decision.product if decision.product != "unknown" else None,
        }.items() if v}
        newly_qualified = (decision.level in {"finished_a1", "studying_a1", "beginner"}
                           and decision.reason not in (None, "unknown") and not conv.get("qualified"))
        if newly_qualified:
            updates["qualified"] = 1
        if decision.stage == "not_qualified":
            updates["qualified"] = 0
        if decision.note:
            updates["note"] = decision.note
        if updates:
            self.store.update(psid, **updates)
        if newly_qualified:
            await self._label(psid, "Qualified")
        if decision.stage == "not_qualified" and conv.get("stage") != "not_qualified":
            await self._label(psid, "Not qualified")

        if decision.action == "handoff_human":
            if decision.reply:
                await self._say(psid, decision.reply)
            await self._handoff(psid, decision.note or "model asked for a person")
            return
        if decision.reply and decision.action != "send_payment_steps":
            await self._say(psid, decision.reply)
        if decision.action == "send_samples":
            await self._send_samples(psid, (self.store.get(psid) or {}).get("product") or "a2")
        elif decision.action == "send_payment_steps":
            text = next((h["text"] for h in reversed(history) if h["role"] == "customer"), "")
            await self._payment_steps_for(psid, conv, text)
        elif decision.action == "notify_human":
            await self.notifier.alert(f"{self._lead(psid)}: {decision.note or 'needs attention'}")

    async def _payment_steps_for(self, psid: str, conv: dict, text: str) -> None:
        """The AI says they want to pay. Send the details of the method they named, or ask which one."""
        if (self.store.get(psid) or conv).get("product") == "print":
            await self._handoff(psid, "wants the printed copy (500 + shipping). Confirm the shipping fee and the "
                                      "address, then send the payment details")
            return
        names = [m.name for m in self.biz.methods]
        choice, refused = intents.chosen_method(text, names)
        stored = int(conv.get("pay_method") or 0)
        if not choice and not refused and stored:
            choice = stored
        if not choice and len(names) == 1 and 1 not in refused:
            choice = 1
        if choice:
            await self._send_payment_steps(psid, choice)
        else:
            await self._say(psid, self.biz.choice_close(), self.biz.quick_replies("payment"))
            self.store.update(psid, stage="closing")

    async def _handoff(self, psid: str, why: str, open_key: str = "handoff_open",
                       closed_key: str = "handoff_closed", say: bool = True) -> None:
        if say:
            await self._say(psid, self.biz.text(open_key if self.within_hours() else closed_key))
        self.store.update(psid, paused_until=time.time() + self.s.human_pause_hours * 3600, person_owns=1)
        self.store.event(psid, "handoff", {"why": why})
        await self.notifier.alert(f"{self._lead(psid)} needs a person: {why}")

    # ------------------------------------------------------------------ timers
    async def run_followups(self, now: float | None = None) -> int:
        """Sends due follow-ups inside Meta's 24-hour window. Returns how many were sent."""
        now = now or time.time()
        if self.store.kv_get("paused") == "1" or not self.s.followups_enabled:
            return 0
        sent = 0
        for conv in self.store.all_active():
            try:
                sent += await self._followup_one(conv, now)
            except Exception:  # e.g. the person blocked the Page: stop trying this chat, carry on with the rest
                log.exception("follow-up failed for lead %s", hash_id(conv["psid"]))
                self.store.update(conv["psid"], followups_sent=3)
        return sent

    async def _followup_one(self, conv: dict, now: float) -> int:
        psid = conv["psid"]
        if conv.get("promise_at"):
            return await self._promise_due(conv, now)
        if conv.get("person_owns") or (conv.get("paused_until") or 0) > now:
            return 0
        if conv.get("stage") in {"new"} | SILENT_STAGES:
            return 0
        last_c, last_b = conv.get("last_customer_at"), conv.get("last_bot_at")
        if not last_c or not last_b or last_b < last_c:
            return 0  # never wrote, or it's our turn (the unanswered-chat check covers that)
        since_customer = now - last_c
        done = conv.get("followups_sent") or 0
        if not self.within_hours(now):
            return 0
        if since_customer > 48 * 3600:
            if done < 3:
                self.store.update(psid, followups_sent=3)
                await self.notifier.alert(f"{self._lead(psid)} has been quiet 2 days. "
                                          f"If it's worth it, send one last message by hand from the inbox.")
            return 0
        if since_customer > 23.5 * 3600:
            return 0  # outside Meta's 24-hour window
        if done == 0 and now - last_b >= self.s.followup_1_minutes * 60:
            text, buttons = self._followup_1(conv)
            self.store.update(psid, followups_sent=1)
            await self._say(psid, text, buttons, messaging_type="UPDATE")
            return 1
        if done == 1 and since_customer >= self.s.followup_2_minutes * 60:
            self.store.update(psid, followups_sent=2)
            await self._say(psid, self.biz.text("followup_2"), messaging_type="UPDATE")
            return 1
        return 0

    async def _promise_due(self, conv: dict, now: float) -> int:
        """Nothing before the time they chose; at that time, the amount and the details, once."""
        psid = conv["psid"]
        if now < conv["promise_at"]:
            return 0  # no "reminder to pay" before the time they picked
        self.store.update(psid, promise_at=None)
        last_c = conv.get("last_customer_at") or 0
        if conv.get("screenshot_at") or conv.get("stage") in SILENT_STAGES:
            return 0
        owned = conv.get("person_owns") or (conv.get("paused_until") or 0) > now
        if owned or now - last_c > 23.5 * 3600 or self.store.kv_get("paused") == "1":
            await self.notifier.alert(f"PROMISE: {self._lead(psid)} said they'd pay {conv.get('promise_said') or ''} "
                                      f"and no screenshot came. Follow up by hand from the inbox.")
            return 0
        text = self.biz.payment_text("promise_reminder", conv.get("product"), int(conv.get("pay_method") or 1))
        await self._say(psid, text, messaging_type="UPDATE")
        self.store.update(psid, followups_sent=max(1, conv.get("followups_sent") or 0))
        return 1

    def _followup_1(self, conv: dict) -> tuple[str, list[tuple[str, str]]]:
        if conv.get("payment_sent_at"):
            text = self.biz.payment_text("followup_1_awaiting_payment", conv.get("product"),
                                         int(conv.get("pay_method") or 1))
            return text, []
        if conv.get("samples_sent"):
            return self.biz.text("followup_1_after_samples"), self.biz.quick_replies("payment")
        key = "samples_a1" if conv.get("product") == "a1" else "samples_a2"
        return self.biz.text("followup_1_no_samples"), self.biz.quick_replies(key)

    async def check_unanswered(self, now: float | None = None) -> int:
        """Alerts a person, once per customer message, when a chat has waited too long for any reply."""
        now = now or time.time()
        if not self.within_hours(now):
            return 0
        waited = self.s.unanswered_alert_minutes * 60
        alerted = 0
        for conv in self.store.awaiting_reply(older_than=now - waited, newer_than=now - 7 * 86400):
            key = f"unanswered:{conv['psid']}"
            stamp = f"{conv['last_customer_at']:.0f}"
            if self.store.kv_get(key) == stamp:
                continue
            self.store.kv_set(key, stamp)
            last_text = self.store.last_customer_text(conv["psid"])
            if intents.is_courtesy(last_text):
                continue  # "شكرا" needs no answer
            minutes = int((now - conv["last_customer_at"]) / 60)
            await self.notifier.alert(f"{self._lead(conv['psid'])} has waited {minutes} min with no reply. "
                                      f"Answer from the inbox.")
            alerted += 1
        return alerted

    # ------------------------------------------------------------------ helpers
    async def _say(self, psid: str, text: str, quick_replies: list[tuple[str, str]] | None = None,
                   messaging_type: str = "RESPONSE") -> bool:
        """Sends one message. Returns False if it was held back."""
        if not text:
            return False
        if self.s.live_mode and (any(p in text for p in PLACEHOLDERS) or UNFILLED_RE.search(text)):
            # A blank in business.yaml must never reach a customer as "[السعر]".
            log.error("held back a message with a blank placeholder: %s", text[:80])
            self.store.update(psid, paused_until=time.time() + self.s.human_pause_hours * 3600, person_owns=1)
            await self.notifier.alert(f"{self._lead(psid)} needs a person: a message had a blank from business.yaml "
                                      f"and was not sent. Fill business.yaml.")
            return False
        await self.messenger.send_text(psid, text, quick_replies, messaging_type)
        self.store.add_message(psid, "bot", text)
        self.store.update(psid, last_bot_at=time.time(), last_buttons=json.dumps(quick_replies or [], ensure_ascii=False))
        return True

    def _typed_button(self, conv: dict, text: str) -> str | None:
        """Customers often type a button's text instead of tapping it. Only the buttons they were just shown count."""
        try:
            shown = json.loads(conv.get("last_buttons") or "[]")
        except ValueError:
            return None
        typed = normalize_text(text)
        return next((payload for title, payload in shown if normalize_text(title) == typed), None)

    async def _label(self, psid: str, name: str) -> None:
        """Mirrors the funnel into Business Suite inbox labels (optional, INBOX_LABELS=true)."""
        if not self.s.inbox_labels:
            return
        try:
            await self.messenger.add_label(psid, name)
        except Exception as exc:  # labels are a convenience; never let them break a sale
            log.warning("label %s failed: %s", name, exc)

    def _lead(self, psid: str) -> str:
        """How alerts name a chat: a stable short id, the ad cell, the stage, and the customer's last message time.
        No names or message text leave the bot."""
        conv = self.store.get(psid) or {}
        last = conv.get("last_customer_at")
        at = datetime.fromtimestamp(last, self.tz).strftime("%a %H:%M") if last else "-"
        return (f"Lead {hash_id(psid)} (cell {conv.get('cell') or '-'}, stage {conv.get('stage') or '-'}, "
                f"last message {at})")

    def within_hours(self, now: float | None = None) -> bool:
        local = datetime.fromtimestamp(now or time.time(), self.tz)
        start = self.biz.hours.get("start", "10:00")
        end = self.biz.hours.get("end", "22:00")
        hm = local.strftime("%H:%M")
        return start <= hm < end

    def _detect_cell(self, text: str, referral: dict | None) -> str | None:
        ad_id = str((referral or {}).get("ad_id") or "")
        if ad_id and ad_id in self.s.ad_cells:
            return self.s.ad_cells[ad_id]
        m = CELL_RE.search(normalize_digits(text or ""))
        return f"C{m.group(1)}" if m else None

    @staticmethod
    def _looks_like_opener(text: str) -> bool:
        t = normalize_text(text)
        return len(t) <= 20 or any(h in t for h in OPENER_HINTS)
