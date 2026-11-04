"""The conversation engine.

Fixed steps (opener, qualifying buttons, the offer, samples, payment details, payment claims) run as code, so the
money moments never depend on a model. Since 24 Oct 2026 the default opener builds rapport and asks the level and
the goal before the offer (OPENER_STYLE=discovery); OPENER_STYLE=price brings back the 17 Oct price card. Free text goes to the Brain. A person can take over any chat by
replying from the Business Suite inbox. Since 1 Nov 2026 (Bavly) that chat is the person's for good: the bot never
writes there again (no replies, follow-ups, reminders or stepping in) until someone presses "Bot back on".
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from zoneinfo import ZoneInfo

from . import intents
from .brain import Brain, Decision
from .config import Settings
from .guardrails import mentions_money, normalize_digits, normalize_text
from .knowledge import PLACEHOLDER, Business
from .messenger import BOT_TAG, Thread, ThreadMessage, is_permanent
from .notifier import Notifier
from .store import Store, hash_id

log = logging.getLogger("parla.bot")

# Only the ads' pre-filled question carries a cell code: "عايز أعرف سعر كتاب A2 – C3".
# A level the customer mentions ("عندكم C1؟") must not be counted as an ad cell.
CELL_RE = re.compile(r"\bA2\s*[–—-]\s*C\s?([1-5])\b", re.IGNORECASE)
OPENER_HINTS = ("سعر", "بكام", "كام", "price", "تفاصيل", "a2", "parla", "عايز اعرف", "معلومات")  # normalized

LEVEL_PAYLOADS = {"LEVEL_DONE": "finished_a1", "LEVEL_STUDYING": "studying_a1", "LEVEL_BEGINNER": "beginner",
                  "LEVEL_A2_DONE": "finished_a2"}
ICEBREAKER_WINDOW = 180  # seconds: a second suggested question this soon after the card is already answered
PAYING_STAGES = {"awaiting_payment", "payment_claimed", "paid"}
PAYING_FRESH_SECONDS = 48 * 3600  # payment details older than this: the customer has to say yes again
AI_RETRY_SECONDS = (60, 120, 240)  # no model answered: try again after these waits before a person is called
REASON_PAYLOADS = {
    "REASON_WORK": "work",
    "REASON_STUDY": "study",
    "REASON_TRAVEL": "travel",
    "REASON_SCHOOL": "school",
    "REASON_CONCENTRIX": "concentrix",
    "REASON_ITALY": "italy",
    "REASON_OTHER": "other",
}
# 1 Nov 2026: the probing question before the offer. For Concentrix it asks when the interview is; both answers
# mean they need to speak.
NEED_PAYLOADS = {"NEED_SPEAKING": "speaking", "NEED_GRAMMAR": "grammar", "NEED_BOTH": "both",
                 "NEED_SOON": "speaking", "NEED_OPEN": "speaking"}
SLOT_PAYLOADS = {"SLOT_MORNING": "الصبح", "SLOT_EVENING": "بالليل", "SLOT_ANY": "أي وقت"}
# 5 Nov 2026 (Bavly): the name and WhatsApp number come before the transfer, not after the screenshot; and someone
# who asks for Prof. Marco leaves a WhatsApp number and a time, and he calls them.
CONTACT_STAGES = {"awaiting_details", "callback"}
CALL_WHEN = {"الصبح": "الصبح", "بالليل": "بالليل", "أي وقت": "في أقرب وقت"}
SESSION_PRODUCTS = {"conv", "conv_b1", "concentrix", "italy"}
SILENT_STAGES = {"payment_claimed", "paid"}
# Discovery flow: the stages before the offer. A price question there gets the honest reason and the pending
# question again; the price itself comes with the offer, or at the third ask (never in the bot's first two messages).
# 5 Nov 2026 (Bavly): the motive first, then the level, then the need («It needs to know why they need to learn
# Italian, what their motive is and what their level is» before any price). Whatever they already told us is skipped.
DISCOVERY_STAGES = {"qualifying_level", "qualifying_reason", "qualifying_need"}
STAGE_ASKS = {"qualifying_reason": "reason", "qualifying_level": "level", "qualifying_need": "need"}
ASK_STAGE = {v: k for k, v in STAGE_ASKS.items()}
KNOWN_LEVELS = {"beginner", "studying_a1", "finished_a1", "finished_a2"}
KNOWN_NEEDS = {"speaking", "grammar", "both"}
# A price the customer wrote themselves («مهتم بالباكدج بـ 250 جنيه»): the ad told them, so it is no secret.
CUSTOMER_PRICE_RE = re.compile(r"(\d{2,5})\s*(?:جنيه|جنيها|جنية|ج\b|egp|le\b|pounds?)", re.IGNORECASE)
UNSURE_LEVELS = {None, "", "studying_a1", "unknown"}
# 1 Nov 2026: no price in the bot's first two messages. Inbox review showed the price card was sent too early
# and that customers found the breakdown unclear.
PRICE_FROM_BOT_MESSAGE = 3
PRICE_ASKS_BEFORE_OVERVIEW = 3   # the opener answers the 1st ask, price_hold the 2nd, the 3rd gets every package
PRICE_BURST_SECONDS = 90         # «ما تكلفة...» then «بكام لو سمحت» seconds apart: one question, one answer
PAY_QUESTION_RE = re.compile(r"تدفع|تحول|تحوّل|انستا|إنستا|محفظ|فودافون|كاش|instapay|wallet", re.IGNORECASE)
# «لسه مهتم؟» (sent once, inside Meta's 24-hour window, to people who went quiet) and the reasons behind a no
CHECKIN_PAYLOADS = {"CHECKIN_YES": "yes", "CHECKIN_LATER": "later", "CHECKIN_NO": "no"}
LOST_PAYLOADS = {"WHY_PRICE": "price", "WHY_TIME": "time", "WHY_OTHER_COURSE": "other_course",
                 "WHY_NO_NEED": "no_need", "WHY_OTHER": "other"}
LOST_REASONS = {"price", "time", "other_course", "no_need"}
# «فكرني» with no time: the buttons they can pick
REMIND_PAYLOADS = {
    "REMIND_1H": lambda now: (now + timedelta(hours=1), "كمان ساعة"),
    "REMIND_EVENING": lambda now: intents.promise_time({"evening"}, now),
    "REMIND_TOMORROW": lambda now: intents.promise_time({"tomorrow", "morning"}, now),
}
# A shared post or link (on Instagram also a shared reel/post or a story mention): read it like a text message
SHARE_KINDS = {"fallback", "share", "template", "ig_reel", "reel", "ig_post", "story_mention"}
PLACEHOLDERS = tuple(v for v in PLACEHOLDER.values() if v)
UNFILLED_RE = re.compile(r"\{[a-z_0-9]+\}")  # a template key that business.yaml doesn't define
# Catch-up of chats the bot never heard about (24 Oct 2026: 09:30-13:45 no webhook reached the PC, and hoba,
# EMY and BaTot waited hours on Instagram). Meta allows an answer within 24 hours of the customer's last message.
CATCHUP_WINDOW = 23.5 * 3600
CATCHUP_MIN_AGE = 90        # seconds: a message this new is the webhook's to answer
CATCHUP_MAX_TRIES = 2
LATE_SORRY_MINUTES = 10     # a catch-up answer after this long starts with «آسفين على التأخير»
PERSON_REPLY_MARGIN = 300   # seconds: a Page message this long after the bot's last one was written by a person
# A follow-up that failed for a temporary reason (internet, Meta hiccup) is tried again, every 15 minutes, 8 times.
FOLLOWUP_RETRY_MINUTES = 15
FOLLOWUP_MAX_TRIES = 8
# 25 Oct: «تحب تدفع بإنستاباي ولا محفظة؟» went to one customer four times. The bot never asks the same question twice
# within a day: it says the rest of the message without it, or, with nothing else to say, hands the chat to a person.
REPEAT_WINDOW = 24 * 3600
QUESTION_RE = re.compile(r"([^.!؟?\n]*[؟?])\s*$")  # the sentence a message ends on, if it's a question
LABEL_CACHE_SECONDS = 60     # how long a chat's Business Suite labels are trusted before they're read again
ONGOING_WINDOW = 24 * 3600   # the Page wrote in a chat this recently: Meta's automatic replies don't come mid-chat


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
        self._ai_pending: dict[str, int] = {}  # psid -> number of the latest message waiting for an AI reply
        self._ai_seq = 0
        self._tasks: set[asyncio.Task] = set()
        self._ai_retry: dict[str, tuple[int, float]] = {}  # psid -> (tries so far, when to try again)
        self._late_sorry: set[str] = set()  # chats whose next message starts with an apology for the wait
        self._label_cache: dict[str, tuple[float, str | None]] = {}  # psid -> (read at, a person label or None)
        self.catchup_status: dict = {}      # the last catch-up run, shown on /health and the admin page
        if hasattr(messenger, "channel_of"):
            messenger.channel_of = self.channel_of  # the send client needs to know who is on Instagram

    def channel_of(self, psid: str) -> str:
        """fb for Messenger, ig for Instagram Direct. Remembered from the webhook the person first wrote through."""
        return self.store.kv_get(f"chan:{psid}") or "fb"

    def reload(self, business: Business) -> None:
        """Use freshly loaded knowledge files without restarting."""
        self.biz = business
        self.brain.business = business

    # ------------------------------------------------------------------ webhook entry points
    async def handle_webhook(self, payload: dict) -> None:
        """Messenger arrives as object "page", Instagram Direct as object "instagram" (same Page, same app)."""
        if not isinstance(payload, dict) or payload.get("object") not in (None, "page", "instagram"):
            return
        channel = "ig" if payload.get("object") == "instagram" else "fb"
        if channel == "ig" and not self.s.instagram_enabled:
            return
        for entry in payload.get("entry") or []:
            if not isinstance(entry, dict):
                continue
            for event in entry.get("messaging") or []:
                if isinstance(event, dict):
                    await self._safe(self.handle_messaging(event, channel))
            for change in entry.get("changes") or []:
                if channel == "fb" and isinstance(change, dict) and change.get("field") == "feed":
                    await self._safe(self.handle_feed(change.get("value") or {}))

    async def _safe(self, coro) -> None:
        try:
            await coro
        except Exception:  # one bad event must not stop the others
            log.exception("event failed")

    async def handle_messaging(self, event: dict, channel: str = "fb") -> None:
        message = event.get("message")
        if message and message.get("is_echo"):
            await self._on_echo(event, channel)
            return
        psid = (event.get("sender") or {}).get("id")
        if not psid or psid in (self.s.page_id, self.s.ig_account_id):
            return
        if channel == "ig":
            if message and (message.get("is_deleted") or message.get("is_unsupported")):
                return  # an unsent message or one the API can't show; nothing to answer
            if self.store.kv_get(f"chan:{psid}") != "ig":
                self.store.kv_set(f"chan:{psid}", "ig")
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

    async def _on_echo(self, event: dict, channel: str = "fb") -> None:
        """A message the Page sent. Ours: ignore. A person's: step back. Meta's own automations: ignore."""
        message = event["message"]
        psid = (event.get("recipient") or {}).get("id")
        if not psid or self.store.seen(message.get("mid")):
            return
        app_id = str(message.get("app_id") or "")
        if message.get("metadata") == BOT_TAG or (self.s.app_id and app_id == self.s.app_id):
            return
        if hasattr(self.messenger, "is_own") and self.messenger.is_own(message.get("mid")):
            return  # Instagram echoes may carry neither our metadata nor our app id
        self.store.event(psid, "echo", {"app_id": app_id})
        if app_id and app_id in self.s.echo_ignore_app_ids:
            return
        now = time.time()
        conv = self.store.get(psid)
        last_c = (conv or {}).get("last_customer_at")
        if last_c and now - last_c < self.s.automation_echo_seconds and not self._page_wrote_before(psid, last_c):
            # An ad greeting or an instant reply arrives within seconds of a conversation's first message. Mid-chat,
            # a fast Page message is a person (25 Oct: Marco sent the InstaPay number within seconds, the bot took
            # it for an automation and kept asking which method).
            self.store.event(psid, "echo_ignored", {"app_id": app_id})
            return
        self.store.get_or_create(psid)
        if self.bot_owns(psid):
            self.store.add_message(psid, "human", message.get("text") or "[attachment]")
            self.store.event(psid, "echo_in_bot_chat", {"app_id": app_id})
            return
        if not last_c:
            # No customer message on record: a chat from before the bot, or a greeting sent just before the
            # customer's first message. Treat it as a person; the next customer message undoes it if it comes
            # within seconds (see _undo_automation_pause).
            self.store.kv_set(f"echo_first:{psid}", f"{now}")
        self.store.add_message(psid, "human", message.get("text") or "[attachment]")
        self.store.kv_set(f"person_wrote:{psid}", f"{now}")  # the chat is the person's for good (1 Nov 2026)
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
            self.store.kv_delete(f"person_wrote:{psid}")
            self.store.kv_set(f"echo_auto:{psid}", "1")  # that "person" was the ad's greeting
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
        if (known and known.get("stage") not in (None, "new")) or self.person_wrote(sender):
            self.store.event(sender, "comment_skipped", {"stage": known.get("stage")})
            return
        text = self.biz.text("opener" if self._discovery() else "first_reply")
        result = await self.messenger.private_reply(comment_id, text) or {}
        psid = result.get("recipient_id")
        if psid:  # their answer will arrive in Messenger: continue from the question we just asked
            conv = self.store.get_or_create(psid, source="comment")
            if conv.get("stage") == "new":
                self.store.add_message(psid, "bot", text)
                # The discovery opener asks their motive (5 Nov 2026); the price card asks their level.
                stage = "qualifying_reason" if self._discovery() else "qualifying_level"
                self.store.update(psid, stage=stage, product="a2", last_bot_at=time.time())
        if self.s.comment_public_reply:
            await self.messenger.comment_reply(comment_id, self.biz.text("comment_public_reply"))
        self.store.event("", "comment_replied", {"post": post_id})

    # ------------------------------------------------------------------ main flow
    async def on_customer_message(self, psid: str, text: str, payload: str | None, attachments: list,
                                  referral: dict | None = None) -> None:
        lock = self._locks.setdefault(psid, asyncio.Lock())
        async with lock:
            needs_ai = await self._on_customer_message(psid, text, payload, attachments, referral)
        if not needs_ai:
            return
        self._ai_seq += 1
        seq = self._ai_pending[psid] = self._ai_seq
        if self.s.ai_wait_seconds <= 0:
            await self._ai_after_wait(psid, seq, lock)
            return
        task = asyncio.create_task(self._ai_after_wait(psid, seq, lock))  # don't hold up other chats
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _ai_after_wait(self, psid: str, seq: int, lock: asyncio.Lock) -> None:
        """People often send 2-3 short messages in a row. Wait a few seconds: if another message that needs the
        AI comes in, only the last one is answered, with all of them in view. One AI call instead of three."""
        if self.s.ai_wait_seconds > 0:
            await self.messenger.typing(psid)
            await asyncio.sleep(self.s.ai_wait_seconds)
        async with lock:
            if self._ai_pending.get(psid) != seq:
                return  # a newer message took over and will answer this one too
            self._ai_pending.pop(psid, None)
            await self._ask_brain(psid)

    async def _on_customer_message(self, psid: str, text: str, payload: str | None, attachments: list,
                                   referral: dict | None, at: float | None = None) -> bool:
        """Handles everything the code can answer. Returns True when the AI should write the reply.
        at: when the customer wrote, if that was earlier than now (a catch-up), so Meta's 24 hours count from it."""
        now = time.time()
        ig = self.channel_of(psid) == "ig"
        if ig:
            source = "ig_ad" if (referral or {}).get("ad_id") else "instagram"
        else:
            source = "ad" if referral else "page"
        conv = self.store.get_or_create(psid, source=source)
        self._undo_automation_pause(psid, now, text, referral)
        text = (text or "").strip()
        kinds = {a.get("type") or "file" for a in attachments}
        if attachments and all((a.get("payload") or {}).get("sticker_id") for a in attachments):
            text, attachments, kinds = "تمام", [], set()  # a like/sticker after a question usually means "yes"
        elif kinds and kinds <= SHARE_KINDS:
            text, attachments, kinds = (text or "[shared a post]"), [], set()
        shown = text or ("[" + ",".join(sorted(kinds)) + "]" if kinds else "")
        self.store.add_message(psid, "customer", shown)
        fields: dict = {"last_customer_at": min(at or now, now), "followups_sent": 0}
        if referral and not ig and conv.get("source") != "ad":
            fields["source"] = "ad"
        elif ig and (referral or {}).get("ad_id") and conv.get("source") != "ig_ad":
            fields["source"] = "ig_ad"
        cell = None if conv.get("cell") else self._detect_cell(text, referral)
        if cell:
            fields["cell"] = cell
        self.store.update(psid, **fields)
        if cell:
            await self._label(psid, cell)
        conv = self.store.get(psid) or conv
        if text and intents.wants_data_deleted(text):
            await self._forget(psid, conv)
            return
        paying = bool(conv.get("payment_sent_at") or conv.get("screenshot_at"))
        signal = intents.payment_signal(text, paying) if text and not payload else None

        if self.store.kv_get("paused") == "1":
            return
        if conv.get("stage") in SILENT_STAGES or self.person_has(psid, conv, now):
            # 1 Nov 2026: a chat a person wrote in is theirs for good, not only for HUMAN_PAUSE_HOURS. The
            # unanswered-chat alert tells them the customer is waiting.
            if signal:  # a person owns this chat, but money talk can't wait for the unanswered-chat timer
                await self.notifier.alert(f"PAYMENT: {self._lead(psid)} wrote about a payment while a person owns "
                                          f"the chat. Answer from the inbox.")
            return
        label = await self._person_label(psid)
        if label:  # the team put the chat on a person in Business Suite
            self.store.event(psid, "held_by_label", {"label": label})
            log.info("held_by_label: lead %s has the label %s, the bot stays out", hash_id(psid), label)
            if signal:
                await self.notifier.alert(f"PAYMENT: {self._lead(psid)} wrote about a payment in a chat labelled "
                                          f"{label}. Answer from the inbox.")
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
            return False
        if intents.is_courtesy(text) and not self._bot_asked_question(psid):
            self.store.event(psid, "courtesy_no_reply", {})  # «ok» / «شكرا» after a statement needs no AI reply
            return False
        return True

    def _bot_asked_question(self, psid: str) -> bool:
        last = next((h["text"] for h in reversed(self.store.history(psid, 4)) if h["role"] == "bot"), "")
        return last.rstrip().endswith(("؟", "?"))

    def bot_owns(self, psid: str) -> bool:
        """2 Nov 2026: "Bot always" on the admin page (test chats, chats nobody wants to take). The bot answers here
        whatever happens: a person writing from the inbox, a hand-over, the Admin label. Alerts still go out."""
        return self.store.kv_get(f"bot_owns:{psid}") == "1"

    def set_bot_owns(self, psid: str, on: bool) -> None:
        if on:
            self.store.kv_set(f"bot_owns:{psid}", "1")
            self.store.kv_delete(f"person_wrote:{psid}")
            self.store.update(psid, paused_until=0, person_owns=0)
        else:
            self.store.kv_delete(f"bot_owns:{psid}")
        self.store.event(psid, "bot_owns" if on else "bot_owns_off", {})

    def person_has(self, psid: str, conv: dict | None = None, now: float | None = None) -> bool:
        """A person owns this chat: the bot doesn't write in it."""
        if self.bot_owns(psid):
            return False
        conv = conv if conv is not None else (self.store.get(psid) or {})
        now = now or time.time()
        return bool(conv.get("person_owns") or (conv.get("paused_until") or 0) > now or self.person_wrote(psid))

    async def answer_waiting(self, psid: str) -> bool:
        """After "Bot always" / "Bot back on": answer the customer's last message if it is still unanswered (within
        Meta's 24 h). Under the chat's lock: two clicks (2 Nov, 23:19:19 and 23:19:25) gave two answers at once."""
        async with self._locks.setdefault(psid, asyncio.Lock()):
            return await self._answer_waiting(psid)

    async def retry_ai(self, now: float | None = None) -> int:
        """Background job: chats where no model answered get another try once their wait is over."""
        now = now or time.time()
        done = 0
        for psid, (_, due) in list(self._ai_retry.items()):
            if due > now:
                continue
            async with self._locks.setdefault(psid, asyncio.Lock()):
                conv = self.store.get(psid) or {}
                if (conv.get("last_bot_at") or 0) > (conv.get("last_customer_at") or 0) or self.person_has(psid, conv):
                    self._ai_retry.pop(psid, None)  # answered meanwhile, or a person took it
                    continue
                await self._ask_brain(psid)
                done += 1
        return done

    async def _answer_waiting(self, psid: str) -> bool:
        conv = self.store.get(psid) or {}
        last_c, last_b = conv.get("last_customer_at") or 0, conv.get("last_bot_at") or 0
        history = self.store.history(psid, 4)
        if not history or history[-1]["role"] != "customer" or last_b > last_c or time.time() - last_c > 23.5 * 3600:
            return False
        if conv.get("stage") in SILENT_STAGES or self.store.kv_get("paused") == "1":
            return False
        await self._ask_brain(psid)
        return True

    def person_wrote(self, psid: str) -> bool:
        """A person (Marco, Bavly) wrote in this chat from the inbox: it's theirs, and the bot never writes there again.
        An ad greeting or instant reply that only looked like a person doesn't count, and "Bot back on" (the admin
        page) gives the chat back until the person writes again."""
        if self.bot_owns(psid):
            return False
        if self.store.kv_get(f"person_wrote:{psid}"):
            return True
        if self.store.kv_get(f"echo_auto:{psid}") or self.store.kv_get(f"bot_back:{psid}"):
            return False
        return any(h["role"] == "human" for h in self.store.history(psid, 40))  # chats from before 1 Nov 2026

    async def _route_text(self, psid: str, conv: dict, text: str) -> bool:
        """Fixed answers for what the week of 11-17 Oct showed people ask most. True if it answered.
        In a chat the bot handed over and got back, the scripted sale (opener, price hold, booking step) doesn't run:
        the AI reads the whole chat."""
        stage = conv.get("stage") or "new"
        scripted = not conv.get("person_owns")
        if stage == "lost_reason_pending":
            await self._on_lost_reason(psid, text[:200])
            return True
        if intents.wants_human(text):
            await self._start_callback(psid, text)  # 5 Nov 2026: their WhatsApp number and a time, then Marco calls
            return True
        if stage in CONTACT_STAGES and await self._on_contact_message(psid, conv, text):
            return True
        remind = intents.reminder_request(text, datetime.fromtimestamp(time.time(), self.tz))
        if remind is not None:
            await self._on_reminder_request(psid, conv, remind)
            return True
        if conv.get("payment_sent_at") and not conv.get("screenshot_at"):
            promise = intents.promise_to_pay(text, asked_when=stage == "awaiting_payment" and not conv.get("promise_at"))
            if promise:
                await self._on_promise(psid, conv, text, promise["when"])
                return True
        if scripted and stage in {"matching", "closing"} and not conv.get("payment_sent_at"):
            method, _ = intents.chosen_method(text, [m.name for m in self.biz.methods])
            if method and (conv.get("product") or "") not in SESSION_PRODUCTS and len(text.split()) <= 8:
                await self._send_payment_steps(psid, method)  # «انستاباي» typed after the pages is a yes
                return True
            if intents.wants_to_book(text):
                await self._book_now(psid, conv)  # «معاكم», «عايز أحجز»: now, and only now, the payment question
                return True
        if stage == "scheduling" and not conv.get("payment_sent_at") and self._answers_schedule(text):
            await self._on_slot(psid, conv, "وصلني")  # their words are in the chat for the person to read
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
        if intents.asks_for_link(text) and stage not in PAYING_STAGES and self._test_was_offered(psid):
            await self._send_test(psid)  # «فين اللينك؟» right after the test came up: send it, don't promise it
            return True
        long_question = intents.is_long_question(text)
        if intents.wants_demo(text) and stage not in PAYING_STAGES | {"offline_lead", "scheduling"} \
                and not self.store.kv_get(f"demo_sent:{psid}"):
            # 3-4 Nov 2026: three people asked to see or hear it before paying; none got a demo. The pages and an
            # Audio Books track go out at once. A long message with other questions: the AI answers the rest.
            await self._send_demo(psid, conv, text, check=not long_question)
            return not long_question
        if scripted and stage == "new" and not long_question and (topics or self._looks_like_opener(text)):
            await self._first_reply(psid, daily="daily" in topics, asked_price="price" in topics,
                                    services="services" in topics)
            return True
        if scripted and self._discovery() and stage in DISCOVERY_STAGES and "price" in topics \
                and not long_question and not self.store.kv_get(f"price_given:{psid}"):
            # 4 Nov: seven questions in one message got only «حاضر يا فندم، هقولك السعر بالظبط» and a question he had
            # already answered. A long message goes to the AI, which answers what they asked.
            await self._on_price_question(psid, conv, stage)
            return True
        card_at = float(self.store.kv_get(f"card_at:{psid}") or 0)
        covered = not self._discovery() or not (topics - {"details"})  # the discovery opener answers no topic
        if intents.is_icebreaker(text) and time.time() - card_at < ICEBREAKER_WINDOW and covered:
            # A second suggested question right after the card: it's already answered. Add only what's missing.
            if "daily" in topics and not self.store.kv_get(f"daily_sent:{psid}"):
                await self._say(psid, self.biz.text("daily_line"))
                self.store.kv_set(f"daily_sent:{psid}", "1")
            self.store.event(psid, "icebreaker_already_answered", {"topics": sorted(topics)})
            return True
        return False

    # ------------------------------------------------------------------ fixed steps
    def _discovery(self) -> bool:
        return (self.s.opener_style or "discovery") != "price"

    async def _first_reply(self, psid: str, daily: bool = False, asked_price: bool = False,
                           services: bool = False) -> None:
        """5 Nov 2026 (Bavly): the bot greets as Prof. Marco's personal assistant and asks what brings them to
        Italian before anything else. «What services do you offer?» gets one line on what we do first."""
        if self._discovery():
            key = "opener_price" if asked_price else "opener_services" if services else "opener"
            buttons, stage = self.biz.quick_replies("reason"), "qualifying_reason"
        else:
            key = "first_reply"
            buttons, stage = self.biz.quick_replies("level"), "qualifying_level"
        text = self.biz.text(key)
        if daily:  # «هل يمكنني الحصول على دروس إيطالي أونلاين كل يوم؟»: answer it in the same card
            head, _, question = text.rpartition("\n")
            text = f"{head}\n{self.biz.text('daily_line')}\n{question}" if head else text
            self.store.kv_set(f"daily_sent:{psid}", "1")
        await self._say(psid, text, buttons)
        self.store.kv_set(f"card_at:{psid}", f"{time.time()}")
        self.store.update(psid, stage=stage, product="a2")
        self.store.event(psid, "opener", {"style": "discovery" if self._discovery() else "price",
                                          "asked_price": asked_price, "services": services})
        if not self._discovery():
            self.store.kv_set(f"price_given:{psid}", "card")

    def _page_messages(self, psid: str) -> int:
        """How many messages the Page (the bot or a person) has sent in this chat."""
        return sum(1 for h in self.store.history(psid, 40) if h["role"] in ("bot", "human"))

    def _too_early_for_price(self, psid: str) -> bool:
        """1 Nov 2026: the price never goes out in the bot's first or second message of a chat. 5 Nov: unless the
        customer wrote the current price themselves (the ad shows it): holding it back then only sounds like a bot."""
        if self._page_messages(psid) + 1 >= PRICE_FROM_BOT_MESSAGE:
            return False
        return not self._customer_named_price(psid)

    def _customer_named_price(self, psid: str) -> bool:
        allowed = self.biz.allowed_prices()
        for h in self.store.history(psid, 20):
            if h["role"] != "customer":
                continue
            if any(m.group(1) in allowed for m in CUSTOMER_PRICE_RE.finditer(normalize_digits(h["text"] or ""))):
                return True
        return False

    # ------------------------------------------------------------------ discovery: motive, level, need
    @staticmethod
    def _missing(conv: dict) -> str | None:
        """What the bot still needs to learn before the offer, in the order it asks: reason (their motive),
        level, need. None when all three are known."""
        if not conv.get("reason") or conv.get("reason") == "unknown":
            return "reason"
        if conv.get("level") not in KNOWN_LEVELS:
            return "level"
        if conv.get("need") not in KNOWN_NEEDS:
            return "need"
        return None

    async def _ask_next(self, psid: str, just: str | None = None, label: bool = True) -> None:
        """The next discovery question, with a true line about what they just told us (label=False when the AI's
        reply already said it), or the offer once the motive, the level and the need are all known."""
        conv = self.store.get(psid) or {}
        missing = self._missing(conv)
        if missing == "reason":
            level = conv.get("level")
            if label and just == "level" and level in KNOWN_LEVELS:
                text = self.biz.text(f"ask_goal.{level}")  # a line about their level, then the motive question
            else:
                text = self.biz.text("reask_goal")
            self.store.update(psid, stage="qualifying_reason")
            await self._say(psid, text, self.biz.quick_replies("reason"))
        elif missing == "level":
            line = ""
            if label and just == "reason":
                try:
                    line = self.biz.text(f"ask_level.label.{conv.get('reason')}")
                except KeyError:
                    line = ""
            self.store.update(psid, stage="qualifying_level")
            await self._say(psid, "\n".join(p for p in (line, self.biz.text("ask_level.question")) if p),
                            self.biz.quick_replies("level"))
        elif missing == "need":
            await self._ask_need(psid, conv.get("reason") or "other", label=label, just=just)
        else:
            await self._send_offer(psid)

    async def _on_price_question(self, psid: str, conv: dict, stage: str) -> None:
        """A price question before the offer. Second message: the honest reason and the open question, no price.
        After one hold: every package with its price, then the open question."""
        card_at = float(self.store.kv_get(f"card_at:{psid}") or 0)
        if self._page_messages(psid) <= 1 and time.time() - card_at < PRICE_BURST_SECONDS:
            # Two price questions in quick succession: the opener already promised the price, so don't add a
            # second reply. Two answers in a row to one question read as a bot.
            self.store.event(psid, "price_ask_in_burst", {})
            return
        holds = int(self.store.kv_get(f"price_holds:{psid}") or 0)
        reason = conv.get("reason")
        if self._too_early_for_price(psid) or holds == 0:
            text, buttons = self._pending_question(stage, "reask", reason)
            await self._say(psid, self.biz.text("price_hold") + "\n" + text, buttons)
            self.store.kv_set(f"price_holds:{psid}", str(holds + 1))
            self.store.event(psid, "price_held", {"stage": stage, "page_messages": self._page_messages(psid)})
            return
        await self._price_now(psid, stage, reason)

    async def _price_now(self, psid: str, stage: str, reason: str | None = None) -> None:
        """Every package and its price at once, then the open question."""
        text, buttons = self._pending_question(stage, "overview", reason)  # not the hold's words: no repeat
        await self._say(psid, self.biz.text("price_overview") + "\n" + text, buttons)
        self.store.kv_set(f"price_given:{psid}", "asked")
        self.store.event(psid, "price_on_request", {"stage": stage})

    def _pending_question(self, stage: str | None, kind: str,
                          reason: str | None = None) -> tuple[str, list[tuple[str, str]]]:
        """The discovery question still open: the level, the goal, or the need.
        kind: reask | followup_1 | overview (after every package's price, worded unlike the reask before it)."""
        prefix = {"reask": "reask", "followup_1": "followup_1", "overview": "overview"}[kind]
        if stage == "qualifying_need":
            concentrix = reason == "concentrix"
            key = f"{prefix}_need" + ("_concentrix" if concentrix else "")
            return self.biz.text(key), self.biz.quick_replies("need_concentrix" if concentrix else "need")
        if stage == "qualifying_reason":
            return self.biz.text(f"{prefix}_goal"), self.biz.quick_replies("reason")
        return self.biz.text(f"{prefix}_level"), self.biz.quick_replies("level")

    async def _ask_need(self, psid: str, reason: str, label: bool = True, just: str | None = "reason") -> None:
        """The probing question before the offer (1 Nov 2026): one true line about what they just told us (their
        goal, or since 5 Nov their level), then what they need most. The answer picks the package: the book, or
        sessions one at a time."""
        self.store.update(psid, reason=reason, stage="qualifying_need")
        line = ""
        if label:
            level = (self.store.get(psid) or {}).get("level")
            key = f"ask_need.after_level.{level}" if just == "level" else f"ask_need.label.{reason}"
            try:
                line = self.biz.text(key)
            except KeyError:
                line = ""
        concentrix = reason == "concentrix"
        question = self.biz.text("ask_need.question_concentrix" if concentrix else "ask_need.question")
        await self._say(psid, "\n".join(p for p in (line, question) if p),
                        self.biz.quick_replies("need_concentrix" if concentrix else "need"))
        self.store.event(psid, "need_asked", {"reason": reason})

    def _offer_product(self, conv: dict) -> str:
        """Which offer fits: the book package (a1, a2, bundle) or sessions one at a time."""
        level, reason, need = conv.get("level"), conv.get("reason") or "", conv.get("need") or ""
        product = conv.get("product") or ""
        if product == "bundle":
            return product
        if product in SESSION_PRODUCTS and product != "conv_b1":
            return product  # they (or the AI) named it: «عايز محادثة بس»
        if reason == "concentrix":
            return "a1" if level == "beginner" else "concentrix"
        if reason == "italy" and level in UNSURE_LEVELS | {"beginner"}:
            return "italy"
        if level == "finished_a2":
            return "conv_b1"  # no B1 book: B1 is conversation sessions
        if need == "speaking" and level in {"finished_a1", "studying_a1"}:
            return "conv"
        return "a1" if level == "beginner" else "a2"

    async def _send_offer(self, psid: str, summary: bool = True) -> None:
        """The offer, once the level and the goal are known: their situation in one line, Prof. Marco and the
        sessions, the book as the tool, the price, and a no-oriented next step (sample pages, or the free test)."""
        conv = self.store.get(psid) or {}
        level, reason = conv.get("level"), conv.get("reason") or ""
        product = self._offer_product(conv)
        if product in SESSION_PRODUCTS:
            await self._send_session_offer(psid, product, summary)
            return
        unsure = level in UNSURE_LEVELS and product != "bundle"
        templates = self.biz.raw.get("templates") or {}
        parts = []
        if summary and level in {"beginner", "studying_a1", "finished_a1", "finished_a2"}:
            goal = str((templates.get("goal") or {}).get(reason) or "")
            parts.append(self.biz.text(f"summary.{level}", goal=goal))
        if reason == "concentrix" and level == "beginner":
            parts.append(self.biz.text("offer_concentrix_beginner"))  # the honest path to the interview
        elif level == "beginner" and conv.get("need") == "speaking":
            parts.append(self.biz.text("offer_beginner_speaking"))
        # 1 Nov 2026 (Bavly): the book with its Audio Books version and the pronunciation come first, «we are not
        # just selling a PDF book»; then Prof. Marco's sessions; then the price.
        if unsure:
            parts.append(self.biz.text("offer_book.any"))
        elif product == "bundle":
            parts.append(self.biz.text("offer_book.bundle"))
        else:
            book = self.biz.text(f"offer_book.{'a1' if product == 'a1' else 'a2'}")
            if product == "a2":
                book += str((templates.get("offer_unit") or {}).get(reason) or "")
            parts.append(book)
        parts.append(self.biz.text("offer_body"))
        if unsure:
            parts.append(self.biz.text("offer_book.unsure"))
        price_key = "offer_price_bundle" if product == "bundle" else "offer_price"
        parts.append(self.biz.text(price_key, price=self.biz.price_of(product)))
        if unsure:
            parts.append(self.biz.text("offer_close_test"))
            buttons = self.biz.quick_replies("test_offer")
        elif conv.get("samples_sent"):
            # 5 Nov 2026: they already saw the demo (they asked for it before the offer): don't offer it again.
            parts.append(self.biz.text("offer_close_after_demo"))
            buttons = self.biz.quick_replies("after_samples")
        else:
            parts.append(self.biz.text("offer_close"))
            buttons = self.biz.quick_replies("samples_a1" if product in {"a1", "bundle"} else "samples_a2")
        await self._say(psid, "\n".join(p for p in parts if p), buttons)
        self.store.update(psid, stage="matching", product=product, qualified=1)
        self.store.kv_set(f"price_given:{psid}", "offer")
        self.store.event(psid, "offer_sent", {"level": level or "unknown", "reason": reason or "unknown",
                                              "need": conv.get("need") or "unknown", "product": product})

    async def _send_session_offer(self, psid: str, product: str, summary: bool = True) -> None:
        """Sessions sold one at a time (conversation A1/A2 or B1, Concentrix, living in Italy): what it is, the price
        per session (or "the team confirms it" when business.yaml has none), then the time that suits them."""
        conv = self.store.get(psid) or {}
        level, reason = conv.get("level"), conv.get("reason") or ""
        templates = self.biz.raw.get("templates") or {}
        parts = []
        if summary and level in {"beginner", "studying_a1", "finished_a1", "finished_a2"}:
            goal = str((templates.get("goal") or {}).get(reason) or "")
            parts.append(self.biz.text(f"summary.{level}", goal=goal))
        pkg = self.biz.package(product)
        parts.append(f"{str(pkg.get('about') or '').strip()} {str(pkg.get('where') or '').strip()}".strip())
        price = self.biz.session_price(product)
        parts.append(self.biz.text("offer_session_price", price=price) if price
                     else self.biz.text("offer_session_no_price"))
        parts.append(self.biz.text("offer_session_close"))
        await self._say(psid, "\n".join(p for p in parts if p), self.biz.quick_replies("slots"))
        self.store.update(psid, stage="scheduling", product=product, qualified=1)
        if price:
            self.store.kv_set(f"price_given:{psid}", "offer")
        self.store.event(psid, "offer_sent", {"level": level or "unknown", "reason": reason or "unknown",
                                              "need": conv.get("need") or "unknown", "product": product})

    @staticmethod
    def _answers_schedule(text: str) -> bool:
        """In the scheduling step: «السبت بالليل» is a time; «هو مين المدرس؟» is a question for the AI."""
        t = normalize_text(text)
        if not t or t.rstrip().endswith(("؟", "?")) or len(t.split()) > 12:
            return False
        return not re.search(r"\b(?:ازاي|ايه|امتي|مين|فين|كام|بكام|هل|ليه|يعني)\b", t)

    async def _on_slot(self, psid: str, conv: dict, slot: str) -> None:
        """They said when suits them for sessions sold one at a time: a person confirms the time and the payment.
        Since 5 Nov 2026 their name and WhatsApp number come first, so Prof. Marco can set the time with them."""
        if slot in CALL_WHEN:
            self.store.update(psid, time_pref=slot)
        if self.biz.ask_contact_first and not (self.store.get(psid) or conv).get("contact_at"):
            await self._ask_contact(psid, "sessions", slot if slot in CALL_WHEN else "")
            return
        key = "slot_ack" if self.within_hours() else "slot_ack_closed"
        await self._say(psid, self.biz.text(key, slot=slot))
        product = conv.get("product") or "sessions"
        price = self.biz.session_price(product) if product in SESSION_PRODUCTS else None
        self.store.event(psid, "slot_picked", {"product": product})
        await self._handoff(psid, f"SESSIONS: wants {product} ({price + ' EGP/session' if price else 'price not set'}), "
                                  f"time: {slot}. Confirm the time and send the payment details", say=False)

    # ------------------------------------------------------------------ name, WhatsApp number and time (5 Nov 2026)
    async def _ask_contact(self, psid: str, purpose: str, slot: str = "") -> None:
        """purpose: payment (before the transfer details), sessions (before Prof. Marco sets a session time) or
        call (they asked to talk to Prof. Marco). The number they send stays in their message only."""
        self.store.kv_set(f"contact_for:{psid}", purpose)
        if purpose == "call":
            self.store.update(psid, stage="callback")
            await self._say(psid, self.biz.text("callback_ask"), self.biz.quick_replies("slots"))
        elif purpose == "sessions":
            self.store.update(psid, stage="awaiting_details")
            key = "details_ask_sessions_slot" if slot else "details_ask_sessions"
            await self._say(psid, self.biz.text(key, slot=slot))
        else:
            self.store.update(psid, stage="awaiting_details")
            await self._say(psid, self.biz.text("details_ask"))
        self.store.event(psid, "contact_asked", {"for": purpose})

    async def _on_contact_message(self, psid: str, conv: dict, text: str) -> bool:
        """A message while the bot waits for their WhatsApp number (and, for a call, the time). True if handled;
        False lets the AI answer a question first."""
        purpose = self.store.kv_get(f"contact_for:{psid}") or ("call" if conv.get("stage") == "callback" else "payment")
        pref = intents.time_pref(text)
        has_number = intents.has_whatsapp_number(text)
        fields: dict = {}
        if pref:
            fields["time_pref"] = pref
        if has_number:
            fields["contact_at"] = time.time()
        if fields:
            self.store.update(psid, **fields)
        conv = self.store.get(psid) or conv
        if conv.get("contact_at"):
            if purpose == "call" and not conv.get("time_pref"):
                await self._say(psid, self.biz.text("callback_time"), self.biz.quick_replies("slots"))
                return True
            await self._contact_done(psid, conv, purpose)
            return True
        if pref:  # the time came first: now the number
            key = "callback_number" if purpose == "call" else "details_number"
            await self._say(psid, self.biz.text(key, slot=pref))
            return True
        if purpose == "call":
            # Asked for Prof. Marco but sent no number or time: a person answers from the inbox.
            await self._handoff(psid, "CALLBACK: asked to talk to Prof. Marco and didn't leave a WhatsApp number. "
                                      "Answer from the inbox")
            return True
        words = len(normalize_text(text).split())
        if words <= 6 and not text.rstrip().endswith(("؟", "?")) and not self.store.kv_get(f"details_reasked:{psid}"):
            self.store.kv_set(f"details_reasked:{psid}", "1")
            await self._say(psid, self.biz.text("details_reask"))
            return True
        return False  # a question: the AI answers it and asks for the number again

    async def _contact_done(self, psid: str, conv: dict, purpose: str) -> None:
        self.store.kv_delete(f"contact_for:{psid}")
        self.store.event(psid, "contact_received", {"for": purpose, "time": conv.get("time_pref") or ""})
        await self._label(psid, "Contact")
        if purpose == "call":
            when = CALL_WHEN.get(conv.get("time_pref") or "", "في أقرب وقت")
            await self._say(psid, self.biz.text("callback_done", when=when))
            await self._handoff(psid, f"CALLBACK: wants Prof. Marco to call ({conv.get('time_pref') or 'any time'}). "
                                      f"The WhatsApp number is in the chat", say=False)
        elif purpose == "sessions":
            self.store.update(psid, stage="scheduling")
            await self._on_slot(psid, self.store.get(psid) or conv, conv.get("time_pref") or "وصلني")
        else:
            self.store.update(psid, stage="closing")
            await self._send_payment_steps(psid, int(conv.get("pay_method") or 1))

    async def _start_callback(self, psid: str, text: str) -> None:
        """«عايز أكلم بروف ماركو»: their WhatsApp number and the time that suits them, then Prof. Marco calls.
        Whatever they already gave (a number for the payment, a time) isn't asked again."""
        self.store.event(psid, "call_requested", {})
        self.store.kv_set(f"contact_for:{psid}", "call")
        self.store.update(psid, stage="callback")
        conv = self.store.get(psid) or {}
        if intents.has_whatsapp_number(text) or intents.time_pref(text):
            await self._on_contact_message(psid, conv, text)
        elif conv.get("contact_at") and conv.get("time_pref"):
            await self._contact_done(psid, conv, "call")
        elif conv.get("contact_at"):
            await self._say(psid, self.biz.text("callback_time"), self.biz.quick_replies("slots"))
        else:
            await self._ask_contact(psid, "call")

    async def _book_now(self, psid: str, conv: dict) -> None:
        """«عجبني، عايز أحجز» / «معاكم»: a yes, so now the payment choice (never before, never after the pages alone)."""
        if (conv.get("product") or "") in SESSION_PRODUCTS:
            await self._say(psid, self.biz.text("offer_session_close"), self.biz.quick_replies("slots"))
            self.store.update(psid, stage="scheduling")
            return
        await self._say(psid, self.biz.text("book_now") + "\n" + self.biz.choice_close(),
                        self.biz.quick_replies("payment"))
        self.store.update(psid, stage="closing")
        self.store.event(psid, "book_now", {"product": conv.get("product") or "unknown"})

    async def _forget(self, psid: str, conv: dict) -> None:
        """«احذف بياناتي»: confirm, delete everything about them, and tell the team (the Desk has their name)."""
        bought = bool(conv.get("screenshot_at") or conv.get("paid_at") or conv.get("payment_sent_at"))
        await self.messenger.send_text(psid, self.biz.text("data_deleted"))  # not stored: it would undo the delete
        lead = self._lead(psid)
        self.store.forget(psid)
        await self.notifier.alert(f"DELETE: {lead} asked to delete their data. The bot's copy is gone; "
                                  f"remove them from the Desk too" + (" (keep the payment row without the name)."
                                                                       if bought else "."))

    async def _offline_card(self, psid: str) -> None:
        await self._say(psid, self.biz.text("offline_card"))
        self.store.update(psid, stage="offline_lead")
        await self._label(psid, "Offline")

    async def _on_offline_details(self, psid: str) -> None:
        key = "offline_got_details" if self.within_hours() else "offline_got_details_closed"
        await self._say(psid, self.biz.text(key))
        await self._handoff(psid, "OFFLINE: the student's name, age and WhatsApp number came in. "
                                  "Send the centre schedule on WhatsApp", say=False)

    def _test_was_offered(self, psid: str) -> bool:
        """True if one of the bot's last two messages talked about the level test."""
        recent = [h["text"] for h in self.store.history(psid, 6) if h["role"] == "bot"][-2:]
        return any("اختبار" in t for t in recent)

    async def _send_test(self, psid: str) -> None:
        if not self.biz.placement_test_url:
            await self._handoff(psid, "wants the free level test; links.placement_test_url is empty. Send the link")
            return
        sent = await self._say_link(psid, self.biz.text("test_link"), self.biz.placement_test_button,
                                    self.biz.placement_test_url)
        if not sent:
            return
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
        discovery_tap = payload in LEVEL_PAYLOADS or payload in REASON_PAYLOADS or payload in NEED_PAYLOADS \
            or payload == "LEVEL_UNSURE"
        if self._discovery() and discovery_tap and (conv.get("stage") or "new") in PAYING_STAGES:
            await self._ask_brain(psid)  # an old level/goal button after the payment details: read it in context
        elif self._discovery() and (payload in LEVEL_PAYLOADS or payload == "LEVEL_UNSURE"):
            level = LEVEL_PAYLOADS.get(payload, "studying_a1")
            product = {"beginner": "a1", "finished_a2": "conv_b1"}.get(level, "a2")
            self.store.update(psid, level=level, product=product)
            await self._ask_next(psid, just="level")  # 5 Nov: the motive came first; next the need (or the motive)
        elif self._discovery() and payload == "REASON_OTHER" and conv.get("stage") == "qualifying_reason":
            self.store.update(psid, reason="other")
            await self._say(psid, self.biz.text("ask_goal_other"))  # their words, a summary, then the next question
        elif self._discovery() and payload in REASON_PAYLOADS:
            self.store.update(psid, reason=REASON_PAYLOADS[payload], qualified=1)
            await self._label(psid, "Qualified")
            await self._ask_next(psid, just="reason")  # their level, or the need if they already said it
        elif payload in NEED_PAYLOADS:
            fields = {"need": NEED_PAYLOADS[payload]}
            if payload in {"NEED_SOON", "NEED_OPEN"}:
                fields["note"] = "Concentrix interview " + ("within days" if payload == "NEED_SOON" else "date not set")
            self.store.update(psid, **fields)
            if self._discovery():
                await self._ask_next(psid, just="need")  # the offer, unless the motive or level is still missing
            else:
                await self._send_offer(psid)
        elif payload in SLOT_PAYLOADS and conv.get("stage") in CONTACT_STAGES:
            await self._on_contact_message(psid, conv, SLOT_PAYLOADS[payload])  # the time; the number may follow
        elif payload in SLOT_PAYLOADS:
            await self._on_slot(psid, conv, SLOT_PAYLOADS[payload])
        elif payload == "BOOK_NOW":
            await self._book_now(psid, conv)
        elif payload in LEVEL_PAYLOADS:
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
            book = "a1" if payload.endswith("A1") else "a2"
            product = conv.get("product") if conv.get("product") == "bundle" else book  # keep a bundle a bundle
            await self._send_samples(psid, product, book=book)
        elif payload.startswith("PAY_") and payload[4:].isdigit():
            await self._send_payment_steps(psid, int(payload[4:]))
        elif payload == "QUESTION":
            await self._say(psid, self.biz.text("question_prompt"))
        elif payload == "NOT_NOW":
            await self._say(psid, self.biz.text("not_now"))
        elif payload in CHECKIN_PAYLOADS:
            await self._on_checkin(psid, conv, CHECKIN_PAYLOADS[payload])
        elif payload in LOST_PAYLOADS:
            await self._on_lost_reason(psid, LOST_PAYLOADS[payload])
        elif payload in REMIND_PAYLOADS:
            at, said = REMIND_PAYLOADS[payload](datetime.fromtimestamp(time.time(), self.tz))
            await self._on_reminder_request(psid, conv, {"at": at, "said": said})
        else:  # unknown payload: let the model read the button title as text
            await self._ask_brain(psid)

    # ------------------------------------------------------------------ «لسه مهتم؟» and why not
    async def _on_checkin(self, psid: str, conv: dict, answer: str) -> None:
        self.store.update(psid, checkin=answer, followups_sent=3)
        self.store.event(psid, "checkin_answer", {"answer": answer})
        if answer == "yes":
            latest = self.store.get(psid) or conv
            if self._discovery() and latest.get("stage") in DISCOVERY_STAGES:
                text, buttons = self._pending_question(latest.get("stage"), "reask", latest.get("reason"))
            else:
                text, buttons = self._followup_1(latest)  # the next step from where they stopped
            await self._say(psid, self.biz.text("checkin_yes") + "\n" + text, buttons)
        elif answer == "later":
            await self._say(psid, self.biz.text("checkin_later"))
        else:
            await self._say(psid, self.biz.text("checkin_ask_reason"), self.biz.quick_replies("lost_reason"))

    async def _on_lost_reason(self, psid: str, reason: str) -> None:
        """reason: price | time | other_course | no_need | other (then their words come next) | their words."""
        if reason == "other":
            self.store.update(psid, stage="lost_reason_pending")
            await self._say(psid, self.biz.text("lost_ask_words"))
            return
        self.store.update(psid, stage="lost", lost_reason=reason, followups_sent=3)
        self.store.event(psid, "lost", {"reason": reason if reason in LOST_REASONS else "own words"})
        await self._label(psid, "Lost")
        if reason == "price":  # the one reason a person can still do something about
            await self._say(psid, self.biz.text("lost_price"))
            await self._handoff(psid, "LOST? said the price is the reason. Worth a personal message", say=False)
            return
        await self._say(psid, self.biz.text("lost_thanks"))
        await self.notifier.alert(f"LOST: {self._lead(psid)} isn't interested. Reason: {reason}")

    # ------------------------------------------------------------------ «فكرني بعد ساعة»
    async def _on_reminder_request(self, psid: str, conv: dict, remind: dict) -> None:
        if remind.get("at") is None:
            await self._say(psid, self.biz.text("reminder_ask_when"), self.biz.quick_replies("remind_when"))
            return
        at, said = remind["at"].timestamp(), remind.get("said") or ""
        note = self._reminder_topic(psid, conv)
        if at - time.time() > 23 * 3600:
            # Past Meta's 24-hour window the bot can't write first; a person can, from the inbox, for 7 days.
            await self._say(psid, self.biz.text("reminder_ack", when=said))
            await self.notifier.alert(f"REMIND: {self._lead(psid)} asked to be reminded {said} about {note}. That's "
                                      f"past the bot's 24-hour window: message them by hand then, from the inbox.")
            return
        self.store.update(psid, remind_at=at, remind_note=note)
        self.store.event(psid, "reminder_set", {"in_minutes": int((at - time.time()) / 60), "about": note})
        await self._say(psid, self.biz.text("reminder_ack", when=said))

    def _reminder_topic(self, psid: str, conv: dict) -> str:
        if conv.get("payment_sent_at") and not conv.get("screenshot_at"):
            return "payment"
        if self.store.kv_get(f"test_sent:{psid}") or self._test_was_offered(psid):
            return "test"
        return "general"

    async def _reminder_due(self, conv: dict, now: float) -> int:
        """At the time they asked for (even outside team hours: they chose it). Once."""
        psid = conv["psid"]
        self.store.update(psid, remind_at=None)
        owned = self.person_has(psid, conv, now)
        if owned or now - (conv.get("last_customer_at") or 0) > 23.5 * 3600 or self.store.kv_get("paused") == "1":
            await self.notifier.alert(f"REMIND: {self._lead(psid)} asked for a reminder about "
                                      f"{conv.get('remind_note') or 'the course'} now. Send it by hand from the inbox.")
            return 0
        note = conv.get("remind_note") or "general"
        if note == "test" and self.biz.placement_test_url:
            await self._say_link(psid, self.biz.text("reminder_test"), self.biz.placement_test_button,
                                 self.biz.placement_test_url)
        elif note == "payment":
            await self._say(psid, self.biz.payment_text("promise_reminder", conv.get("product"),
                                                        int(conv.get("pay_method") or 1)), messaging_type="UPDATE")
        else:
            await self._say(psid, self.biz.text("reminder_general"), messaging_type="UPDATE")
        self.store.event(psid, "reminder_sent", {"about": note})
        return 1

    async def _send_samples(self, psid: str, product: str, book: str | None = None) -> None:
        """The pages after the book offer («ابعت الـ Demo»). Since 5 Nov 2026 with an Audio Books track too."""
        book = book or ("a1" if product in {"a1", "bundle"} else "a2")
        self.store.update(psid, stage="closing", product=product)
        if await self._send_media(psid, book, self.biz.text("samples_caption", book=book.upper())):
            # 1 Nov 2026: their opinion, not «تحب تدفع بإنستاباي ولا محفظة؟». The payment question waits for a yes
            # («عجبني، عايز أحجز», «معاكم»).
            await self._say(psid, self.biz.text("samples_check"), self.biz.quick_replies("after_samples"))

    def _demo_book(self, conv: dict, text: str = "") -> str:
        """Which book's demo fits: the one they named, else A2 for people who finished A1, else A1 (most start
        from zero)."""
        words = set(re.findall(r"[a-z0-9]+", normalize_text(text)))
        if "a2" in words and "a1" not in words:
            return "a2"
        if "a1" in words:
            return "a1"
        if conv.get("level") in {"finished_a1", "finished_a2"}:
            return "a2"
        return "a1"

    async def _send_demo(self, psid: str, conv: dict, text: str = "", check: bool = True,
                         greet: bool = True) -> None:
        """«عايز أشوف ديمو», «ممكن نموذج صفحة ودقيقة صوت؟»: the pages and an Audio Books track at once, whatever
        the stage (3-4 Nov 2026: Hager, Mohamed and Hossam asked and got nothing). Before the offer it doesn't skip
        the discovery: their opinion first, then the bot keeps learning their motive, level and need."""
        stage = conv.get("stage") or "new"
        book = self._demo_book(conv, text)
        parts = [self.biz.text("greeting")] if stage == "new" and greet else []
        parts += [self.biz.text("demo_intro"), self.biz.text("samples_caption", book=book.upper())]
        if not await self._send_media(psid, book, "\n".join(parts)):
            return
        self.store.kv_set(f"demo_sent:{psid}", f"{time.time()}")
        offer_made = stage in {"matching", "closing"} or self.store.kv_get(f"price_given:{psid}") == "offer"
        if stage == "new":
            self.store.update(psid, stage="qualifying_reason" if self._discovery() else "qualifying_level",
                              product="a1" if book == "a1" else "a2")
        self.store.event(psid, "demo_sent", {"book": book, "stage": stage, "asked": True})
        if not check:
            return  # a long message: the AI answers their other questions next
        if offer_made:
            await self._say(psid, self.biz.text("samples_check"), self.biz.quick_replies("after_samples"))
        else:
            await self._say(psid, self.biz.text("demo_check"))

    async def _send_media(self, psid: str, book: str, caption: str) -> bool:
        """The caption, the sample pages and the Audio Books track(s) of one book. False if nothing went out (a
        person has the chat) or sending failed (then a person is called)."""
        pages, tracks = self.biz.sample_pages(book), self.biz.sample_audio(book)
        if not pages:
            await self._handoff(psid, f"wants {book.upper()} sample pages; none are configured. Send them by hand",
                                open_key="samples_missing")
            return False
        if not tracks:  # the pages alone: the caption mustn't promise a recording that isn't coming
            caption = caption.replace(self.biz.text("samples_caption", book=book.upper()),
                                      self.biz.text("samples_caption_no_audio", book=book.upper()))
        try:
            if not await self._say(psid, caption):
                return False  # a person has the chat now: no pictures or audio from the bot either
            for page in pages[:3]:
                await self.messenger.send_image(psid, page)
            for track in tracks[:2]:
                await self.messenger.send_audio(psid, track)
        except Exception:
            log.exception("sending the %s demo failed", book)
            await self._handoff(psid, f"sending {book.upper()} sample pages failed (the demo with its audio). "
                                      f"Send them by hand", open_key="samples_missing")
            return False
        self.store.update(psid, samples_sent=1)
        self.store.event(psid, "samples_media", {"book": book, "pages": len(pages[:3]), "audio": len(tracks[:2])})
        return True

    async def _send_payment_steps(self, psid: str, method_index: int) -> None:
        if not 1 <= method_index <= len(self.biz.methods):  # e.g. an old button after a method was removed
            await self._say(psid, self.biz.choice_close(), self.biz.quick_replies("payment"))
            return
        conv = self.store.get(psid) or {}
        if self.biz.ask_contact_first and not conv.get("contact_at"):
            # 5 Nov 2026 (Bavly): their name and WhatsApp number before the transfer details, not after the screenshot.
            self.store.update(psid, pay_method=str(method_index))
            await self._ask_contact(psid, "payment")
            return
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
        if kinds & {"image", "file"} and (conv.get("payment_sent_at") or conv.get("stage") == "awaiting_details"):
            # A transfer screenshot. Their name and WhatsApp number normally came before it (5 Nov 2026).
            key = "screenshot_received" if conv.get("contact_at") else "screenshot_received_need_contact"
            if not self.biz.ask_contact_first:
                key = "screenshot_received_need_contact"  # the old order: the number comes with the screenshot
            await self._say(psid, self.biz.text(key))
            self.store.update(psid, stage="payment_claimed", screenshot_at=time.time(), person_owns=1,
                              paused_until=time.time() + self.s.human_pause_hours * 3600)
            method = self.biz.method(int(conv.get("pay_method") or 1)).name
            await self.notifier.alert(f"PAYMENT: screenshot from {self._lead(psid)} ({method}). "
                                      f"Check the transfer, send the book and the Audio Books, and mark it paid.")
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
        today = datetime.fromtimestamp(time.time(), self.tz).strftime("%Y-%m-%d")
        key = f"ai_chat:{today}:{psid}"
        used = int(self.store.kv_get(key) or 0)
        if self.s.ai_per_chat_per_day and used >= self.s.ai_per_chat_per_day:
            # One chat shouldn't eat the free daily allowance meant for everyone: a person continues.
            await self._handoff(psid, f"{used} AI replies today in this chat; please continue by hand")
            return
        self.store.kv_set(key, str(used + 1))
        await self.messenger.typing(psid)
        history = self.store.history(psid, self.s.history_messages)
        decision: Decision = await self.brain.decide(conv, history)
        if decision.provider == "none":
            # 2 Nov 2026: Gemini timed out and Groq was at its minute limit; the customer got «ثانية واحدة، حد من
            # الفريق هيكمل» twice. A model is usually free again within a minute or two: wait and try again.
            tries = self._ai_retry.get(psid, (0, 0.0))[0]
            out_for_today = self.brain.router.seconds_until_available() is None  # waiting won't help till midnight
            if tries < len(AI_RETRY_SECONDS) and not out_for_today:
                self._ai_retry[psid] = (tries + 1, time.time() + AI_RETRY_SECONDS[tries])
                self.store.kv_set(key, str(used))  # a call that never happened doesn't count against the chat
                self.store.event(psid, "ai_retry_scheduled", {"try": tries + 1, "why": decision.note})
                log.warning("no model answered lead %s; trying again in %ss", hash_id(psid), AI_RETRY_SECONDS[tries])
                return
            decision.note = f"no model answered after {tries + 1} tries"
        self._ai_retry.pop(psid, None)
        self.store.event(psid, "ai_reply", {
            "provider": decision.provider, "action": decision.action, "stage": decision.stage,
            "blocked": decision.blocked, "fixes": decision.fixes,
        })
        await self._warn_ai_allowance(today)
        latest = self.store.get(psid) or conv  # a person may have replied while the model was writing
        if (latest.get("paused_until") or 0) > time.time() or self.store.kv_get("paused") == "1":
            self.store.event(psid, "reply_dropped", {"why": "a person took over while the model was writing"})
            return
        if decision.stage == "human":  # never a stage the bot stays in: a hand-over is an action
            decision.stage = None
            if decision.action != "handoff_human":
                decision.action = "handoff_human"
        if (conv.get("stage") or "") in CONTACT_STAGES:
            # Waiting for their name and WhatsApp number (5 Nov 2026): the code moves on once the number arrives.
            decision.stage = None
            if decision.action == "send_payment_steps":
                decision.action = "none"
        updates = {k: v for k, v in {
            "stage": decision.stage, "level": decision.level if decision.level != "unknown" else None,
            "reason": decision.reason if decision.reason != "unknown" else None,
            "product": decision.product if decision.product != "unknown" else None,
            "need": decision.need if decision.need != "unknown" else None,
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
        latest = self.store.get(psid) or conv
        now_stage = latest.get("stage")
        pushed = int(self.store.kv_get(f"price_holds:{psid}") or 0) >= 1  # asked the price again after a hold
        was = conv.get("stage") or "new"
        ask_next: str | None = None  # the discovery question the code asks after the AI's reply
        if self._discovery() and was in DISCOVERY_STAGES | {"new"} and now_stage not in PAYING_STAGES \
                and decision.action in {"none", "send_offer"}:
            # 5 Nov 2026: motive, level and need before the offer, in that order, skipping what they already said.
            missing = self._missing(latest)
            if decision.action == "none":
                if missing is None:
                    decision.action = "send_offer"  # they told us everything: the offer comes from the code
                elif missing != STAGE_ASKS.get(was):
                    ask_next = missing  # they answered what was asked (in their own words): the next question
            elif missing and not pushed:
                decision.action, ask_next = "none", missing  # an offer before we know them: one more question
        if decision.action == "send_demo" and decision.reply and decision.ends_with_question:
            # The demo ends with its own question («إيه رأيك في الشرح والنطق؟»): one question per message.
            question = question_of(decision.reply)
            rest = decision.reply.rstrip()[:-len(question)].rstrip(" \n،,:-") if question else decision.reply
            decision.reply = rest if len(normalize_text(rest).split()) >= 3 else ""
            decision.ends_with_question = False

        # 1 Nov 2026: no price in the bot's first two messages, whoever wrote it.
        if decision.reply and self._too_early_for_price(psid) and mentions_money(decision.reply):
            stage_now = now_stage if now_stage in DISCOVERY_STAGES else \
                ASK_STAGE.get(self._missing(latest) or "", "qualifying_reason")
            text, _ = self._pending_question(stage_now, "reask", latest.get("reason"))
            self.store.event(psid, "early_price_removed", {"draft": decision.reply[:120]})
            decision.reply = self.biz.text("price_hold") + "\n" + text
            decision.ends_with_question = True
            if decision.action == "send_offer":
                decision.action = "none"
        # 1 Nov 2026: the payment question only after they said yes («عايز أحجز», «معاكم») or named a method.
        safe_key = ""
        # 2 Nov 2026: payment details sent 9 days earlier (at the old price) let «أيوه، لسه مهتم» get the InstaPay
        # number. Only details sent in the last 48 hours mean they're in the middle of paying.
        paying_now = (time.time() - (latest.get("payment_sent_at") or 0) < PAYING_FRESH_SECONDS
                      or latest.get("stage") in {"payment_claimed", "paid"})
        if not paying_now and not self._customer_said_yes(history):
            safe_key = self._safe_question_key(psid, bool(latest.get("samples_sent")))
            if decision.action == "send_payment_steps":
                self.store.event(psid, "payment_question_held", {"why": "no yes from the customer"})
                decision.action, decision.reply = "none", self.biz.text(safe_key)
                decision.ends_with_question = True
            elif decision.reply and PAY_QUESTION_RE.search(question_of(decision.reply)):
                rest = decision.reply.rstrip()[:-len(question_of(decision.reply))].rstrip(" \n،,:-")
                self.store.event(psid, "payment_question_held", {"why": "the AI asked how they'd pay"})
                decision.reply = (rest + "\n" if rest else "") + self.biz.text(safe_key)
                decision.ends_with_question = True
            else:
                safe_key = ""

        buttons: list[tuple[str, str]] = []
        if ask_next and decision.ends_with_question:
            # The model asked its own probing question: the one-tap buttons for that step go under it.
            stage = ASK_STAGE[ask_next]
            buttons = self._pending_question(stage, "reask", latest.get("reason"))[1]
            self.store.update(psid, stage=stage)
            ask_next = None
        elif self._discovery() and decision.action == "none" and now_stage in DISCOVERY_STAGES \
                and decision.ends_with_question:
            buttons = self._pending_question(now_stage, "reask", latest.get("reason"))[1]  # one tap still works
        elif safe_key and latest.get("samples_sent"):
            buttons = self.biz.quick_replies("after_samples")  # «عجبني، عايز أحجز» is the way to the payment
        if decision.reply and decision.action not in {"send_payment_steps", "send_test"}:
            await self._say(psid, decision.reply, buttons)
        if ask_next:
            await self._ask_next(psid, label=False)  # the model's reply was the line about what they told us
        if decision.action == "send_offer":
            current = self.store.get(psid) or latest
            if self._too_early_for_price(psid) and self._missing(current):
                # The offer has the price, and this would be the bot's second message: one question first.
                await self._ask_next(psid, label=not decision.reply)
            else:
                await self._send_offer(psid, summary=False)  # the model's reply was the summary in their words
        elif decision.action == "request_call":
            customer = next((h["text"] for h in reversed(history) if h["role"] == "customer"), "")
            await self._start_callback(psid, customer)
        elif decision.action == "send_demo":
            customer = next((h["text"] for h in reversed(history) if h["role"] == "customer"), "")
            await self._send_demo(psid, self.store.get(psid) or latest, customer, greet=not decision.reply)
        elif decision.action == "send_test":
            await self._send_test(psid)  # the test text and its link button come from business.yaml
        elif decision.action == "send_samples":
            await self._send_samples(psid, (self.store.get(psid) or {}).get("product") or "a2")
        elif decision.action == "send_payment_steps":
            text = next((h["text"] for h in reversed(history) if h["role"] == "customer"), "")
            await self._payment_steps_for(psid, conv, text)
        elif decision.action == "notify_human":
            await self.notifier.alert(f"{self._lead(psid)}: {decision.note or 'needs attention'}")

    def _safe_question_key(self, psid: str, samples_sent: bool) -> str:
        """The question that replaces a payment question nobody asked for: one not already asked today."""
        keys = ("samples_check", "open_question") if samples_sent else ("open_question", "not_now")
        return next((k for k in keys if not self._repeated_question(psid, self.biz.text(k))), keys[-1])

    def _customer_said_yes(self, history: list[dict]) -> bool:
        """The customer's latest messages say they want to book or pay, or name a payment method."""
        names = [m.name for m in self.biz.methods]
        recent = [h["text"] for h in history if h["role"] == "customer"][-3:]
        return any(intents.wants_to_book(t) or intents.chosen_method(t, names)[0] for t in recent)

    async def _warn_ai_allowance(self, today: str) -> None:
        if self.brain.router.share_used() < 0.8 or self.store.kv_get("ai_warned") == today:
            return
        self.store.kv_set("ai_warned", today)
        usage = ", ".join(f"{n} {u['used']}/{u['limit']}" for n, u in self.brain.router.usage().items())
        await self.notifier.alert(f"AI: 80% of today's free AI replies are used ({usage}). When they run out, "
                                  f"new questions go to a person until midnight.")

    async def _payment_steps_for(self, psid: str, conv: dict, text: str) -> None:
        """The AI says they want to pay. Send the details of the method they named, or ask which one."""
        product = (self.store.get(psid) or conv).get("product")
        if product in SESSION_PRODUCTS:
            await self._on_slot(psid, self.store.get(psid) or conv, "وصلني")  # sessions: a person sets the time first
            return
        names = [m.name for m in self.biz.methods]
        choice, refused = intents.chosen_method(text, names)
        if not choice and not refused:
            # «ممكن رقم انستا؟» then «عشان حد من مصر يحولك»: the method can be in their message before this one.
            now = time.time()
            for h in reversed(self.store.history(psid, 8)[:-1]):
                if h["role"] != "customer" or now - (h.get("ts") or now) > 3600:
                    continue
                choice, refused = intents.chosen_method(h["text"], names)
                if choice or refused:
                    break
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
        if self.bot_owns(psid):
            self.store.event(psid, "handoff", {"why": why, "bot_owns": True})
            await self.notifier.alert(f"{self._lead(psid)} (bot-only chat, the bot keeps answering) would have gone "
                                      f"to a person: {why}")
            return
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
            psid = conv["psid"]
            failed = self.store.kv_get(f"fu_fail:{psid}")  # "tries:next try time" after a temporary failure
            if failed and float(failed.split(":")[1]) > now:
                continue
            try:
                sent += await self._followup_one(conv, now)
                if failed:
                    self.store.kv_delete(f"fu_fail:{psid}")
            except Exception as exc:  # one chat's problem must not stop the others
                tries = int(failed.split(":")[0]) + 1 if failed else 1
                if is_permanent(exc) or tries >= FOLLOWUP_MAX_TRIES:
                    # Outside the 24 hours, or the person blocked the Page: stop trying this chat.
                    log.warning("follow-up for lead %s stopped: %s", hash_id(psid), exc)
                    self.store.update(psid, followups_sent=3)
                    self.store.kv_delete(f"fu_fail:{psid}")
                    continue
                # Internet or Meta down for a while (24 Oct: 09:30-13:45): put it back and try again later.
                log.warning("follow-up for lead %s failed (try %s), trying again in %s min: %s", hash_id(psid),
                            tries, FOLLOWUP_RETRY_MINUTES, exc)
                self.store.update(psid, followups_sent=conv.get("followups_sent") or 0,
                                  remind_at=conv.get("remind_at"), promise_at=conv.get("promise_at"))
                self.store.kv_set(f"fu_fail:{psid}", f"{tries}:{now + FOLLOWUP_RETRY_MINUTES * 60}")
        return sent

    async def _followup_one(self, conv: dict, now: float) -> int:
        psid = conv["psid"]
        if conv.get("remind_at") and now >= conv["remind_at"]:
            return await self._reminder_due(conv, now)
        if conv.get("promise_at"):
            return await self._promise_due(conv, now)
        if self.person_has(psid, conv, now):
            return 0  # a person's chat: no follow-ups from the bot, ever (1 Nov 2026)
        if conv.get("stage") in {"new", "lost", "lost_reason_pending"} | SILENT_STAGES or conv.get("checkin"):
            return 0
        last_c, last_b = conv.get("last_customer_at"), conv.get("last_bot_at")
        if not last_c or not last_b or last_b < last_c:
            return 0  # never wrote, or it's our turn (the unanswered-chat check covers that)
        since_customer = now - last_c
        done = conv.get("followups_sent") or 0
        if not self.in_send_window(now):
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
        last_chance = self._last_in_hours_chance(now, last_c + 23.5 * 3600)
        if done < 2 and now - last_b >= 3600 and (since_customer >= self.s.followup_2_minutes * 60 or last_chance):
            # «لسه مهتم؟» with one-tap answers; a "no" asks why. The last message the bot may send unasked.
            self.store.update(psid, followups_sent=2)
            self.store.event(psid, "checkin_sent", {"hours_quiet": round(since_customer / 3600, 1)})
            await self._say(psid, self.biz.text("checkin"), self.biz.quick_replies("checkin"), messaging_type="UPDATE")
            return 1
        return 0

    def _last_in_hours_chance(self, now: float, window_closes: float) -> bool:
        """True if, after the next half hour, there's no time inside team hours before Meta's window closes."""
        t = now + 1800
        while t < window_closes:
            if self.in_send_window(t):
                return False
            t += 1800
        return True

    async def _promise_due(self, conv: dict, now: float) -> int:
        """Nothing before the time they chose; at that time, the amount and the details, once."""
        psid = conv["psid"]
        if now < conv["promise_at"]:
            return 0  # no "reminder to pay" before the time they picked
        self.store.update(psid, promise_at=None)
        last_c = conv.get("last_customer_at") or 0
        if conv.get("screenshot_at") or conv.get("stage") in SILENT_STAGES:
            return 0
        owned = self.person_has(psid, conv, now)
        if owned or now - last_c > 23.5 * 3600 or self.store.kv_get("paused") == "1":
            await self.notifier.alert(f"PROMISE: {self._lead(psid)} said they'd pay {conv.get('promise_said') or ''} "
                                      f"and no screenshot came. Follow up by hand from the inbox.")
            return 0
        text = self.biz.payment_text("promise_reminder", conv.get("product"), int(conv.get("pay_method") or 1))
        await self._say(psid, text, messaging_type="UPDATE")
        self.store.update(psid, followups_sent=max(1, conv.get("followups_sent") or 0))
        return 1

    def _followup_1(self, conv: dict) -> tuple[str, list[tuple[str, str]]]:
        if conv.get("stage") == "awaiting_details":
            return self.biz.text("followup_1_details"), []
        if conv.get("stage") == "callback":
            return self.biz.text("followup_1_callback"), self.biz.quick_replies("slots")
        # 5 Nov 2026: a demo sent before the offer doesn't end the discovery: the open question, not «عجبتك؟» with a
        # «عايز أحجز» button before they know the package or its price.
        if self._discovery() and conv.get("stage") in DISCOVERY_STAGES and not conv.get("payment_sent_at"):
            return self._pending_question(conv.get("stage"), "followup_1", conv.get("reason"))
        if conv.get("payment_sent_at"):
            text = self.biz.payment_text("followup_1_awaiting_payment", conv.get("product"),
                                         int(conv.get("pay_method") or 1))
            return text, []
        if conv.get("stage") == "scheduling":
            return self.biz.text("followup_1_slots"), self.biz.quick_replies("slots")
        if conv.get("samples_sent"):
            # 1 Nov 2026: their opinion of the pages, not the payment question.
            return self.biz.text("followup_1_after_samples"), self.biz.quick_replies("after_samples")
        key = "samples_a1" if conv.get("product") == "a1" else "samples_a2"
        return self.biz.text("followup_1_no_samples"), self.biz.quick_replies(key)

    async def check_unanswered(self, now: float | None = None) -> int:
        """Alerts a person, once per customer message, when a chat has waited too long for any reply."""
        now = now or time.time()
        if not self.in_send_window(now):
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

    # ------------------------------------------------------------------ a person took over, then went quiet
    async def step_in(self, now: float | None = None) -> int:
        """A person took over a chat by replying from the inbox, the customer wrote again, and nobody has answered for
        PERSON_REPLY_GRACE_MINUTES (24 Oct: Jana asked how to book at 14:26 and waited while the bot stayed out for 12
        hours). The bot answers and takes the chat back; the person's next reply pauses it again. Chats the bot handed
        over itself (a request for a person, a payment problem) and payment checks stay with the person."""
        now = now or time.time()
        grace = self.s.person_reply_grace_minutes * 60
        if grace <= 0 or self.store.kv_get("paused") == "1":
            return 0
        # 1 Nov 2026 (Bavly): "if a person handles the chat, the bot should never touch that chat again". Every chat
        # this would step into has a person's message in it, so stepping in is off; the unanswered-chat alert stays.
        return 0
        answered = 0
        for conv in self.store.awaiting_reply(older_than=now - grace, newer_than=now - CATCHUP_WINDOW):
            psid = conv["psid"]
            owned = conv.get("person_owns") or (conv.get("paused_until") or 0) > now
            if not owned or conv.get("stage") in SILENT_STAGES:
                continue
            stamp = f"{conv['last_customer_at']:.0f}"
            if self.store.kv_get(f"stepped_in:{psid}") == stamp:
                continue  # once per customer message
            if await self._person_label(psid):
                continue  # labelled for a person in Business Suite: the unanswered-chat alert covers it
            history = self.store.history(psid, self.s.history_messages)
            if next((h["role"] for h in reversed(history) if h["role"] != "customer"), None) != "human":
                continue  # the last word on our side was the bot's hand-over: a person was promised
            last_text = self.store.last_customer_text(psid)
            if intents.is_courtesy(last_text) or last_text.startswith("["):
                continue  # «شكرا» needs nothing; a photo or voice note needs a person's eyes
            self.store.kv_set(f"stepped_in:{psid}", stamp)
            self.store.update(psid, paused_until=0, person_owns=0)
            minutes = int((now - conv["last_customer_at"]) / 60)
            self.store.event(psid, "bot_stepped_in", {"waited_min": minutes})
            self._late_sorry.add(psid)
            try:
                async with self._locks.setdefault(psid, asyncio.Lock()):
                    await self._ask_brain(psid)
            except Exception:
                log.exception("stepping in failed for lead %s", hash_id(psid))
                self.store.update(psid, paused_until=conv.get("paused_until") or 0,
                                  person_owns=conv.get("person_owns") or 0)
                continue
            finally:
                self._late_sorry.discard(psid)
            await self.notifier.alert(f"{self._lead(psid)} waited {minutes} min after a person took over, so the bot "
                                      f"answered and has the chat again. Reply from the inbox to take it back.")
            answered += 1
        return answered

    # ------------------------------------------------------------------ catch-up
    async def catch_up(self, now: float | None = None) -> dict:
        """Reads the Messenger and Instagram inbox and answers every chat where the customer wrote last, within
        Meta's 24 hours, with a message the bot never received: the PC was off, the internet or ngrok dropped, or
        Meta never delivered the webhook. Chats someone answered, or that a person owns, are left alone."""
        now = now or time.time()
        status: dict = {"at": datetime.fromtimestamp(now, self.tz).strftime("%a %d %b %H:%M"), "channels": {}}
        if self.store.kv_get("paused") == "1" or not hasattr(self.messenger, "recent_threads"):
            status["skipped"] = "the bot is paused" if self.store.kv_get("paused") == "1" else "no inbox access"
            self.catchup_status = status
            return status
        for channel in ["fb"] + (["ig"] if self.s.instagram_enabled else []):
            info: dict = {"chats_checked": 0, "answered": 0}
            try:
                threads = await self.messenger.recent_threads(channel, since=now - CATCHUP_WINDOW)
            except Exception as exc:
                info["error"] = _safe_error(exc)
                log.warning("catch-up could not read %s chats: %s", channel, info["error"])
                status["channels"][channel] = info
                continue
            read = (getattr(self.messenger, "last_read", None) or {}).get(channel)
            if read:
                info["meta_returned"] = dict(read)  # chats Meta listed, how many are from the last 24 h, ...
            for thread in threads:
                info["chats_checked"] += 1
                try:
                    if await self._catch_up_thread(thread, now):
                        info["answered"] += 1
                except Exception as exc:
                    log.exception("catch-up failed for lead %s", hash_id(thread.psid))
                    info["failed"] = info.get("failed", 0) + 1
                    info["error"] = _safe_error(exc)
            status["channels"][channel] = info
        self.catchup_status = status
        return status

    async def _catch_up_thread(self, thread: Thread, now: float) -> bool:
        """True if the bot answered this chat now."""
        pending: list[ThreadMessage] = []   # the customer's messages since the last real answer
        items: list[ThreadMessage] = []     # the same, with instant automatic replies in between
        answer, answer_auto = None, False   # the last real answer (the bot or a person)
        for m in thread.messages:
            quick = bool(pending) and m.ts - pending[-1].ts <= self.s.automation_echo_seconds
            if not m.from_page:
                pending.append(m)
                items.append(m)
            elif quick and not self.store.was_seen(pending[-1].mid):
                items.append(m)  # an auto-reply or ad greeting to a message the bot never got: not an answer
            else:
                pending, items, answer, answer_auto = [], [], m, quick
        if not pending:
            if answer and not answer_auto:
                self._note_person_reply(thread, answer, now)
            return False
        newest = pending[-1]
        age = now - newest.ts
        if age > CATCHUP_WINDOW or age < CATCHUP_MIN_AGE or self.store.was_seen(newest.mid):
            return False  # too old for Meta, still the webhook's turn, or the bot already had it
        conv = self.store.get(thread.psid)
        if conv and (conv.get("last_customer_at") or 0) >= newest.ts - 60:
            return False  # the webhook brought a message from them at about that time (the two ids can differ)
        if answer and not answer_auto and await self._person_answered_before(thread, answer, pending, now):
            return False
        tries_key = f"catchup_try:{newest.mid}"
        tries = int(self.store.kv_get(tries_key) or 0)
        if tries >= CATCHUP_MAX_TRIES:
            return False
        psid = thread.psid
        if thread.channel == "ig" and self.store.kv_get(f"chan:{psid}") != "ig":
            self.store.kv_set(f"chan:{psid}", "ig")
        for m in pending:
            self.store.seen(m.mid)  # claim them: a late webhook delivery must not answer them a second time
        before = (self.store.get(psid) or {}).get("last_bot_at") or 0
        try:
            await self._catch_up_answer(thread, items, pending, now)
        except Exception:
            if ((self.store.get(psid) or {}).get("last_bot_at") or 0) == before:  # nothing went out: try again
                self.store.update(psid, last_customer_at=(conv or {}).get("last_customer_at"))
                self.store.kv_set(tries_key, str(tries + 1))
                for m in pending:
                    self.store.unsee(m.mid)
                if tries + 1 >= CATCHUP_MAX_TRIES:
                    await self.notifier.alert(f"{self._lead(psid)} wrote while the bot was offline and the bot "
                                              f"couldn't answer. Answer from the inbox.")
            raise
        finally:
            self._late_sorry.discard(psid)
        self.store.kv_delete(tries_key)
        return ((self.store.get(psid) or {}).get("last_bot_at") or 0) > before

    async def _catch_up_answer(self, thread: Thread, items: list[ThreadMessage], pending: list[ThreadMessage],
                               now: float) -> None:
        """Answers the missed messages as one, the way the webhook would have, with the earlier ones in the history."""
        psid, newest = thread.psid, pending[-1]
        autos = [i for i, m in enumerate(items) if m.from_page]
        after_auto = items[autos[-1] + 1:] if autos else []
        answer_msgs = after_auto or pending  # what they wrote after the auto-reply, or everything if nothing came
        context = [m for m in items if m not in answer_msgs]
        conv = self.store.get_or_create(psid, source="instagram" if thread.channel == "ig" else "page")
        for m in context:
            shown = m.text or "[" + ",".join(m.kinds or ["attachment"]) + "]"
            self.store.add_message(psid, "bot" if m.from_page else "customer", shown)
        auto_asked = any(m.from_page and m.text.rstrip().endswith(("؟", "?")) for m in context)
        if (conv.get("stage") or "new") == "new" and thread.channel == "ig" and auto_asked:
            # Business Suite's Instagram auto-reply already greeted them and asked their level and goal.
            self.store.update(psid, stage="qualifying_level", product="a2")
            self.store.event(psid, "opener", {"style": "auto_reply", "asked_price": False})
            conv = self.store.get(psid) or conv
        texts = [m.text for m in answer_msgs if m.text]
        kinds = sorted({k for m in answer_msgs if not m.text for k in m.kinds})
        if not texts and not kinds:
            # Instagram doesn't say what a photo, sticker or voice note was. A person looks.
            self.store.add_message(psid, "customer", "[attachment]")
            self.store.update(psid, last_customer_at=newest.ts)
            await self.notifier.alert(f"{self._lead(psid)} sent a photo, sticker or voice note while the bot was "
                                      f"offline. Answer from the inbox.")
            return
        text = "\n".join(texts)
        screenshot = bool(conv.get("payment_sent_at")) and bool(set(kinds) & {"image", "file"})
        attachments = [{"type": k, "payload": {}} for k in kinds] if kinds and (screenshot or not texts) else []
        if now - newest.ts >= LATE_SORRY_MINUTES * 60:
            self._late_sorry.add(psid)
        lock = self._locks.setdefault(psid, asyncio.Lock())
        async with lock:
            if await self._on_customer_message(psid, text, None, attachments, None, at=newest.ts):
                await self._ask_brain(psid)
        self.store.event(psid, "caught_up", {"channel": thread.channel, "messages": len(pending),
                                             "waited_min": int((now - newest.ts) / 60)})

    async def _person_answered_before(self, thread: Thread, answer: ThreadMessage, pending: list[ThreadMessage],
                                      now: float) -> bool:
        """True if a person, not the bot, wrote the last Page message before the missed ones: the bot stays out.
        27 Oct 2026: Marco closed a sale (250 EGP, WhatsApp number taken), the customer wrote «اوك», and the
        catch-up answered 5 hours later with «آسفين جداً على التأخير... هتبدأ إيطالي من الصفر؟»."""
        psid = thread.psid
        known = self.store.get(psid) or {}
        bots_own = answer.ts <= (known.get("last_bot_at") or 0) + PERSON_REPLY_MARGIN \
            and (known.get("stage") or "new") != "new"
        if bots_own:
            return False
        self._note_person_reply(thread, answer, now)
        conv = self.store.get_or_create(psid, source="instagram" if thread.channel == "ig" else "page")
        owned = not self.bot_owns(psid) and (conv.get("person_owns") or (conv.get("paused_until") or 0) > now)
        if not owned and (conv.get("stage") or "new") != "new":
            return False  # an old reply of a person's; the bot has run this chat since: answer as usual
        for m in pending:
            self.store.seen(m.mid)
            self.store.add_message(psid, "customer", m.text or "[" + ",".join(m.kinds or ["attachment"]) + "]")
        self.store.update(psid, last_customer_at=pending[-1].ts)
        self.store.event(psid, "catch_up_left_to_person", {"messages": len(pending)})
        if not all(intents.is_courtesy(m.text) for m in pending if m.text):
            await self.notifier.alert(f"{self._lead(psid)} wrote after a person's reply while the bot was offline. "
                                      f"The bot stays out of a person's chat: answer from the inbox.")
        return True

    def _note_person_reply(self, thread: Thread, answer: ThreadMessage, now: float) -> None:
        """A Page message the bot didn't send and never heard of (its echo was lost while the bot was offline): a
        person answered. Step back as the echo would have, so the bot doesn't talk over them."""
        if now - answer.ts > self.s.human_pause_hours * 3600 or self.store.was_seen(answer.mid):
            return
        if self.bot_owns(thread.psid):
            return
        conv = self.store.get(thread.psid) or {}
        if answer.ts <= (conv.get("last_bot_at") or 0) + PERSON_REPLY_MARGIN:
            return  # the bot's own message, or a person's reply the bot already knows about
        self.store.seen(answer.mid)
        if thread.channel == "ig":
            self.store.kv_set(f"chan:{thread.psid}", "ig")
        self.store.get_or_create(thread.psid, source="instagram" if thread.channel == "ig" else "page")
        self.store.add_message(thread.psid, "human", answer.text or "[attachment]")
        self.store.kv_set(f"person_wrote:{thread.psid}", f"{answer.ts}")
        self.store.update(thread.psid, paused_until=answer.ts + self.s.human_pause_hours * 3600,
                          last_bot_at=answer.ts, person_owns=1)
        self.store.event(thread.psid, "human_took_over", {"via": "catch_up"})

    # ------------------------------------------------------------------ helpers
    async def _say(self, psid: str, text: str, quick_replies: list[tuple[str, str]] | None = None,
                   messaging_type: str = "RESPONSE") -> bool:
        """Sends one message. Returns False if it was held back."""
        if not text:
            return False
        if self.person_has(psid):
            # A person took the chat while this reply was on its way (their echo arrived in between), or wrote in it
            # earlier: a person's chat is theirs for good (1 Nov 2026).
            self.store.event(psid, "reply_dropped", {"why": "a person has the chat"})
            return False
        label = await self._person_label(psid)
        if label:
            self.store.event(psid, "reply_dropped", {"why": f"labelled {label}"})
            return False
        repeated = self._repeated_question(psid, text)
        if repeated:
            rest = text.rstrip()[:-len(repeated)].rstrip(" \n،,:-")
            if len(normalize_text(rest).split()) >= 3:
                self.store.event(psid, "repeat_trimmed", {"question": repeated[:60]})
                text, quick_replies = rest, None  # the buttons belonged to the question
            else:
                self.store.event(psid, "repeat_blocked", {"question": repeated[:60]})
                if messaging_type == "RESPONSE":  # they answered and the bot didn't understand: a person does
                    await self._handoff(psid, "the bot didn't understand their answer and would have asked the "
                                              "same question again. Read the chat and answer from the inbox")
                return False
        if self.s.live_mode and (any(p in text for p in PLACEHOLDERS) or UNFILLED_RE.search(text)):
            # A blank in business.yaml must never reach a customer as "[السعر]".
            log.error("held back a message with a blank placeholder: %s", text[:80])
            self.store.update(psid, paused_until=time.time() + self.s.human_pause_hours * 3600, person_owns=1)
            await self.notifier.alert(f"{self._lead(psid)} needs a person: a message had a blank from business.yaml "
                                      f"and was not sent. Fill business.yaml.")
            return False
        text = self._with_sorry(psid, text)
        await self.messenger.send_text(psid, text, quick_replies, messaging_type)
        self.store.add_message(psid, "bot", text)
        self.store.update(psid, last_bot_at=time.time(), last_buttons=json.dumps(quick_replies or [], ensure_ascii=False))
        return True

    def _repeated_question(self, psid: str, text: str) -> str:
        """The question text ends on, if the bot (or a person) already asked it in this chat today. Else ""."""
        mine = question_of(text)
        if not mine:
            return ""
        since = time.time() - REPEAT_WINDOW
        for h in self.store.history(psid, 30):
            if h["role"] in ("bot", "human") and (h.get("ts") or 0) >= since and same_question(question_of(h["text"]), mine):
                return mine
        return ""

    def _page_wrote_before(self, psid: str, before: float) -> bool:
        """The bot or a person had written in this chat (within a day) before the customer's message at `before`."""
        return any(h["role"] in ("bot", "human") and before - ONGOING_WINDOW <= (h.get("ts") or 0) < before
                   for h in self.store.history(psid, 30))

    async def _person_label(self, psid: str) -> str | None:
        """The Business Suite label (HUMAN_LABELS, e.g. Admin) that gives this chat to a person, if it has one.
        Meta doesn't show apps who a chat is assigned to, so the team marks it with a label. Read at most once a
        minute per chat; if Meta can't be asked, the chat counts as unlabelled (the bot keeps working)."""
        if not self.s.human_labels or not hasattr(self.messenger, "labels_of") or self.bot_owns(psid):
            return None
        now = time.time()
        cached = self._label_cache.get(psid)
        if cached and now - cached[0] < LABEL_CACHE_SECONDS:
            return cached[1]
        try:
            names = await self.messenger.labels_of(psid)
        except Exception as exc:
            log.warning("could not read the labels of lead %s: %s", hash_id(psid), _safe_error(exc))
            names = []
        wanted = {n.strip().lower() for n in self.s.human_labels}
        found = next((n for n in names if n.strip().lower() in wanted), None)
        self._label_cache[psid] = (now, found)
        return found

    async def _say_link(self, psid: str, text: str, title: str, url: str) -> bool:
        """A message with one named button that opens url. The customer sees the label, not the long address."""
        if not text or not url:
            return False
        if self.person_wrote(psid):
            self.store.event(psid, "reply_dropped", {"why": "a person has the chat"})
            return False
        if self.s.live_mode and (any(p in text for p in PLACEHOLDERS) or UNFILLED_RE.search(text)):
            return await self._say(psid, text)  # the same hold-back and alert as any message with a blank
        text = self._with_sorry(psid, text)
        await self.messenger.send_link(psid, text, title, url)
        self.store.add_message(psid, "bot", f"{text}\n[{title[:20]}: {url}]")
        self.store.update(psid, last_bot_at=time.time(), last_buttons="[]")
        return True

    def _with_sorry(self, psid: str, text: str) -> str:
        """The first message of a late catch-up answer starts with an apology for the wait."""
        if psid not in self._late_sorry:
            return text
        self._late_sorry.discard(psid)
        try:
            sorry = self.biz.text("late_sorry")
        except KeyError:
            sorry = "آسفين جداً على التأخير في الرد."
        return f"{sorry}\n{text}" if sorry else text

    def _typed_button(self, conv: dict, text: str) -> str | None:
        """Customers often type a button's text instead of tapping it. Only the buttons they were just shown count."""
        try:
            shown = json.loads(conv.get("last_buttons") or "[]")
        except ValueError:
            return None
        typed = normalize_text(text)
        exact = next((payload for title, payload in shown if normalize_text(title) == typed), None)
        if exact or len(typed.split()) > 5 or not any(p.startswith("PAY_") for _, p in shown):
            return exact
        # The payment buttons were just shown and they typed the method their way: «انستا», «فودافون كاش».
        choice, _ = intents.chosen_method(text, [m.name for m in self.biz.methods])
        return f"PAY_{choice}" if choice and any(p == f"PAY_{choice}" for _, p in shown) else None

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
        where = "Instagram" if self.channel_of(psid) == "ig" else "Messenger"
        return (f"Lead {hash_id(psid)} ({where}, cell {conv.get('cell') or '-'}, stage {conv.get('stage') or '-'}, "
                f"last message {at})")

    def within_hours(self, now: float | None = None) -> bool:
        """Customer-facing: is the team "open"? Always, when hours.always_open (2 Nov 2026)."""
        if self.biz.always_open:
            return True
        return self.in_send_window(now)

    def in_send_window(self, now: float | None = None) -> bool:
        """When the bot may write unasked (follow-ups, check-ins) and alert the team: start to end, Cairo time."""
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


def question_of(text: str) -> str:
    """The question a message ends on (its last sentence, as written), or "" if it doesn't end on one."""
    m = QUESTION_RE.search((text or "").strip())
    return m.group(1).strip() if m else ""


def _question_key(question: str) -> str:
    t = re.sub(r"[^\w]+", " ", normalize_text(question)).strip()
    return re.sub(r"^و(?=\S{2,})", "", t)  # «وإيه اللي...» asks the same as «إيه اللي...»


def same_question(a: str, b: str) -> bool:
    """Two questions that ask the same thing in (nearly) the same words."""
    ka, kb = _question_key(a), _question_key(b)
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    return min(len(ka), len(kb)) >= 15 and SequenceMatcher(None, ka, kb).ratio() >= 0.9


def _safe_error(exc: BaseException) -> str:
    """An error for /health and the admin page: short, and never anything that could carry the access token."""
    text = str(exc) or type(exc).__name__
    return type(exc).__name__ if "access_token" in text else text[:200]
