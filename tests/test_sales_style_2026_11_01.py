"""Inbox review: several conversations, with sales closed by team members.

- No price in the bot's first two messages. Customers sometimes got the full price card as the bot's second
  message, and the price breakdown was unclear.
- One more probing question before the offer: what they need most (speaking, grammar, both), or when the
  Concentrix interview is. The answer picks the offer: the book package or sessions sold one at a time.
- No payment question after the sample pages. A customer declined them but was repeatedly asked about payment.
  The payment question waits for a yes («عايز أحجز», «معاكم», a method they name).
- New price list: book package 250 (A1 or A2, PDF + Audio Books + 4 sessions), conversation A1/A2 100 a session,
  B1 150 a session, Concentrix 250 a session, living in Italy (price not set: a person quotes it), offline 120.
- The catch-up sent an opener after a team member had completed a sale. A person's reply before the missed messages
  now keeps the bot out.
"""
import json
import time

from app.llm import MockProvider
from app.messenger import Thread, ThreadMessage
from tests.conftest import TEST_PRICE, make_bot, run, texts

PRICES = (str(TEST_PRICE), "111", "500", "100", "150", "250", "120", "350", "600")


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


def _no_price(text: str) -> bool:
    return not any(p in text for p in PRICES)


# ---------------------------------------------------------------------- no price in the first two messages
def test_two_price_questions_in_a_row_get_one_answer_and_no_price(knowledge_dir, settings):
    """Two price questions in quick succession should trigger one reply."""
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("s1", "ما تكلفة الخدمات التي تقدمها؟", None, [])
        await bot.on_customer_message("s1", "بكام لو سمحت", None, [])
        sent = texts(bot)
        assert len(sent) == 1 and _no_price(sent[0]) and "أكيد هقولك التكلفة" in sent[0]
        assert bot.store.events_of("price_ask_in_burst")
        await client.aclose()

    run(scenario())


def test_the_bots_second_message_never_has_a_price_even_from_the_ai(knowledge_dir, settings):
    def model(last):  # a model that blurts the price in its first reply
        return {"reply": "الكورس بـ999 جنيه وفيه 4 حصص. هتبدأ من الصفر؟", "stage": "qualifying_level",
                "action": "none"}

    bot, client = _bot(settings, model)

    async def scenario():
        await bot.on_customer_message("s2", "السلام عليكم", None, [])
        await bot.on_customer_message("s2", "يعني ايه الكورس ده بالظبط وفيه ايه", None, [])
        second = bot.messenger.sent[-1]
        assert len(texts(bot)) == 2 and _no_price(second.text)
        assert "حاضر يا فندم" in second.text and _payloads(second)[0] == "LEVEL_BEGINNER"
        assert bot.store.events_of("early_price_removed")
        await client.aclose()

    run(scenario())


def test_level_goal_and_need_in_one_message_put_the_price_in_the_third_message(knowledge_dir, settings):
    def model(last):
        return {"reply": "يعني هتبدأ من الصفر، ومحتاج تتكلم في الشغل.", "stage": "matching", "action": "send_offer",
                "level": "beginner", "reason": "work", "need": "speaking", "product": "a1"}

    bot, client = _bot(settings, model)

    async def scenario():
        await bot.on_customer_message("s3", "مرحبا", None, [])
        await bot.on_customer_message("s3", "من الصفر وعايزه للشغل ومحتاج اتكلم", None, [])
        sent = texts(bot)
        assert len(sent) == 3 and _no_price(sent[0]) and _no_price(sent[1])
        assert "111" in sent[2] and "بصراحة" in sent[2]  # the offer, third: a beginner who wants to speak gets A1
        await client.aclose()

    run(scenario())


def test_packages_question_counts_as_a_price_question(knowledge_dir, settings):
    """A package-overview question is treated as a price question."""
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("s4", "مهتم", None, [])
        await bot.on_customer_message("s4", "درست شوية", "LEVEL_UNSURE", [])
        await bot.on_customer_message("s4", "طب ممكن اعرف الباكدجات كلها", None, [])
        assert _no_price(texts(bot)[-1])  # held once, with the reason
        await bot.on_customer_message("s4", "ممكن الباكدجات بقى", None, [])
        overview = texts(bot)[-1]
        assert str(TEST_PRICE) in overview and "100" in overview and "150" in overview and "Concentrix" in overview
        assert "350" not in overview and "600" not in overview
        await client.aclose()

    run(scenario())


# ---------------------------------------------------------------------- the probing question picks the offer
def _to_need(bot, psid, level_payload, reason_payload):
    async def go():
        await bot.on_customer_message(psid, "مهتم", None, [])
        await bot.on_customer_message(psid, "x", level_payload, [])
        await bot.on_customer_message(psid, "x", reason_payload, [])
    return go()


def test_finished_a1_who_wants_to_speak_gets_conversation_sessions_and_a_person_sets_the_time(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await _to_need(bot, "s5", "LEVEL_DONE", "REASON_WORK")
        await bot.on_customer_message("s5", "الكلام والمحادثة", "NEED_SPEAKING", [])
        offer = bot.messenger.sent[-1]
        assert "Conversation" in offer.text and "100" in offer.text and "Google Classroom" in offer.text
        assert str(TEST_PRICE) not in offer.text
        assert _payloads(offer) == ["SLOT_MORNING", "SLOT_EVENING", "SLOT_ANY"]
        conv = bot.store.get("s5")
        assert conv["product"] == "conv" and conv["stage"] == "scheduling"
        await bot.on_customer_message("s5", "بالليل", "SLOT_EVENING", [])
        assert "بالليل" in texts(bot)[-1] and "حد من الفريق" in texts(bot)[-1]
        assert bot.store.get("s5")["person_owns"] == 1
        assert any("SESSIONS: wants conv (100 EGP/session)" in a for a in bot.notifier.sent)
        await client.aclose()

    run(scenario())


def test_a_typed_time_in_the_scheduling_step_goes_to_a_person(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await _to_need(bot, "s6", "LEVEL_DONE", "REASON_TRAVEL")
        await bot.on_customer_message("s6", "الكلام", "NEED_SPEAKING", [])
        await bot.on_customer_message("s6", "السبت الساعة 8", None, [])
        assert "حد من الفريق" in texts(bot)[-1] and bot.store.get("s6")["person_owns"] == 1
        await client.aclose()

    run(scenario())


def test_finished_a2_gets_b1_conversation(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await _to_need(bot, "s7", "LEVEL_A2_DONE", "REASON_WORK")
        assert "خلصت A2" in texts(bot)[-2]  # «ممتاز، خلصت A2...»
        await bot.on_customer_message("s7", "الاتنين", "NEED_BOTH", [])
        offer = texts(bot)[-1]
        assert "B1" in offer and "150" in offer and bot.store.get("s7")["product"] == "conv_b1"
        await client.aclose()

    run(scenario())


def test_concentrix_asks_when_the_interview_is_then_offers_the_interview_sessions(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await _to_need(bot, "s8", "LEVEL_DONE", "REASON_CONCENTRIX")
        ask = bot.messenger.sent[-1]
        assert "الإنترفيو اتحدد" in ask.text and _payloads(ask) == ["NEED_SOON", "NEED_OPEN"]
        await bot.on_customer_message("s8", "خلال أيام", "NEED_SOON", [])
        offer = texts(bot)[-1]
        assert "Concentrix" in offer and "250" in offer
        conv = bot.store.get("s8")
        assert conv["product"] == "concentrix" and "within days" in conv["note"]
        await client.aclose()

    run(scenario())


def test_a_beginner_with_a_concentrix_interview_gets_the_honest_path(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await _to_need(bot, "s9", "LEVEL_BEGINNER", "REASON_CONCENTRIX")
        await bot.on_customer_message("s9", "لسه مش محدد", "NEED_OPEN", [])
        offer = texts(bot)[-1]
        assert "بصراحة" in offer and "111" in offer and bot.store.get("s9")["product"] == "a1"
        await client.aclose()

    run(scenario())


def test_living_in_italy_without_basics_gets_the_italy_package_at_100(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await _to_need(bot, "s10", "LEVEL_BEGINNER", "REASON_ITALY")
        await bot.on_customer_message("s10", "الكلام", "NEED_SPEAKING", [])
        offer = bot.messenger.sent[-1]
        assert "إيطاليا" in offer.text and "100" in offer.text and "Google Classroom" in offer.text
        assert bot.store.get("s10")["product"] == "italy" and _payloads(offer)[0] == "SLOT_MORNING"
        await bot.on_customer_message("s10", "أي وقت", "SLOT_ANY", [])
        assert any("wants italy (100 EGP/session)" in a for a in bot.notifier.sent)
        await client.aclose()

    run(scenario())


def test_without_a_price_in_business_yaml_a_package_is_never_quoted(knowledge_dir, settings):
    from tests.conftest import edit_business
    edit_business(knowledge_dir, lambda d: d["packages"]["italy"].update(price=None))
    bot, client = _bot(settings)

    async def scenario():
        await _to_need(bot, "s10b", "LEVEL_BEGINNER", "REASON_ITALY")
        await bot.on_customer_message("s10b", "الكلام", "NEED_SPEAKING", [])
        offer = bot.messenger.sent[-1]
        assert "حد من الفريق" in offer.text and _no_price(offer.text)
        await bot.on_customer_message("s10b", "أي وقت", "SLOT_ANY", [])
        assert any("price not set" in a for a in bot.notifier.sent)
        await client.aclose()

    run(scenario())


# ---------------------------------------------------------------------- the payment question waits for a yes
def _after_pages(bot, psid):
    async def go():
        await _to_need(bot, psid, "LEVEL_DONE", "REASON_STUDY")
        await bot.on_customer_message(psid, "القواعد", "NEED_GRAMMAR", [])
        await bot.on_customer_message(psid, "ابعت الصفحات", "SAMPLES_A2", [])
    return go()


def test_after_the_pages_the_bot_asks_their_opinion_not_how_they_pay(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await _after_pages(bot, "s11")
        last = bot.messenger.sent[-1]
        assert "طريقة الشرح" in last.text and "تدفع" not in last.text
        assert _payloads(last) == ["BOOK_NOW", "QUESTION"]
        await client.aclose()

    run(scenario())


def test_no_after_the_pages_never_gets_the_payment_question(knowledge_dir, settings):
    """Declining the sample pages must not trigger payment details."""
    def model(last):
        return {"reply": "تمام.", "stage": "closing", "action": "send_payment_steps"}

    bot, client = _bot(settings, model)

    async def scenario():
        await _after_pages(bot, "s12")
        await bot.on_customer_message("s12", "لا", None, [])
        last = texts(bot)[-1]
        assert "تدفع" not in last and "حساب الاختبار" not in last
        assert bot.store.events_of("payment_question_held")
        assert not bot.store.get("s12")["payment_sent_at"]
        await client.aclose()

    run(scenario())


def test_an_ai_reply_ending_on_the_payment_question_loses_it_without_a_yes(knowledge_dir, settings):
    def model(last):
        return {"reply": "الكتاب فيه 12 وحدة وبعد كل وحدة امتحان. تحب تدفع بإنستاباي ولا محفظة؟",
                "stage": "closing", "action": "none"}

    bot, client = _bot(settings, model)

    async def scenario():
        await _after_pages(bot, "s13")
        await bot.on_customer_message("s13", "فيه امتحانات؟", None, [])
        last = bot.messenger.sent[-1]
        assert last.text.startswith("الكتاب فيه 12 وحدة") and "تدفع" not in last.text
        # «إيه رأيك في طريقة الشرح؟» was asked with the pages: a different open question, never twice
        assert last.text.rstrip().endswith("حابب تتأكد منها قبل ما تقرر؟") and _payloads(last)[0] == "BOOK_NOW"
        await client.aclose()

    run(scenario())


def test_a_yes_gets_the_payment_question_the_way_bavly_asked_amy(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await _after_pages(bot, "s14")
        await bot.on_customer_message("s14", "تمام معاكم", None, [])
        last = bot.messenger.sent[-1]
        assert last.text.startswith("جميل جداً") and "تحب تدفع" in last.text
        assert _payloads(last)[:2] == ["PAY_1", "PAY_2"]
        await bot.on_customer_message("s14", "محفظة", "PAY_2", [])
        assert "حساب الاختبار 2" in texts(bot)[-1] and str(TEST_PRICE) in texts(bot)[-1]
        await client.aclose()

    run(scenario())


def test_typing_a_method_after_the_pages_is_a_yes(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await _after_pages(bot, "s15")
        await bot.on_customer_message("s15", "فودافون كاش", None, [])
        assert "حساب الاختبار 2" in texts(bot)[-1]
        await client.aclose()

    run(scenario())


def test_the_follow_up_after_the_pages_asks_their_opinion(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await _after_pages(bot, "s16")
        past = time.time() - 3 * 3600
        bot.store.update("s16", last_customer_at=past - 60, last_bot_at=past)
        assert await bot.run_followups() == 1
        last = bot.messenger.sent[-1]
        assert "طريقة الشرح" in last.text and "تدفع" not in last.text and _payloads(last)[0] == "BOOK_NOW"
        await client.aclose()

    run(scenario())


# ---------------------------------------------------------------------- the catch-up stays out of a person's chat
def test_catch_up_does_not_greet_a_customer_a_person_just_sold_to(knowledge_dir, settings):
    """27 Oct: Marco sold the package and took the WhatsApp number; «اوك» came in while the bot was offline, and
    the catch-up answered 5 hours later with «آسفين جداً على التأخير... هتبدأ إيطالي من الصفر؟»."""
    bot, client = _bot(settings)
    now = time.time()
    thread = Thread(psid="s17", channel="fb", messages=[
        ThreadMessage("c1", now - 6 * 3600, False, "بكام الكورس؟"),
        ThreadMessage("p1", now - 5.9 * 3600, True, "العرض كله ب ٢٥٠ فقط"),
        ThreadMessage("c2", now - 5.8 * 3600, False, "تمام ماشى"),
        ThreadMessage("p2", now - 5.5 * 3600, True, "هكلمك من عليه"),
        ThreadMessage("c3", now - 5.4 * 3600, False, "اوك"),
    ])

    async def scenario():
        answered = await bot._catch_up_thread(thread, now)
        assert answered is False and texts(bot) == []
        conv = bot.store.get("s17")
        assert conv["person_owns"] == 1 and bot.store.events_of("catch_up_left_to_person")
        assert not any("wrote after a person's reply" in a for a in bot.notifier.sent)  # «اوك» needs nobody
        await client.aclose()

    run(scenario())


def test_catch_up_alerts_a_person_when_a_real_question_came_after_their_reply(knowledge_dir, settings):
    bot, client = _bot(settings)
    now = time.time()
    thread = Thread(psid="s18", channel="fb", messages=[
        ThreadMessage("c1", now - 3 * 3600, False, "بكام الكورس؟"),
        ThreadMessage("p1", now - 2.9 * 3600, True, "العرض كله ب ٢٥٠ فقط"),
        ThreadMessage("c2", now - 2 * 3600, False, "هو الكتاب فيه صوتيات؟"),
    ])

    async def scenario():
        assert await bot._catch_up_thread(thread, now) is False and texts(bot) == []
        assert any("wrote after a person's reply" in a for a in bot.notifier.sent)
        await client.aclose()

    run(scenario())


# ---------------------------------------------------------------------- updated offer messaging
def test_every_book_offer_leads_with_the_audio_books_and_pronunciation(knowledge_dir, settings):
    """«We are not just selling a PDF book»: the Audio Books in Prof. Marco's voice and the pronunciation come first."""
    bot, client = _bot(settings)

    async def scenario():
        await _to_need(bot, "s19", "LEVEL_BEGINNER", "REASON_WORK")
        await bot.on_customer_message("s19", "الاتنين", "NEED_BOTH", [])
        offer = texts(bot)[-1]
        lines = offer.split("\n")
        assert "مش PDF وبس" in lines[1] and "Audio Books بصوت Prof. Marco" in lines[1] and "النطق الصح" in lines[1]
        assert "Online Sessions" in lines[2]  # the audio first, then the sessions
        for key in ("price_overview", "price_card", "samples_caption"):
            assert "Prof. Marco" in bot.biz.text(key)
        assert "نطق" in bot.biz.text("price_overview") and "مش PDF وبس" in bot.biz.facts_block()
        await client.aclose()

    run(scenario())


def test_a_chat_a_person_wrote_in_never_gets_the_bots_follow_ups_or_reminders(knowledge_dir, settings):
    """«If a person handles the chat, the bot should never touch that chat again.»"""
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("s20", "بكام الكورس؟", None, [])
        bot.store.update("s20", last_customer_at=time.time() - 600)
        await bot.handle_messaging({"sender": {"id": "999000"}, "recipient": {"id": "s20"},
                                    "message": {"is_echo": True, "app_id": "263", "mid": "e-s20",
                                                "text": "العرض كله ب ٢٥٠ فقط"}})
        n = len(bot.messenger.sent)
        bot.store.update("s20", paused_until=0, remind_at=time.time() - 1)  # past the pause, a reminder due
        await bot.on_customer_message("s20", "طب ابعتلي طريقة الحجز", None, [])
        assert await bot.run_followups(now=time.time() + 3 * 3600) == 0
        assert len(bot.messenger.sent) == n  # nothing from the bot, ever
        assert any("REMIND" in a for a in bot.notifier.sent)  # the reminder goes to the team instead
        await client.aclose()

    run(scenario())
