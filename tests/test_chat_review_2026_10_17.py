"""Regression tests from the Messenger review of 11-17 Oct 2026 (35 leads, 1 sale).

Each test is one thing that went wrong in a real chat, written as the behaviour we want instead.
See docs/CHAT_REVIEW_2026-10-17.md for the evidence behind each one.
"""
import json
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app import intents
from app.llm import MockProvider
from tests.conftest import ROOT, TEST_PRICE, edit_business, make_bot, run, texts

CAIRO = ZoneInfo("Africa/Cairo")
PRICE_Q = "كم سعر الدورة التدريبية؟"
BOOKS_Q = "ما هي الكتب التي ستستخدم في الدراسة؟"
DAILY_Q = "هل يمكنني الحصول على دروس إيطالي أونلاين كل يوم؟"


def ai_calls(bot) -> int:
    return len(bot.store.events_of("ai_reply"))


# ---------------------------------------------------------------------- 20 of 35 never got a price
def test_meta_suggested_question_gets_the_price_card_at_once(bot):
    async def scenario():
        await bot.on_customer_message("i1", PRICE_Q, None, [])
        card = bot.messenger.sent[-1]
        assert str(TEST_PRICE) in card.text and "600" in card.text  # one book and both books
        assert "ساعة ونص" not in card.text and "سبت" in card.text   # group sessions: Saturday, 1 hour
        assert [p for _, p in card.quick_replies][0] == "LEVEL_BEGINNER"  # 8 of 10 were beginners
        assert "بخصوص" not in card.text
        assert ai_calls(bot) == 0

    run(scenario())


@pytest.mark.parametrize("opener", [PRICE_Q, BOOKS_Q, "ما تكلفة الخدمات التي تقدمها؟", "ممكن تفاصيل أكثر", "تفاصيل"])
def test_every_suggested_question_is_answered_with_the_price(bot, opener):
    async def scenario():
        await bot.on_customer_message("i2", opener, None, [])
        assert str(TEST_PRICE) in texts(bot)[-1]

    run(scenario())


def test_two_suggested_questions_in_a_row_get_one_card(bot):
    async def scenario():
        await bot.on_customer_message("i3", PRICE_Q, None, [])
        await bot.on_customer_message("i3", BOOKS_Q, None, [])
        assert len(texts(bot)) == 1
        assert bot.store.events_of("icebreaker_already_answered")
        assert ai_calls(bot) == 0

    run(scenario())


def test_daily_lessons_question_is_answered_inside_the_card(bot):
    async def scenario():
        await bot.on_customer_message("i4", DAILY_Q, None, [])
        card = texts(bot)[-1]
        assert "3 مرات" in card and "80" in card
        assert card.rstrip().endswith("؟")  # still ends with the level question
        await bot.on_customer_message("i4", PRICE_Q, None, [])
        assert len(texts(bot)) == 1

    run(scenario())


def test_daily_lessons_as_the_second_tap_adds_only_that_line(bot):
    async def scenario():
        await bot.on_customer_message("i5", PRICE_Q, None, [])
        await bot.on_customer_message("i5", DAILY_Q, None, [])
        assert len(texts(bot)) == 2 and "3 مرات" in texts(bot)[-1]
        await bot.on_customer_message("i5", DAILY_Q, None, [])
        assert len(texts(bot)) == 2

    run(scenario())


def test_a_real_question_right_after_the_card_still_gets_an_answer(bot):
    async def scenario():
        await bot.on_customer_message("i6", PRICE_Q, None, [])
        await bot.on_customer_message("i6", "طيب الكتاب فيه كام وحدة؟", None, [])
        assert len(texts(bot)) == 2 and ai_calls(bot) == 1

    run(scenario())


# ---------------------------------------------------------------------- 3 asked for the centre / the place, 2 more were offered it
def test_place_and_price_question_gets_the_centre_card(bot):
    async def scenario():
        await bot.on_customer_message("o1", "مساء النور عايز اعرف تفاصيل عن الكورس والمكان فين وسعر الليفل", None, [])
        card = texts(bot)[-1]
        assert "شبرا" in card and "80" in card and str(TEST_PRICE) in card
        assert bot.store.get("o1")["stage"] == "offline_lead"

    run(scenario())


def test_centre_lead_with_a_number_goes_to_a_person_with_an_alert(bot):
    async def scenario():
        await bot.on_customer_message("o2", PRICE_Q, None, [])
        await bot.on_customer_message("o2", "كورس في السنتر", "OFFLINE", [])
        assert "شبرا" in texts(bot)[-1]
        await bot.on_customer_message("o2", "يوسف ١٤ سنة 01012345678", None, [])
        assert "وصلت البيانات" in texts(bot)[-1]
        assert bot.store.get("o2")["paused_until"] > time.time()
        assert any("OFFLINE" in a for a in bot.notifier.sent)

    run(scenario())


def test_centre_question_mid_chat_also_gets_the_card(bot):
    async def scenario():
        await bot.on_customer_message("o3", PRICE_Q, None, [])
        await bot.on_customer_message("o3", "المكان فين؟", None, [])
        assert "شبرا" in texts(bot)[-1] and ai_calls(bot) == 0

    run(scenario())


# ---------------------------------------------------------------------- the level test: only when unsure
def test_unsure_button_sends_the_test_link(bot):
    async def scenario():
        await bot.on_customer_message("t1", PRICE_Q, None, [])
        await bot.on_customer_message("t1", "درست شوية", "LEVEL_UNSURE", [])
        assert "docs.google.com/forms" in texts(bot)[-1] and "20" in texts(bot)[-1]

    run(scenario())


def test_typed_test_request_sends_the_link(bot):
    async def scenario():
        await bot.on_customer_message("t2", "عايز اختبار تحديد مستوى", None, [])
        assert "docs.google.com/forms" in texts(bot)[-1]

    run(scenario())


def test_finished_test_goes_to_a_person_to_read_the_result(bot):
    async def scenario():
        await bot.on_customer_message("t5", "عايز اختبار تحديد مستوى", None, [])
        assert bot.store.get("t5")["stage"] == "qualifying_level"
        await bot.on_customer_message("t5", "خلصت", None, [])
        assert "النتيجة" in texts(bot)[-1]
        assert any(a.startswith("Lead") and "TEST" in a for a in bot.notifier.sent)
        assert bot.store.get("t5")["paused_until"] > time.time()

    run(scenario())


def test_entrance_exam_question_is_not_our_level_test(bot):
    async def scenario():
        await bot.on_customer_message("t3", PRICE_Q, None, [])
        await bot.on_customer_message("t3", "امتى اختبار القبول في دون بوسكو؟", None, [])
        assert "docs.google.com" not in texts(bot)[-1]

    run(scenario())


def test_missing_test_link_hands_over(knowledge_dir, settings):
    edit_business(knowledge_dir, lambda d: d["links"].update(placement_test_url=""))
    bot, client = make_bot(settings)

    async def scenario():
        await bot.on_customer_message("t4", PRICE_Q, None, [])
        await bot.on_customer_message("t4", "درست شوية", "LEVEL_UNSURE", [])
        assert any("level test" in a for a in bot.notifier.sent)
        await client.aclose()

    run(scenario())


# ---------------------------------------------------------------------- "بكرة الصباح احولك" (13 Oct)
def _fixed_clock(monkeypatch, local: datetime) -> list[float]:
    clock = [local.timestamp()]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    return clock


def test_promise_to_pay_tomorrow_morning_is_confirmed_and_kept(bot, monkeypatch):
    clock = _fixed_clock(monkeypatch, datetime(2026, 10, 13, 22, 30, tzinfo=CAIRO))

    async def scenario():
        await bot.on_customer_message("p1", PRICE_Q, None, [])
        await bot.on_customer_message("p1", "إنستاباي", "PAY_1", [])
        await bot.on_customer_message("p1", "تمام بكرة الصباح ان شاء الله احولك الفلوس ٣٥٠ تمام", None, [])
        assert "بكرة الساعة 11 الصبح" in texts(bot)[-1]
        conv = bot.store.get("p1")
        due = datetime.fromtimestamp(conv["promise_at"], CAIRO)
        assert (due.day, due.hour) == (14, 11)
        assert any(a.startswith("PAYMENT") for a in bot.notifier.sent) is False

        n = len(texts(bot))
        clock[0] += 2 * 3600 + 60  # the usual 2-hour nudge would fire here
        assert await bot.run_followups(now=clock[0]) == 0
        clock[0] = conv["promise_at"] + 60
        assert await bot.run_followups(now=clock[0]) == 1
        reminder = texts(bot)[-1]
        assert len(texts(bot)) == n + 1
        assert str(TEST_PRICE) in reminder and "حساب الاختبار 1" in reminder
        assert await bot.run_followups(now=clock[0] + 60) == 0  # once

    run(scenario())


def test_bare_time_after_we_asked_when_counts_as_a_promise(bot, monkeypatch):
    _fixed_clock(monkeypatch, datetime(2026, 10, 14, 15, 0, tzinfo=CAIRO))

    async def scenario():
        await bot.on_customer_message("p2", PRICE_Q, None, [])
        await bot.on_customer_message("p2", "محفظة", "PAY_2", [])
        assert texts(bot)[-1].rstrip().endswith("هتحوّل إمتى تقريباً؟")
        await bot.on_customer_message("p2", "بالليل", None, [])
        assert "8 ونص" in texts(bot)[-1] and bot.store.get("p2")["promise_at"]

    run(scenario())


def test_promise_past_the_24_hour_window_alerts_a_person(bot, monkeypatch):
    _fixed_clock(monkeypatch, datetime(2026, 10, 14, 15, 0, tzinfo=CAIRO))

    async def scenario():
        await bot.on_customer_message("p3", PRICE_Q, None, [])
        await bot.on_customer_message("p3", "إنستاباي", "PAY_1", [])
        await bot.on_customer_message("p3", "هحول اول الشهر", None, [])
        assert not bot.store.get("p3")["promise_at"]
        assert any(a.startswith("PROMISE") for a in bot.notifier.sent)

    run(scenario())


def test_a_person_in_the_chat_gets_the_alert_instead_of_the_customer(bot, monkeypatch):
    clock = _fixed_clock(monkeypatch, datetime(2026, 10, 13, 22, 30, tzinfo=CAIRO))

    async def scenario():
        await bot.on_customer_message("p4", PRICE_Q, None, [])
        await bot.on_customer_message("p4", "إنستاباي", "PAY_1", [])
        await bot.on_customer_message("p4", "بكرة الصبح هحولك", None, [])
        bot.store.update("p4", person_owns=1)
        n = len(texts(bot))
        clock[0] = bot.store.get("p4")["promise_at"] + 60
        assert await bot.run_followups(now=clock[0]) == 0
        assert len(texts(bot)) == n and any(a.startswith("PROMISE") for a in bot.notifier.sent)

    run(scenario())


def test_saying_they_already_paid_is_still_a_payment_claim(bot):
    async def scenario():
        await bot.on_customer_message("p5", PRICE_Q, None, [])
        await bot.on_customer_message("p5", "إنستاباي", "PAY_1", [])
        await bot.on_customer_message("p5", "حولت الفلوس الصبح", None, [])
        assert "صورة التحويل" in texts(bot)[-1] and not bot.store.get("p5")["promise_at"]

    run(scenario())


@pytest.mark.parametrize("hour,when,expect_day,expect_hour", [
    (22, {"tomorrow", "morning"}, 1, 11),
    (9, {"morning"}, 0, 11),
    (12, {"morning"}, 1, 11),
    (15, {"evening"}, 0, 20),
    (10, {"tomorrow"}, 1, 11),
])
def test_promise_times(hour, when, expect_day, expect_hour):
    now = datetime(2026, 10, 14, hour, 0, tzinfo=CAIRO)
    at, said = intents.promise_time(when, now)
    assert (at.day - now.day, at.hour) == (expect_day, expect_hour) and said


def test_promise_time_for_a_far_day_is_left_to_a_person():
    assert intents.promise_time({"later"}, datetime(2026, 10, 14, 12, 0, tzinfo=CAIRO))[0] is None


# ---------------------------------------------------------------------- "الكتابين" (12 Oct, no amount sent)
def test_both_books_are_quoted_at_the_bundle_price(bot):
    async def scenario():
        await bot.on_customer_message("b1", PRICE_Q, None, [])
        await bot.on_customer_message("b1", "عايز الكتابين", None, [])
        assert bot.store.get("b1")["product"] == "bundle"
        await bot.on_customer_message("b1", "إنستاباي", "PAY_1", [])
        assert "600" in texts(bot)[-1] and str(TEST_PRICE) not in texts(bot)[-1]

    run(scenario())


def test_monday_is_not_both_books():
    assert not intents.wants_bundle("هحول يوم الاتنين")
    assert intents.wants_bundle("الاتنين مع بعض")


def test_printed_copy_payment_goes_to_a_person_for_the_shipping_fee(bot):
    class WantsPrint(MockProvider):
        async def complete(self, messages, temperature, max_tokens):
            return json.dumps({"reply": "تمام.", "action": "send_payment_steps", "stage": "awaiting_payment",
                               "product": "print"}, ensure_ascii=False)

    async def scenario():
        await bot.on_customer_message("b2", PRICE_Q, None, [])
        bot.brain.router.providers = [WantsPrint()]
        await bot.on_customer_message("b2", "عايز النسخة المطبوعة وهدفع", None, [])
        assert any("shipping" in a for a in bot.notifier.sent)
        assert not bot.store.get("b2")["payment_sent_at"]

    run(scenario())


# ---------------------------------------------------------------------- facts that must stay consistent
def test_the_card_and_the_facts_agree_on_the_sessions(bot):
    facts = bot.biz.facts_block()
    assert "ساعة ونص" not in bot.biz.text("first_reply")
    assert "كل سبت" in facts and "8 بحد أقصى" in facts
    assert "20 دقيقة" in facts and "30 دقيقة، بيقولك" not in facts


def test_configured_sample_pages_exist_on_disk():
    pages_dir = ROOT / "knowledge" / "Pages"
    if not pages_dir.exists():
        pytest.skip("sample-page images are git-ignored; this runs where they are")
    import yaml
    data = yaml.safe_load((ROOT / "knowledge" / "business.yaml").read_text(encoding="utf-8"))
    for product, pages in data["sample_pages"].items():
        for page in pages:
            if not str(page).startswith("http"):
                assert (ROOT / page).exists(), f"{product}: {page} not found"
