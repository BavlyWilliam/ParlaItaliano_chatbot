"""Rapport-first selling (24 Oct 2026, OPENER_STYLE=discovery, the default).

Bavly's brief: build rapport, learn the customer's Italian level and why they want it, and sell the sessions and a
teacher who walks with them step by step, not only the book. Never Split the Difference moves: an honest reason
before a question, labels, a summary they'd answer «بالظبط» to, "what" questions, no-oriented closes.
Guard rail from the 11-17 Oct chats: the price is never held back twice.
1 Nov 2026: a need question between the goal and the offer, and no price in the bot's first two messages
(see tests/test_sales_style_2026_11_01.py).
5 Nov 2026: the opener greets as Prof. Marco's personal assistant and asks the motive first; the code then asks
whatever is still missing (level, need), so the older tests that tap the level first still describe a valid order
(see tests/test_motive_first_and_demo_2026_11_05.py).
"""
import json
import time

from app.config import Settings
from app.llm import MockProvider
from tests.conftest import TEST_PRICE, make_bot, run, texts

A1_PRICE = "111"  # conftest's test price for A1
PRICES = (str(TEST_PRICE), A1_PRICE, "500", "100", "150", "250")
LEVELS = ["LEVEL_BEGINNER", "LEVEL_UNSURE", "LEVEL_DONE", "LEVEL_A2_DONE", "OFFLINE"]
REASONS = ["REASON_WORK", "REASON_CONCENTRIX", "REASON_ITALY", "REASON_TRAVEL", "REASON_STUDY", "REASON_SCHOOL",
           "REASON_OTHER"]


def _bot(settings, script=None):
    settings.opener_style = "discovery"
    bot, client = make_bot(settings)
    if script is not None:
        class Scripted(MockProvider):
            async def complete(self, messages, temperature, max_tokens):
                self.calls.append(messages)
                return json.dumps(script(messages[-1]["content"]), ensure_ascii=False)
        bot.brain.router.providers = [Scripted()]
    return bot, client


def _payloads(sent) -> list[str]:
    return [p for _, p in sent.quick_replies]


def test_discovery_is_the_default():
    assert Settings().opener_style == "discovery"


def test_price_question_gets_rapport_and_the_motive_question_not_the_price(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("d1", "ما هي تكلفة الدورة الكاملة؟", None, [])
        first = bot.messenger.sent[-1]
        assert not any(p in first.text for p in PRICES)
        assert "المساعد الشخصي لـ Prof. Marco" in first.text
        assert "أكيد هقولك التكلفة" in first.text and first.text.rstrip().endswith("إيه اللي مخليك حابب تتعلم إيطالي؟")
        assert _payloads(first) == REASONS
        assert bot.store.get("d1")["stage"] == "qualifying_reason"
        assert bot.store.events_of("opener")[-1]["asked_price"] is True
        await client.aclose()

    run(scenario())


def test_any_opener_starts_with_rapport(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("d2", "A2", None, [])
        first = bot.messenger.sent[-1]
        assert first.text.startswith("أهلاً بحضرتك، أنا المساعد الشخصي لـ Prof. Marco Ashraf")
        assert "إيه اللي مخليك حابب تتعلم إيطالي؟" in first.text and not any(p in first.text for p in PRICES)
        await client.aclose()

    run(scenario())


def test_beginner_who_wants_italian_for_work_gets_prof_marco_and_the_a1_price(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("d3", "عايز أعرف تفاصيل", None, [])
        await bot.on_customer_message("d3", "هبدأ من الصفر", "LEVEL_BEGINNER", [])
        goal_q = bot.messenger.sent[-1]
        assert "حد ماشي معاك خطوة بخطوة" in goal_q.text and "إيه الهدف من تعلم الإيطالي" in goal_q.text
        assert _payloads(goal_q)[:3] == ["REASON_WORK", "REASON_CONCENTRIX", "REASON_ITALY"]
        conv = bot.store.get("d3")
        assert conv["stage"] == "qualifying_reason" and conv["product"] == "a1" and conv["level"] == "beginner"
        assert not any(p in goal_q.text for p in PRICES)

        await bot.on_customer_message("d3", "شغل", "REASON_WORK", [])
        need_q = bot.messenger.sent[-1]  # 1 Nov: one probing question before the offer
        assert "تتكلم بثقة" in need_q.text and _payloads(need_q) == ["NEED_SPEAKING", "NEED_GRAMMAR", "NEED_BOTH"]
        assert bot.store.get("d3")["stage"] == "qualifying_need" and not any(p in need_q.text for p in PRICES)

        await bot.on_customer_message("d3", "الاتنين", "NEED_BOTH", [])
        offer = bot.messenger.sent[-1]
        lines = offer.text.split("\n")
        assert lines[0] == "يعني حضرتك هتبدأ من الصفر، وعايز الإيطالي عشان الشغل."
        assert "كتاب A1" in lines[1] and "Audio Books" in lines[1]  # 1 Nov: the Audio Books and pronunciation first
        assert "Prof. Marco" in lines[2] and "خطوة بخطوة" in lines[2]  # then the teacher and the sessions
        assert A1_PRICE in lines[3] and "مرة واحدة" in lines[3] and str(TEST_PRICE) not in offer.text
        assert lines[-1].startswith("يبقى غلط لو")
        assert _payloads(offer) == ["SAMPLES_A1", "QUESTION"]
        conv = bot.store.get("d3")
        assert conv["stage"] == "matching" and conv["qualified"] == 1 and conv["reason"] == "work"
        assert conv["need"] == "both"

        await bot.on_customer_message("d3", "ابعت صفحات A1", "SAMPLES_A1", [])
        assert _payloads(bot.messenger.sent[-1]) == ["BOOK_NOW", "QUESTION"]  # no payment question after the pages
        await bot.on_customer_message("d3", "عجبني، عايز أحجز", "BOOK_NOW", [])
        await bot.on_customer_message("d3", "إنستاباي", "PAY_1", [])
        assert A1_PRICE in bot.messenger.sent[-1].text and "حساب الاختبار 1" in bot.messenger.sent[-1].text
        await client.aclose()

    run(scenario())


def test_finished_a1_traveller_gets_the_a2_offer_with_the_travel_unit(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("d4", "بكام كتاب A2؟", None, [])
        await bot.on_customer_message("d4", "خلصت A1", "LEVEL_DONE", [])
        assert "دي أصعب خطوة" in bot.messenger.sent[-1].text
        await bot.on_customer_message("d4", "سفر", "REASON_TRAVEL", [])
        await bot.on_customer_message("d4", "القواعد والأساس", "NEED_GRAMMAR", [])
        offer = bot.messenger.sent[-1]
        assert offer.text.startswith("يعني حضرتك خلصت A1، وعايز تكمل عشان السفر.")
        assert "وحدة كاملة عن السفر" in offer.text and str(TEST_PRICE) in offer.text
        assert _payloads(offer) == ["SAMPLES_A2", "QUESTION"]
        await client.aclose()

    run(scenario())


def test_not_sure_of_the_level_gets_the_free_test_as_the_next_step(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("d5", "السلام عليكم", None, [])
        await bot.on_customer_message("d5", "درست شوية", "LEVEL_UNSURE", [])
        assert "طبيعي جداً" in bot.messenger.sent[-1].text  # a label, not the test link yet
        await bot.on_customer_message("d5", "دراسة", "REASON_STUDY", [])
        await bot.on_customer_message("d5", "الاتنين", "NEED_BOTH", [])
        offer = bot.messenger.sent[-1]
        assert offer.text.startswith("يعني حضرتك درست شوية قبل كده، وعايز ترجع للإيطالي عشان الدراسة.")
        assert "Placement Test مجاني" in offer.text and _payloads(offer) == ["SEND_TEST", "QUESTION"]
        await bot.on_customer_message("d5", "ابعت الاختبار", "SEND_TEST", [])
        assert bot.messenger.sent[-1].kind == "link"
        await client.aclose()

    run(scenario())


def test_a_second_price_question_gets_the_reason_and_a_third_gets_every_package(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("d6", "كم سعر الدورة التدريبية؟", None, [])
        bot.store.kv_set("card_at:d6", str(time.time() - 600))  # not the same burst
        await bot.on_customer_message("d6", "قولي السعر بس", None, [])
        hold = bot.messenger.sent[-1]  # the bot's second message: never the price (1 Nov 2026)
        assert not any(p in hold.text for p in PRICES) and "حاضر يا فندم" in hold.text
        assert hold.text.rstrip().endswith("إيه الهدف من تعلم الإيطالي بالنسبة لحضرتك؟")  # 5 Nov: the motive
        assert _payloads(hold)[0] == "REASON_WORK"
        await bot.on_customer_message("d6", "بكام برضه؟", None, [])
        card = bot.messenger.sent[-1]
        assert str(TEST_PRICE) in card.text and "100" in card.text and "150" in card.text and "Prof. Marco" in card.text
        assert bot.store.get("d6")["stage"] == "qualifying_reason"
        assert bot.store.events_of("price_on_request")
        await client.aclose()

    run(scenario())


def test_a_price_question_while_asking_the_goal_is_held_once_then_answered(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("d7", "مهتم", None, [])
        await bot.on_customer_message("d7", "هبدأ من الصفر", "LEVEL_BEGINNER", [])
        await bot.on_customer_message("d7", "طيب بكام؟", None, [])
        hold = bot.messenger.sent[-1]
        assert not any(p in hold.text for p in PRICES) and "إيه الهدف من تعلم الإيطالي" in hold.text
        assert _payloads(hold)[0] == "REASON_WORK"
        await bot.on_customer_message("d7", "طب بكام برضه؟", None, [])
        card = bot.messenger.sent[-1]
        assert str(TEST_PRICE) in card.text and _payloads(card)[0] == "REASON_WORK"
        sent_before = len(bot.messenger.sent)
        await bot.on_customer_message("d7", "طب بكام تاني؟", None, [])  # already answered: the AI replies
        assert len(bot.messenger.sent) == sent_before + 1
        assert "Package الكتاب" not in bot.messenger.sent[-1].text
        await client.aclose()

    run(scenario())


def test_a_goal_in_their_own_words_gets_a_summary_then_the_offer(knowledge_dir, settings):
    def model(last):
        return {"reply": "يعني عايز تقعد مع أهل خطيبتك وتفهمهم، مش بس تحفظ كلمتين.", "stage": "matching",
                "action": "send_offer", "level": "studying_a1", "reason": "other", "product": "a2"}

    bot, client = _bot(settings, model)

    async def scenario():
        await bot.on_customer_message("d8", "مرحبا", None, [])
        await bot.on_customer_message("d8", "درست شوية", "LEVEL_UNSURE", [])
        await bot.on_customer_message("d8", "خطيبتي إيطالية وعايز أتكلم مع أهلها", None, [])
        summary, need_q = bot.messenger.sent[-2], bot.messenger.sent[-1]
        assert summary.text.startswith("يعني عايز تقعد مع أهل خطيبتك")
        assert "الكلام والمحادثة" in need_q.text and _payloads(need_q)[0] == "NEED_SPEAKING"  # need first
        assert bot.store.get("d8")["stage"] == "qualifying_need"
        await bot.on_customer_message("d8", "القواعد والأساس", "NEED_GRAMMAR", [])
        offer = bot.messenger.sent[-1]
        assert offer.text.startswith("يعني حضرتك درست شوية")
        assert str(TEST_PRICE) in offer.text and _payloads(offer) == ["SEND_TEST", "QUESTION"]
        assert bot.store.get("d8")["stage"] == "matching"
        await client.aclose()

    run(scenario())


def test_something_else_asks_for_their_own_words_before_the_offer(knowledge_dir, settings):
    def model(last):
        return {"reply": "يعني عايز تفهم الأفلام الإيطالية من غير ترجمة.", "stage": "matching",
                "action": "send_offer", "level": "beginner", "reason": "other", "product": "a1"}

    bot, client = _bot(settings, model)

    async def scenario():
        await bot.on_customer_message("d17", "مهتم", None, [])
        await bot.on_customer_message("d17", "هبدأ من الصفر", "LEVEL_BEGINNER", [])
        await bot.on_customer_message("d17", "حاجة تانية", "REASON_OTHER", [])
        ask = bot.messenger.sent[-1]
        assert "الإيطالي هيفرق معاك في إيه؟" in ask.text and not any(p in ask.text for p in PRICES)
        assert bot.store.get("d17")["stage"] == "qualifying_reason"
        await bot.on_customer_message("d17", "بحب الأفلام الإيطالية", None, [])
        assert bot.messenger.sent[-2].text.startswith("يعني عايز تفهم الأفلام")
        assert _payloads(bot.messenger.sent[-1])[0] == "NEED_SPEAKING"
        await bot.on_customer_message("d17", "الاتنين", "NEED_BOTH", [])
        assert A1_PRICE in bot.messenger.sent[-1].text
        await client.aclose()

    run(scenario())


def test_a_known_goal_from_the_ai_always_leads_to_the_offer(knowledge_dir, settings):
    def model(last):
        return {"reply": "حلو جداً، الفنادق محتاجة إيطالي.", "stage": "qualifying_reason", "action": "none",
                "level": "beginner", "reason": "work", "product": "a1"}

    bot, client = _bot(settings, model)

    async def scenario():
        await bot.on_customer_message("d9", "عايز اعرف", None, [])
        await bot.on_customer_message("d9", "هبدأ من الصفر", "LEVEL_BEGINNER", [])
        await bot.on_customer_message("d9", "بشتغل في فندق في الغردقة", None, [])
        assert _payloads(bot.messenger.sent[-1])[0] == "NEED_SPEAKING"  # 1 Nov: the need question comes next
        assert bot.store.get("d9")["stage"] == "qualifying_need"
        await bot.on_customer_message("d9", "الكلام والمحادثة", "NEED_SPEAKING", [])
        assert A1_PRICE in bot.messenger.sent[-1].text and bot.store.get("d9")["stage"] == "matching"
        assert "بصراحة" in bot.messenger.sent[-1].text  # a beginner who wants to speak: the honest A1 advice
        await client.aclose()

    run(scenario())


def test_ai_question_during_discovery_keeps_the_one_tap_buttons(knowledge_dir, settings):
    def model(last):
        return {"reply": "A1 ده أول مستوى، للي بيبدأ من الصفر. هتبدأ من الصفر ولا درست قبل كده؟",
                "stage": "qualifying_level", "action": "none"}

    bot, client = _bot(settings, model)

    async def scenario():
        await bot.on_customer_message("d10", "السلام عليكم", None, [])
        await bot.on_customer_message("d10", "يعني ايه A1 اصلا", None, [])
        assert _payloads(bot.messenger.sent[-1])[0] == "LEVEL_BEGINNER"
        await client.aclose()

    run(scenario())


def test_a_second_suggested_question_about_the_books_is_answered(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("d11", "كم سعر الدورة التدريبية؟", None, [])
        calls = len(bot.brain.router.providers[0].calls)
        await bot.on_customer_message("d11", "ما هي الكتب التي ستستخدم في الدراسة؟", None, [])
        assert len(bot.brain.router.providers[0].calls) == calls + 1  # the opener didn't answer it
        await client.aclose()

    run(scenario())


def test_follow_up_asks_the_open_question_again(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("d12", "مهتم", None, [])
        await bot.on_customer_message("d13", "مهتم", None, [])
        await bot.on_customer_message("d13", "شغل", "REASON_WORK", [])
        past = time.time() - 3 * 3600
        for psid in ("d12", "d13"):
            bot.store.update(psid, last_customer_at=past - 60, last_bot_at=past)
        assert await bot.run_followups() == 2
        by_psid = {m.psid: m for m in bot.messenger.sent[-2:]}
        # 5 Nov 2026: the motive, worded unlike the opener's question; then the level
        assert "الإيطالي هيفرق معاك في إيه" in by_psid["d12"].text and _payloads(by_psid["d12"])[0] == "REASON_WORK"
        assert "هتبدأ إيطالي من الصفر" in by_psid["d13"].text and _payloads(by_psid["d13"])[0] == "LEVEL_BEGINNER"
        assert not any(p in m.text for m in by_psid.values() for p in PRICES)
        await client.aclose()

    run(scenario())


def test_checkin_yes_continues_with_the_open_question(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("d14", "مهتم", None, [])
        await bot.on_customer_message("d14", "هبدأ من الصفر", "LEVEL_BEGINNER", [])
        await bot.on_customer_message("d14", "أيوه، لسه مهتم", "CHECKIN_YES", [])
        last = bot.messenger.sent[-1]
        assert "إيه الهدف من تعلم الإيطالي" in last.text and _payloads(last)[0] == "REASON_WORK"
        await client.aclose()

    run(scenario())


def test_both_books_get_the_bundle_offer(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("d15", "عايز الكتابين", None, [])
        await bot.on_customer_message("d15", "هبدأ من الصفر", "LEVEL_BEGINNER", [])
        bot.store.update("d15", product="bundle")  # «الكتابين» typed again while answering
        await bot.on_customer_message("d15", "دراسة", "REASON_STUDY", [])
        await bot.on_customer_message("d15", "الاتنين", "NEED_BOTH", [])
        offer = bot.messenger.sent[-1]
        assert "500" in offer.text and "الكتابين" in offer.text and _payloads(offer) == ["SAMPLES_A1", "QUESTION"]
        await client.aclose()

    run(scenario())


def test_instagram_gets_the_same_rapport_opener(knowledge_dir, settings):
    settings.instagram_enabled = True
    bot, client = _bot(settings)

    async def scenario():
        await bot.handle_webhook({"object": "instagram", "entry": [{"id": "17841400000000000", "messaging": [
            {"sender": {"id": "igd1"}, "recipient": {"id": "17841400000000000"},
             "message": {"mid": "igd-m1", "text": "بكام الكورس؟"}}]}]})
        first = bot.messenger.sent[-1]
        assert first.channel == "ig" and "أكيد هقولك التكلفة" in first.text
        assert not any(p in first.text for p in PRICES) and _payloads(first)[0] == "REASON_WORK"
        await client.aclose()

    run(scenario())


def test_an_old_level_button_after_the_payment_details_does_not_restart_the_sale(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("d18", "مهتم", None, [])
        await bot.on_customer_message("d18", "هبدأ من الصفر", "LEVEL_BEGINNER", [])
        await bot.on_customer_message("d18", "شغل", "REASON_WORK", [])
        await bot.on_customer_message("d18", "الاتنين", "NEED_BOTH", [])
        await bot.on_customer_message("d18", "إنستاباي", "PAY_1", [])
        assert bot.store.get("d18")["stage"] == "awaiting_payment"
        await bot.on_customer_message("d18", "خلصت A1", "LEVEL_DONE", [])
        conv = bot.store.get("d18")
        assert conv["level"] == "beginner" and conv["payment_sent_at"]  # the AI read it; nothing was reset
        assert "دي أصعب خطوة" not in bot.messenger.sent[-1].text
        await client.aclose()

    run(scenario())


def test_price_style_still_sends_the_17_oct_card(knowledge_dir, settings):
    settings.opener_style = "price"
    bot, client = make_bot(settings)

    async def scenario():
        await bot.on_customer_message("d16", "كم سعر الدورة التدريبية؟", None, [])
        assert str(TEST_PRICE) in texts(bot)[-1]
        await client.aclose()

    run(scenario())
