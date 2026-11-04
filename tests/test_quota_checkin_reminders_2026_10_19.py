"""19 Oct: saving the free AI quota, «لسه مهتم؟» with reasons, and «فكرني بعد ...» reminders.

Built from the first live test (18 Oct, 00:26-00:31): «ok» and «3ayz aklm Prof Marco» each used an AI call, and
«tfekrny a3ml el test kman 15 min» got the test link again instead of a reminder."""
from __future__ import annotations

import asyncio
import dataclasses
import json
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

from app.llm import DailyBudget, MockProvider, build_router
from app.main import build_bot
from app.messenger import DryRunMessenger
from app.store import Store
from tests.conftest import run

PRICE_Q = "كم سعر الدورة التدريبية؟"
CAIRO = ZoneInfo("Africa/Cairo")


def ai_calls(bot) -> int:
    return sum(len(p.calls) for p in bot.brain.router.providers if isinstance(p, MockProvider))


def new_bot(settings, **changes):
    return build_bot(dataclasses.replace(settings, **changes), httpx.AsyncClient(), store=Store(":memory:"),
                     messenger=DryRunMessenger(echo=False))


# ---------------------------------------------------------------------- AI quota
def test_a_burst_of_messages_gets_one_ai_reply(settings):
    bot = new_bot(settings, ai_wait_seconds=0.2)

    async def scenario():
        await bot.on_customer_message("q1", PRICE_Q, None, [])
        before = ai_calls(bot)
        await bot.on_customer_message("q1", "عندي سؤال", None, [])
        await bot.on_customer_message("q1", "الحصص بتبقى امتى؟", None, [])
        await bot.on_customer_message("q1", "وبتبقى قد ايه؟", None, [])
        await asyncio.sleep(0.5)
        assert ai_calls(bot) == before + 1  # three questions, one AI call that sees all three

    run(scenario())


def test_ai_still_answers_when_the_next_message_was_answered_by_code(settings):
    bot = new_bot(settings, ai_wait_seconds=0.2)

    async def scenario():
        await bot.on_customer_message("q2", PRICE_Q, None, [])
        before = ai_calls(bot)
        await bot.on_customer_message("q2", "الحصص بتبقى امتى؟", None, [])
        await bot.on_customer_message("q2", "عايز الكتابين", None, [])  # code notes the bundle, AI answers
        await asyncio.sleep(0.5)
        assert ai_calls(bot) == before + 1

    run(scenario())


def test_ok_after_a_statement_needs_no_ai(bot):
    async def scenario():
        await bot.on_customer_message("q3", "عايز اختبار تحديد مستوى", None, [])  # bot: link + "ابعتلي خلصت"
        before, sent = ai_calls(bot), len(bot.messenger.sent)
        await bot.on_customer_message("q3", "ok", None, [])
        assert ai_calls(bot) == before and len(bot.messenger.sent) == sent
        assert bot.store.events_of("courtesy_no_reply")

    run(scenario())


def test_tamam_after_a_question_still_goes_to_the_ai(bot):
    async def scenario():
        await bot.on_customer_message("q4", PRICE_Q, None, [])  # ends with a question
        before = ai_calls(bot)
        await bot.on_customer_message("q4", "تمام", None, [])
        assert ai_calls(bot) == before + 1

    run(scenario())


def test_asking_for_marco_takes_a_number_and_a_time_without_ai(bot):
    # 5 Nov 2026 (Bavly): «عايز أكلم بروف ماركو» leaves a WhatsApp number and a time; then Prof. Marco calls.
    async def scenario():
        await bot.on_customer_message("q5", PRICE_Q, None, [])
        before = ai_calls(bot)
        await bot.on_customer_message("q5", "tb ana 3ayz aklm Prof Marco", None, [])
        assert ai_calls(bot) == before
        assert "رقم الواتساب" in bot.messenger.sent[-1].text and bot.store.get("q5")["stage"] == "callback"
        await bot.on_customer_message("q5", "01012345678", None, [])
        await bot.on_customer_message("q5", "بالليل", "SLOT_EVENING", [])
        assert "هيكلمك بالليل" in bot.messenger.sent[-1].text
        assert bot.store.get("q5")["person_owns"] == 1 and ai_calls(bot) == before
        assert any("CALLBACK" in a for a in bot.notifier.sent)

    run(scenario())


def test_one_chat_cannot_use_more_than_its_daily_ai_replies(settings):
    bot = new_bot(settings, ai_per_chat_per_day=2)

    async def scenario():
        await bot.on_customer_message("q6", PRICE_Q, None, [])
        await bot.on_customer_message("q6", "الحصص امتى؟", None, [])
        await bot.on_customer_message("q6", "والجروب فيه كام واحد؟", None, [])
        before = ai_calls(bot)
        await bot.on_customer_message("q6", "والكتاب فيه كام وحدة؟", None, [])
        assert ai_calls(bot) == before  # the third AI reply of the day goes to a person instead
        assert any("AI replies today" in a for a in bot.notifier.sent)

    run(scenario())


def test_daily_ai_count_survives_a_restart_and_is_shared(settings):
    store = Store(":memory:")
    a = DailyBudget(5, store=store, name="gemini")
    for _ in range(3):
        assert a.try_take()
    b = DailyBudget(5, store=store, name="gemini")  # a restart, or the playground's own router
    assert b.used() == 3
    assert b.try_take() and b.try_take() and not b.try_take()


def test_router_reports_usage_and_team_is_warned_at_80_percent(settings):
    small = [dataclasses.replace(settings.providers[0], rpd=5)]
    bot = new_bot(settings, providers=small)

    async def scenario():
        await bot.on_customer_message("q7", PRICE_Q, None, [])
        for q in ("الحصص امتى؟", "الجروب فيه كام؟", "الكتاب فيه كام وحدة؟", "فيه شهادة؟"):
            await bot.on_customer_message("q7", q, None, [])
        assert bot.brain.router.usage()["mock"]["used"] == 4
        assert sum("80%" in a for a in bot.notifier.sent) == 1  # once a day

    run(scenario())


def test_health_shows_ai_use_today(settings):
    from fastapi.testclient import TestClient
    from app.main import create_app

    app = create_app(dataclasses.replace(settings, admin_token="x" * 20))
    with TestClient(app) as c:
        body = c.get("/health").json()
    assert body["ai_today"]["mock"] == {"used": 0, "limit": settings.providers[0].rpd}


def test_playground_counts_against_the_same_daily_allowance(settings):
    from fastapi.testclient import TestClient
    from app.main import create_app

    app = create_app(dataclasses.replace(settings, admin_token="x" * 20))
    with TestClient(app) as c:
        c.cookies.set("parla_admin", "x" * 20)
        c.post("/playground/send", json={"chat": "p1", "text": PRICE_Q}, headers={"x-admin-token": "x" * 20})
        c.post("/playground/send", json={"chat": "p1", "text": "الحصص امتى؟"}, headers={"x-admin-token": "x" * 20})
        assert c.get("/health").json()["ai_today"]["mock"]["used"] == 1


# ---------------------------------------------------------------------- «فكرني بعد ...»
def test_remind_me_in_15_minutes_sends_the_test_then(bot):
    async def scenario():
        await bot.on_customer_message("r1", "عايز اختبار تحديد مستوى", None, [])
        before = ai_calls(bot)
        await bot.on_customer_message("r1", "tb mmkn tfekrny a3ml el test kman 15 min", None, [])
        assert ai_calls(bot) == before
        assert "كمان 15 دقيقة" in bot.messenger.sent[-1].text
        conv = bot.store.get("r1")
        assert conv["remind_note"] == "test" and 14 * 60 < conv["remind_at"] - time.time() <= 15 * 60
        assert await bot.run_followups(now=conv["remind_at"] - 60) == 0
        assert await bot.run_followups(now=conv["remind_at"] + 30) == 1
        last = bot.messenger.sent[-1]
        assert last.kind == "link" and "بفكرك" in last.text
        assert bot.store.get("r1")["remind_at"] is None  # once

    run(scenario())


def test_remind_me_without_a_time_offers_buttons(bot):
    async def scenario():
        await bot.on_customer_message("r2", PRICE_Q, None, [])
        await bot.on_customer_message("r2", "ممكن تفكرني؟", None, [])
        assert [p for _, p in bot.messenger.sent[-1].quick_replies] == ["REMIND_1H", "REMIND_EVENING",
                                                                       "REMIND_TOMORROW"]
        await bot.on_customer_message("r2", "كمان ساعة", "REMIND_1H", [])
        assert 55 * 60 < bot.store.get("r2")["remind_at"] - time.time() <= 3600

    run(scenario())


def test_a_reminder_past_24_hours_goes_to_a_person(bot):
    async def scenario():
        await bot.on_customer_message("r3", PRICE_Q, None, [])
        await bot.on_customer_message("r3", "فكرني بعد 30 ساعة", None, [])
        assert not bot.store.get("r3")["remind_at"]
        assert any(a.startswith("REMIND") for a in bot.notifier.sent)

    run(scenario())


# ---------------------------------------------------------------------- «لسه مهتم؟»
async def _quiet_lead(bot, psid: str) -> dict:
    await bot.on_customer_message(psid, PRICE_Q, None, [])
    await bot.on_customer_message(psid, "هبدأ من الصفر", "LEVEL_BEGINNER", [])
    return bot.store.get(psid)


def test_checkin_yes_continues_from_where_they_stopped(bot):
    async def scenario():
        await _quiet_lead(bot, "c1")
        await bot.on_customer_message("c1", "أيوه، لسه مهتم", "CHECKIN_YES", [])
        last = bot.messenger.sent[-1]
        assert last.text.startswith("حلو جداً") and last.quick_replies  # plus the next step, with its buttons
        assert bot.store.get("c1")["checkin"] == "yes"

    run(scenario())


def test_checkin_later_stops_the_nudges(bot):
    async def scenario():
        conv = await _quiet_lead(bot, "c2")
        await bot.on_customer_message("c2", "مش دلوقتي", "CHECKIN_LATER", [])
        assert "جاهز" in bot.messenger.sent[-1].text
        assert await bot.run_followups(now=conv["last_customer_at"] + 20 * 3600) == 0

    run(scenario())


def test_checkin_no_asks_why_and_saves_the_reason(bot):
    async def scenario():
        await _quiet_lead(bot, "c3")
        await bot.on_customer_message("c3", "لا، مش مهتم", "CHECKIN_NO", [])
        assert [p for _, p in bot.messenger.sent[-1].quick_replies][0] == "WHY_PRICE"
        await bot.on_customer_message("c3", "لقيت كورس تاني", "WHY_OTHER_COURSE", [])
        conv = bot.store.get("c3")
        assert conv["stage"] == "lost" and conv["lost_reason"] == "other_course"
        assert all(c["psid"] != "c3" for c in bot.store.all_active())  # no more follow-ups

    run(scenario())


def test_price_as_the_reason_goes_to_a_person(bot):
    async def scenario():
        await _quiet_lead(bot, "c4")
        await bot.on_customer_message("c4", "لا، مش مهتم", "CHECKIN_NO", [])
        await bot.on_customer_message("c4", "السعر", "WHY_PRICE", [])
        assert bot.store.get("c4")["person_owns"] == 1
        assert any("price" in a for a in bot.notifier.sent)

    run(scenario())


def test_other_reason_is_saved_in_their_words(bot):
    async def scenario():
        await _quiet_lead(bot, "c5")
        await bot.on_customer_message("c5", "لا، مش مهتم", "CHECKIN_NO", [])
        await bot.on_customer_message("c5", "سبب تاني", "WHY_OTHER", [])
        before = ai_calls(bot)
        await bot.on_customer_message("c5", "مسافر الشهر الجاي ومش هلحق", None, [])
        assert ai_calls(bot) == before
        assert bot.store.get("c5")["lost_reason"] == "مسافر الشهر الجاي ومش هلحق"

    run(scenario())


def test_checkin_goes_out_before_the_window_closes_at_night(bot):
    """Last message 09:00: the 20-hour mark (05:00) is outside team hours and the window closes 08:30, so the
    check-in goes at the last in-hours moment the evening before."""
    bot.biz.raw["hours"] = {"timezone": "Africa/Cairo", "start": "10:00", "end": "22:00"}

    async def scenario():
        conv = await _quiet_lead(bot, "c6")
        t0 = datetime(2026, 10, 20, 9, 0, tzinfo=CAIRO).timestamp()
        bot.store.update("c6", last_customer_at=t0, last_bot_at=t0 + 5, followups_sent=1)
        at = lambda h, m=0: datetime(2026, 10, 20, h, m, tzinfo=CAIRO).timestamp()  # noqa: E731
        assert await bot.run_followups(now=at(18)) == 0       # plenty of team hours left
        assert await bot.run_followups(now=at(21, 35)) == 1   # the last chance before 22:00
        assert bot.messenger.sent[-1].text.rstrip().endswith("لسه حابب تبدأ الإيطالي مع Prof. Marco؟")

    run(scenario())


# ---------------------------------------------------------------------- 20 Oct: an ad burst must not hand chats over
def test_minute_window_reports_the_wait():
    from app.llm import MinuteWindow
    w = MinuteWindow(2)
    assert w.wait_seconds() == 0
    assert w.try_take() and w.try_take() and not w.try_take()
    assert 59 < w.wait_seconds() <= 60


def test_a_short_rate_limit_is_waited_out_not_handed_to_a_person(settings):
    from app.llm import RateLimited
    bot = new_bot(settings, ai_max_wait_seconds=10)

    class BusyOnce(MockProvider):
        tries = 0

        async def complete(self, messages, temperature, max_tokens):
            BusyOnce.tries += 1
            if BusyOnce.tries == 1:
                raise RateLimited(retry_after=0.1)  # what a 429 from Gemini becomes
            return json.dumps({"reply": "الحصص يوم السبت الساعة 12.", "action": "none"}, ensure_ascii=False)

    async def scenario():
        await bot.on_customer_message("b1", PRICE_Q, None, [])
        bot.brain.router.providers = [BusyOnce()]
        started = time.monotonic()
        await bot.on_customer_message("b1", "الحصص امتى؟", None, [])
        assert time.monotonic() - started >= 2  # it waited
        assert BusyOnce.tries == 2
        assert bot.messenger.sent[-1].text.startswith("الحصص يوم السبت")
        assert not bot.store.get("b1")["person_owns"]

    run(scenario())


def test_out_of_daily_budget_hands_over_at_once(settings):
    small = [dataclasses.replace(settings.providers[0], rpd=1)]
    bot = new_bot(settings, providers=small, ai_max_wait_seconds=30)

    async def scenario():
        await bot.on_customer_message("b2", PRICE_Q, None, [])
        await bot.on_customer_message("b2", "الحصص امتى؟", None, [])  # uses the only call of the day
        started = time.monotonic()
        await bot.on_customer_message("b2", "والجروب فيه كام؟", None, [])
        assert time.monotonic() - started < 2  # no point waiting for midnight
        assert bot.store.get("b2")["person_owns"] == 1

    run(scenario())
