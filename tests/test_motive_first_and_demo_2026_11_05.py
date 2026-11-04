"""5 Nov 2026: the inbox review of 3-4 Nov (about 30 chats) and Bavly's brief.

Brief: friendlier and more sales-like; greet as Prof. Marco's personal assistant; ask probing questions and learn why
they want Italian (their motive) and their level before anything like a price; send the demo (the sample pages and an
Audio Books track) to people who ask for one.

What the chats showed (names removed):
- Three people asked to try first («لازم يكون فى ديمو سيشن على الاقل اجرب طريقه الشرح», «ممكن تبعتلي نموذج صفحة
  من كتاب A1 ودقيقة صوت عشان أجرب قبل ما ادفع؟», «عايزاشوف المحاضر»). None got a demo from the bot.
- «What services do you offer?» as a first message went to the AI and got a bare level question, no greeting.
- «فى كام مستوى عندكم» (how many levels) was taken for a price question: the price hold and a question already
  answered.
- Seven questions in one message got only the price hold and a question he had already answered.
- The A2 sample page had been renamed on disk, so every A2 "send pages" went to a person.
"""
import json
from pathlib import Path

import httpx
import yaml

from app.llm import MockProvider
from app.messenger import Messenger, _mime
from tests.conftest import ROOT, TEST_PRICE, edit_business, make_bot, run, texts

A1_PRICE = "111"
PRICES = (str(TEST_PRICE), A1_PRICE, "500", "100", "150", "250")
REASONS = ["REASON_WORK", "REASON_CONCENTRIX", "REASON_ITALY", "REASON_TRAVEL", "REASON_STUDY", "REASON_SCHOOL",
           "REASON_OTHER"]
LEVELS = ["LEVEL_BEGINNER", "LEVEL_UNSURE", "LEVEL_DONE", "LEVEL_A2_DONE", "OFFLINE"]
ASSISTANT = "أنا المساعد الشخصي لـ Prof. Marco Ashraf"
MOTIVE_Q = "إيه اللي مخليك حابب تتعلم إيطالي؟"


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


def _no_price(bot) -> bool:
    return not any(p in t for t in texts(bot) for p in PRICES)


def _ai_calls(bot) -> int:
    return len(bot.brain.router.providers[0].calls)


# ---------------------------------------------------------------------------- the greeting and the motive first
def test_the_opener_greets_as_prof_marcos_personal_assistant_and_asks_the_motive(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("m1", "تفاصيل", None, [])
        first = bot.messenger.sent[-1]
        assert first.text.startswith(f"أهلاً بحضرتك، {ASSISTANT} في Parla Italiano")
        assert first.text.rstrip().endswith(MOTIVE_Q) and first.text.count("؟") == 1
        assert _payloads(first) == REASONS and _no_price(bot)
        assert bot.store.get("m1")["stage"] == "qualifying_reason"
        await client.aclose()

    run(scenario())


def test_what_services_do_you_offer_gets_what_we_do_then_the_motive_not_the_ai(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        for psid, text in (("m2", "What services do you offer?"), ("m3", "Can I book an appointment?")):
            calls = _ai_calls(bot)
            await bot.on_customer_message(psid, text, None, [])
            first = bot.messenger.sent[-1]
            assert _ai_calls(bot) == calls  # the code answers Meta's ice-breaker at once
            assert ASSISTANT in first.text and "Conversation Sessions" in first.text and "Audio Books" in first.text
            assert first.text.rstrip().endswith(MOTIVE_Q) and _payloads(first) == REASONS
        assert _no_price(bot)
        await client.aclose()

    run(scenario())


def test_how_much_do_your_services_cost_promises_the_price_and_asks_the_motive(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("m4", "How much do your services cost?", None, [])
        first = bot.messenger.sent[-1]
        assert "أكيد هقولك التكلفة" in first.text and first.text.rstrip().endswith(MOTIVE_Q)
        assert _no_price(bot) and bot.store.events_of("opener")[-1]["asked_price"] is True
        await client.aclose()

    run(scenario())


def test_motive_then_level_then_need_then_the_offer(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("m5", "عايز أعرف تفاصيل", None, [])
        await bot.on_customer_message("m5", "شغل", "REASON_WORK", [])
        level_q = bot.messenger.sent[-1]
        assert level_q.text.startswith("حلو جداً، الشغل بيفرق فيه إنك تتكلم بثقة")  # a true line about the motive
        assert level_q.text.rstrip().endswith("هتبدأ من الصفر، ولا درست قبل كده؟") and _payloads(level_q) == LEVELS
        conv = bot.store.get("m5")
        assert conv["stage"] == "qualifying_level" and conv["reason"] == "work" and conv["qualified"] == 1

        await bot.on_customer_message("m5", "هبدأ من الصفر", "LEVEL_BEGINNER", [])
        need_q = bot.messenger.sent[-1]
        assert "مفيش أي مشكلة خالص" in need_q.text and "خطوة بخطوة" in need_q.text  # the team's reassurance
        assert _payloads(need_q) == ["NEED_SPEAKING", "NEED_GRAMMAR", "NEED_BOTH"]
        assert bot.store.get("m5")["stage"] == "qualifying_need" and _no_price(bot)

        await bot.on_customer_message("m5", "الاتنين", "NEED_BOTH", [])
        offer = bot.messenger.sent[-1]
        assert offer.text.startswith("يعني حضرتك هتبدأ من الصفر، وعايز الإيطالي عشان الشغل.")
        assert A1_PRICE in offer.text and "تسجيل بصوت Prof. Marco" in offer.text  # the demo is the next step
        assert _payloads(offer) == ["SAMPLES_A1", "QUESTION"]
        assert offer.quick_replies[0][0] == "ابعت الـ Demo"

        await bot.on_customer_message("m5", "ابعت الـ Demo", "SAMPLES_A1", [])
        kinds = [m.kind for m in bot.messenger.sent[-4:]]
        assert kinds == ["text", "image", "audio", "text"]
        assert bot.messenger.sent[-2].text == "https://example.test/a1.mp3"
        assert _payloads(bot.messenger.sent[-1]) == ["BOOK_NOW", "QUESTION"]
        assert "تدفع" not in bot.messenger.sent[-1].text
        await client.aclose()

    run(scenario())


def test_a_concentrix_motive_asks_the_level_then_the_interview_date(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("m6", "مهتم", None, [])
        await bot.on_customer_message("m6", "إنترفيو Concentrix", "REASON_CONCENTRIX", [])
        assert "ربنا يوفقك" in bot.messenger.sent[-1].text and _payloads(bot.messenger.sent[-1]) == LEVELS
        await bot.on_customer_message("m6", "خلصت A1", "LEVEL_DONE", [])
        date_q = bot.messenger.sent[-1]
        assert "دي أصعب خطوة" in date_q.text and _payloads(date_q) == ["NEED_SOON", "NEED_OPEN"]
        await bot.on_customer_message("m6", "لسه مش محدد", "NEED_OPEN", [])
        assert "250" not in bot.messenger.sent[-1].text or bot.store.get("m6")["product"] == "concentrix"
        assert bot.store.get("m6")["stage"] == "scheduling"
        await client.aclose()

    run(scenario())


def test_the_motive_in_their_own_words_gets_the_level_question_with_buttons(knowledge_dir, settings):
    def model(last):
        return {"reply": "حلو جداً، في شرم أهم حاجة إنك تتكلم مع السياح بثقة، مش بس تفهم.",
                "stage": "qualifying_reason", "action": "none", "reason": "work"}

    bot, client = _bot(settings, model)

    async def scenario():
        await bot.on_customer_message("m7", "تفاصيل", None, [])
        await bot.on_customer_message("m7", "عايز اشتغل في شرم والشغل هناك محتاج إيطالي", None, [])
        label, level_q = bot.messenger.sent[-2], bot.messenger.sent[-1]
        assert label.text.startswith("حلو جداً، في شرم")
        assert level_q.text == "وبالنسبة للإيطالي نفسه: هتبدأ من الصفر، ولا درست قبل كده؟"
        assert _payloads(level_q) == LEVELS and bot.store.get("m7")["stage"] == "qualifying_level"
        await client.aclose()

    run(scenario())


def test_an_early_offer_from_the_ai_waits_for_the_level(knowledge_dir, settings):
    def model(last):
        return {"reply": "يعني محتاج الإيطالي للشغل.", "stage": "matching", "action": "send_offer",
                "reason": "work", "product": "a1"}

    bot, client = _bot(settings, model)

    async def scenario():
        await bot.on_customer_message("m8", "تفاصيل", None, [])
        await bot.on_customer_message("m8", "للشغل", None, [])
        assert _payloads(bot.messenger.sent[-1]) == LEVELS and _no_price(bot)
        assert bot.store.get("m8")["stage"] == "qualifying_level"
        await client.aclose()

    run(scenario())


# ---------------------------------------------------------------------------- the demo
def test_a_trial_session_request_gets_the_demo_before_the_offer(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("h1", "تفاصيل", None, [])
        calls = _ai_calls(bot)
        await bot.on_customer_message("h1", "مفيش سيشن تجريبيه اشوف فيها النظام", None, [])
        out = bot.messenger.sent[-4:]
        assert [m.kind for m in out] == ["text", "image", "audio", "text"]
        assert out[0].text.startswith("وحقك طبعاً تشوف Demo قبل ما تقرر.") and "كتاب A1" in out[0].text
        assert out[-1].text.endswith("إيه رأيك في الشرح والنطق؟") and not out[-1].quick_replies
        assert _ai_calls(bot) == calls  # the code sends it, at once
        conv = bot.store.get("h1")
        assert conv["stage"] == "qualifying_reason" and conv["samples_sent"] == 1  # the discovery goes on
        assert bot.store.events_of("demo_sent")[-1]["book"] == "a1" and _no_price(bot)
        await client.aclose()

    run(scenario())


def test_a_demo_request_as_the_first_message_gets_the_greeting_and_the_demo(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("h2", "ممكن اشوف عينة من الكتاب؟", None, [])
        first = bot.messenger.sent[-4]
        assert first.text.startswith(f"أهلاً بحضرتك، {ASSISTANT}") and "Demo" in first.text
        assert [m.kind for m in bot.messenger.sent[-3:]] == ["image", "audio", "text"]
        assert bot.store.get("h2")["stage"] == "qualifying_reason"
        await client.aclose()

    run(scenario())


def test_someone_who_finished_a1_gets_the_a2_demo_and_a_named_book_wins(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("h3", "تفاصيل", None, [])
        await bot.on_customer_message("h3", "شغل", "REASON_WORK", [])
        await bot.on_customer_message("h3", "خلصت A1", "LEVEL_DONE", [])
        await bot.on_customer_message("h3", "عايز اجرب الاول", None, [])
        media = [m.text for m in bot.messenger.sent if m.kind in ("image", "audio")]
        assert media == ["https://example.test/a2-1.png", "https://example.test/a2-2.png",
                         "https://example.test/a2.mp3"]
        await bot.on_customer_message("h4", "تفاصيل", None, [])
        await bot.on_customer_message("h4", "خلصت A1", "LEVEL_DONE", [])
        await bot.on_customer_message("h4", "ممكن نموذج صفحة من كتاب A1؟", None, [])
        assert [m.text for m in bot.messenger.sent if m.kind == "audio"][-1] == "https://example.test/a1.mp3"
        await client.aclose()

    run(scenario())


def test_seven_questions_with_a_demo_request_get_the_demo_and_an_ai_answer(knowledge_dir, settings):
    bot, client = _bot(settings)
    long_message = ("أهلا بحضرتك Prof. Marco، أنا مهتم بالباكدج بتاع A1 و A2 بـ 250 جنيه.\nكنت عايز أسأل قبل ما اشترك:\n"
                    "الكتاب كام صفحة، وهل فيه محادثات عملية للشغل والمحلات ولا جرامر بس؟\n"
                    "الـ 4 حصص أونلاين مدتهم قد ايه، جماعي ولا فردي، ومواعيدهم ثابتة ولا بتتحدد؟\n"
                    "الدفع ازاي، وهستلم الكتب بعد قد ايه؟\n"
                    "ممكن تبعتلي نموذج صفحة من كتاب A1 ودقيقة صوت عشان أجرب قبل ما ادفع؟\nشكرا")

    async def scenario():
        await bot.on_customer_message("i1", "How much do your services cost?", None, [])
        await bot.on_customer_message("i1", "إنترفيو Concentrix", "REASON_CONCENTRIX", [])
        calls = _ai_calls(bot)
        await bot.on_customer_message("i1", long_message, None, [])
        assert _ai_calls(bot) == calls + 1  # the AI answers his questions
        assert not any("هقولك السعر بالظبط" in t for t in texts(bot)[-3:])  # not the price hold
        assert any(m.kind == "audio" and m.text.endswith("a1.mp3") for m in bot.messenger.sent)
        assert bot.store.events_of("demo_sent")
        await client.aclose()

    run(scenario())


def test_the_ai_can_send_the_demo_and_its_question_is_not_doubled(knowledge_dir, settings):
    def model(last):
        return {"reply": "الـ Sessions لايف مع Prof. Marco، مش فيديو متسجل. تحب أبعتلك Demo؟",
                "stage": "qualifying_reason", "action": "send_demo"}

    bot, client = _bot(settings, model)

    async def scenario():
        await bot.on_customer_message("h5", "تفاصيل", None, [])
        await bot.on_customer_message("h5", "هو الشرح بيبقى ازاي؟", None, [])
        out = [m for m in bot.messenger.sent if m.psid == "h5"][1:]
        assert out[0].text == "الـ Sessions لايف مع Prof. Marco، مش فيديو متسجل."
        assert [m.kind for m in out[1:]] == ["text", "image", "audio", "text"]
        assert sum(m.text.count("؟") for m in out) == 1
        await client.aclose()

    run(scenario())


def test_the_demo_without_audio_does_not_promise_a_recording(knowledge_dir, settings):
    edit_business(knowledge_dir, lambda d: d.update(sample_audio={"a1": [], "a2": []}))
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("h6", "تفاصيل", None, [])
        await bot.on_customer_message("h6", "عايز اشوف ديمو", None, [])
        caption = bot.messenger.sent[-3]
        assert "وتحتهم تسجيل" not in caption.text and "صفحتين من كتاب A1" in caption.text
        assert [m.kind for m in bot.messenger.sent[-2:]] == ["image", "text"]
        await client.aclose()

    run(scenario())


def test_a_second_demo_request_goes_to_the_ai(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("h7", "تفاصيل", None, [])
        await bot.on_customer_message("h7", "عايز ديمو", None, [])
        calls = _ai_calls(bot)
        await bot.on_customer_message("h7", "ممكن ديمو تاني؟", None, [])
        assert _ai_calls(bot) == calls + 1
        assert sum(1 for m in bot.messenger.sent if m.kind == "audio") == 1
        await client.aclose()

    run(scenario())


# ---------------------------------------------------------------------------- what was misread on 3-4 Nov
def test_how_many_levels_is_not_a_price_question(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("o1", "How much do your services cost?", None, [])
        calls = _ai_calls(bot)
        await bot.on_customer_message("o1", "فى كام مستوى عندكم", None, [])
        assert _ai_calls(bot) == calls + 1
        assert not any("هقولك السعر بالظبط" in t for t in texts(bot))
        await client.aclose()

    run(scenario())


def test_a_price_the_customer_wrote_is_no_secret(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("o2", "تفاصيل", None, [])
        assert bot._too_early_for_price("o2")
        await bot.on_customer_message("o2", f"شفت الإعلان، الباكدج بـ {A1_PRICE} جنيه صح؟", None, [])
        assert not bot._too_early_for_price("o2")
        await client.aclose()

    run(scenario())


def test_intents_from_the_real_chats():
    from app import intents
    for text in ("اوكى فاهمه حضرتك بس لازم يكون فى ديمو سيشن على الاقل اجرب طريقه الشرح",
                 "ممكن تبعتلي نموذج صفحة من كتاب A1 ودقيقة صوت عشان أجرب قبل ما ادفع؟",
                 "عايزاشوف المحاضر", "ممكن اشوف الصفحتين", "مفيش سيشن تجريبيه اشوف فيها النظام", "ابعت الصفحات"):
        assert intents.wants_demo(text), text
    for text in ("مش محتاج ديمو", "جربت قبل كده تطبيقات", "هبدأ من الصفر", "تمام", "الاتنين"):
        assert not intents.wants_demo(text), text
    assert "price" not in intents.opener_topics("فى كام مستوى عندكم")
    assert "price" not in intents.opener_topics("الكورس كام حصة؟")
    assert "price" in intents.opener_topics("الكورس بكام؟") and "price" in intents.opener_topics("كام؟")
    assert "services" in intents.opener_topics("What services do you offer?")


# ---------------------------------------------------------------------------- files and the Messenger client
def test_configured_demo_audio_exists_on_disk():
    data = yaml.safe_load((ROOT / "knowledge" / "business.yaml").read_text(encoding="utf-8"))
    tracks = [t for book in ("a1", "a2") for t in (data.get("sample_audio") or {}).get(book, [])]
    assert tracks
    for track in tracks:
        if not str(track).startswith("http"):
            assert (ROOT / track).exists(), f"{track} not found"


def test_audio_is_uploaded_once_as_audio_and_sent_as_an_audio_attachment(tmp_path):
    track = tmp_path / "demo.mp3"
    track.write_bytes(b"ID3fake")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/message_attachments"):
            return httpx.Response(200, json={"attachment_id": "att-1"})
        return httpx.Response(200, json={"message_id": "mid-1"})

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            m = Messenger("123", "token", "v26.0", client)
            await m.send_audio("psid-1", str(track))
            await m.send_audio("psid-2", str(track))  # the upload is reused
        uploads = [r for r in seen if r.url.path.endswith("/message_attachments")]
        assert len(uploads) == 1
        body = uploads[0].content.decode("latin-1")
        assert '"type":"audio"' in body and "audio/mpeg" in body
        sends = [json.loads(r.content) for r in seen if r.url.path.endswith("/messages")]
        assert sends[0]["message"]["attachment"] == {"type": "audio", "payload": {"attachment_id": "att-1"}}

    run(scenario())
    assert _mime("x.MP3") == "audio/mpeg" and _mime("p.png") == "image/png"
    assert Path(ROOT / "knowledge" / "business.yaml").exists()


def test_the_offer_after_a_demo_does_not_offer_the_demo_again(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("h8", "تفاصيل", None, [])
        await bot.on_customer_message("h8", "عايز ديمو الأول", None, [])
        await bot.on_customer_message("h8", "شغل", "REASON_WORK", [])
        await bot.on_customer_message("h8", "هبدأ من الصفر", "LEVEL_BEGINNER", [])
        await bot.on_customer_message("h8", "الاتنين", "NEED_BOTH", [])
        offer = bot.messenger.sent[-1]
        assert A1_PRICE in offer.text and "شوفت الـ Demo" in offer.text and "يبقى غلط لو بعتلك" not in offer.text
        assert _payloads(offer) == ["BOOK_NOW", "QUESTION"]
        await client.aclose()

    run(scenario())


def test_the_follow_up_after_an_early_demo_asks_the_open_question_not_to_book(knowledge_dir, settings):
    import time
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("h9", "تفاصيل", None, [])
        await bot.on_customer_message("h9", "عايز ديمو", None, [])
        past = time.time() - 3 * 3600
        bot.store.update("h9", last_customer_at=past - 60, last_bot_at=past)
        assert await bot.run_followups() == 1
        nudge = bot.messenger.sent[-1]
        assert "الإيطالي هيفرق معاك في إيه" in nudge.text and _payloads(nudge)[0] == "REASON_WORK"
        await client.aclose()

    run(scenario())


# ---------------------------------------------------------------------------- flexible Session times (5 Nov 2026)
def test_the_offer_says_the_sessions_are_morning_or_evening_set_by_prof_marco(knowledge_dir, settings):
    bot, client = _bot(settings)

    async def scenario():
        await bot.on_customer_message("t1", "تفاصيل", None, [])
        await bot.on_customer_message("t1", "شغل", "REASON_WORK", [])
        await bot.on_customer_message("t1", "هبدأ من الصفر", "LEVEL_BEGINNER", [])
        await bot.on_customer_message("t1", "الاتنين", "NEED_BOTH", [])
        offer = bot.messenger.sent[-1].text
        assert "الصبح أو بالليل" in offer and "Prof. Marco بيحدد الميعاد معاك حسب جدولك وجدوله" in offer
        assert "سبت" not in offer and "12 الضهر" not in offer
        await client.aclose()

    run(scenario())


def test_no_fixed_saturday_slot_is_left_in_what_the_bot_can_say(bot):
    facts = bot.biz.facts_block()
    assert "كل سبت" not in facts and "12 الضهر" not in facts
    templates = yaml.safe_dump(bot.biz.raw["templates"], allow_unicode=True)
    assert "سبت" not in templates and "12 الضهر" not in templates
    for ex in bot.biz.examples:
        for turn in ex.turns:
            assert "كل سبت" not in str(turn.get("assistant", "")), ex.id
    assert "الصبح ولا بالليل" in bot.biz.text("screenshot_received_need_contact")
    assert "حسب جدولك وجدوله" in bot.biz.text("screenshot_received")
    assert "Prof. Marco" in bot.biz.text("slot_ack", slot="بالليل")


def test_payment_details_say_prof_marco_sets_the_session_time(bot):
    async def scenario():
        await bot.on_customer_message("t2", "بكام", None, [])
        await bot.on_customer_message("t2", "هبدأ من الصفر", "LEVEL_BEGINNER", [])
        await bot.on_customer_message("t2", "ابعت الـ Demo", "SAMPLES_A1", [])
        await bot.on_customer_message("t2", "عجبني، عايز أحجز", "BOOK_NOW", [])
        await bot.on_customer_message("t2", "إنستاباي", "PAY_1", [])
        assert "Prof. Marco بيحدد معاك ميعاد الـ Sessions" in bot.messenger.sent[-1].text

    run(scenario())
