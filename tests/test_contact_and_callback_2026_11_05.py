"""5 Nov 2026 (Bavly): the name and WhatsApp number before the transfer, and a call from Prof. Marco on request.

- «The bot should ask for their name and WhatsApp number before the transfer screenshot, not after.» After a yes and
  a payment method, the bot asks for the name and number first, then sends the amount and the transfer details.
  The same before a person sets the time of sessions sold one at a time. (payment.ask_contact_first, on by default;
  the older tests run with it off.)
- «If someone asks to talk to Prof. Marco, the bot should take their number and their preferred time.» Then Prof.
  Marco calls them; the chat is a person's from then on.
Why: 18 Oct-4 Nov about 6 people said yes and only 2 paid. With the WhatsApp number the team can follow up after
Meta's 24-hour window.
"""
import json
import time

from app.llm import MockProvider
from app.store import Store
from tests.conftest import TEST_PRICE, edit_business, make_bot, run, texts

NUMBER = "01012345678"


def _bot(knowledge_dir, settings, discovery=False, script=None):
    edit_business(knowledge_dir, lambda d: d["payment"].update(ask_contact_first=True))
    if discovery:
        settings.opener_style = "discovery"
    bot, client = make_bot(settings)
    if script is not None:
        class Scripted(MockProvider):
            async def complete(self, messages, temperature, max_tokens):
                self.calls.append(messages)
                return json.dumps(script(messages[-1]["content"]), ensure_ascii=False)
        bot.brain.router.providers = [Scripted()]
    return bot, client


def _ai_calls(bot) -> int:
    return len(bot.brain.router.providers[0].calls)


def _payloads(sent) -> list[str]:
    return [p for _, p in sent.quick_replies]


async def _to_the_yes(bot, psid):
    await bot.on_customer_message(psid, "عايز أعرف سعر كتاب A2 – C1", None, [])
    await bot.on_customer_message(psid, "خلصت A1", "LEVEL_DONE", [])
    await bot.on_customer_message(psid, "شغل", "REASON_WORK", [])
    await bot.on_customer_message(psid, "ابعت الـ Demo", "SAMPLES_A2", [])
    await bot.on_customer_message(psid, "عجبني، عايز أحجز", "BOOK_NOW", [])


# ---------------------------------------------------------------------------- before the transfer
def test_the_name_and_number_come_before_the_transfer_details(knowledge_dir, settings):
    bot, client = _bot(knowledge_dir, settings)

    async def scenario():
        await _to_the_yes(bot, "c1")
        await bot.on_customer_message("c1", "إنستاباي", "PAY_1", [])
        ask = bot.messenger.sent[-1].text
        assert "اسم حضرتك ورقم الواتساب" in ask and "حساب الاختبار" not in ask and str(TEST_PRICE) not in ask
        conv = bot.store.get("c1")
        assert conv["stage"] == "awaiting_details" and not conv["payment_sent_at"] and conv["pay_method"] == "1"

        await bot.on_customer_message("c1", f"أحمد {NUMBER} وبالليل أحسن", None, [])
        details = bot.messenger.sent[-1].text
        assert "حساب الاختبار 1" in details and str(TEST_PRICE) in details
        assert "ورقم الواتساب" not in details and "الواتساب اللي بعته" in details  # not asked a second time
        conv = bot.store.get("c1")
        assert conv["stage"] == "awaiting_payment" and conv["contact_at"] and conv["time_pref"] == "بالليل"
        assert bot.store.events_of("contact_received")[-1]["for"] == "payment"

        await bot.on_customer_message("c1", "", None, [{"type": "image", "payload": {"url": "x"}}])
        thanks = bot.messenger.sent[-1].text
        assert "وصلت صورة التحويل" in thanks and "رقم الواتساب" not in thanks
        assert bot.store.get("c1")["stage"] == "payment_claimed"
        assert not any(NUMBER in a for a in bot.notifier.sent)  # the number never leaves the chat
        await client.aclose()

    run(scenario())


def test_the_time_first_then_the_number(knowledge_dir, settings):
    bot, client = _bot(knowledge_dir, settings)

    async def scenario():
        await _to_the_yes(bot, "c2")
        await bot.on_customer_message("c2", "محفظة", "PAY_2", [])
        await bot.on_customer_message("c2", "الصبح", None, [])
        assert "ابعتلي بس اسم حضرتك ورقم الواتساب" in bot.messenger.sent[-1].text
        assert bot.store.get("c2")["time_pref"] == "الصبح"
        await bot.on_customer_message("c2", f"منى {NUMBER}", None, [])
        assert "حساب الاختبار 2" in bot.messenger.sent[-1].text
        await client.aclose()

    run(scenario())


def test_a_reply_without_a_number_is_asked_once_more_then_the_ai_answers(knowledge_dir, settings):
    bot, client = _bot(knowledge_dir, settings)

    async def scenario():
        await _to_the_yes(bot, "c3")
        await bot.on_customer_message("c3", "إنستاباي", "PAY_1", [])
        calls = _ai_calls(bot)
        await bot.on_customer_message("c3", "تمام", None, [])
        assert "محتاج بس اسم حضرتك ورقم الواتساب" in bot.messenger.sent[-1].text and _ai_calls(bot) == calls
        await bot.on_customer_message("c3", "هو الكتاب بيوصل امتى بعد التحويل؟", None, [])
        assert _ai_calls(bot) == calls + 1
        assert bot.store.get("c3")["stage"] == "awaiting_details"  # the AI can't move it on
        assert not bot.store.get("c3")["payment_sent_at"]
        await client.aclose()

    run(scenario())


def test_a_typed_method_after_the_pages_asks_for_the_number_first(knowledge_dir, settings):
    bot, client = _bot(knowledge_dir, settings)

    async def scenario():
        await bot.on_customer_message("c4", "عايز أعرف سعر كتاب A2 – C1", None, [])
        await bot.on_customer_message("c4", "خلصت A1", "LEVEL_DONE", [])
        await bot.on_customer_message("c4", "شغل", "REASON_WORK", [])
        await bot.on_customer_message("c4", "ابعت الـ Demo", "SAMPLES_A2", [])
        await bot.on_customer_message("c4", "انستاباي", None, [])
        assert "اسم حضرتك ورقم الواتساب" in bot.messenger.sent[-1].text
        await bot.on_customer_message("c4", f"+20 101 234 5678", None, [])
        assert "حساب الاختبار 1" in bot.messenger.sent[-1].text
        await client.aclose()

    run(scenario())


def test_a_screenshot_before_the_number_still_counts_and_asks_for_it(knowledge_dir, settings):
    bot, client = _bot(knowledge_dir, settings)

    async def scenario():
        await _to_the_yes(bot, "c5")
        await bot.on_customer_message("c5", "إنستاباي", "PAY_1", [])
        await bot.on_customer_message("c5", "", None, [{"type": "image", "payload": {"url": "x"}}])
        assert "اسم حضرتك ورقم الواتساب" in bot.messenger.sent[-1].text
        assert bot.store.get("c5")["stage"] == "payment_claimed"
        assert any(a.startswith("PAYMENT: screenshot") for a in bot.notifier.sent)
        await client.aclose()

    run(scenario())


def test_sessions_take_the_number_before_prof_marco_sets_the_time(knowledge_dir, settings):
    bot, client = _bot(knowledge_dir, settings, discovery=True)

    async def scenario():
        await bot.on_customer_message("c6", "تفاصيل", None, [])
        await bot.on_customer_message("c6", "شغل", "REASON_WORK", [])
        await bot.on_customer_message("c6", "خلصت A1", "LEVEL_DONE", [])
        await bot.on_customer_message("c6", "الكلام والمحادثة", "NEED_SPEAKING", [])
        assert bot.store.get("c6")["stage"] == "scheduling"
        await bot.on_customer_message("c6", "بالليل", "SLOT_EVENING", [])
        assert "Prof. Marco يظبط معاك الميعاد" in bot.messenger.sent[-1].text
        assert "رقم الواتساب" in bot.messenger.sent[-1].text and not bot.store.get("c6")["person_owns"]
        await bot.on_customer_message("c6", f"كريم {NUMBER}", None, [])
        assert "Prof. Marco هيظبط الميعاد على جدوله وجدولك" in bot.messenger.sent[-1].text
        assert bot.store.get("c6")["person_owns"] == 1
        assert any("SESSIONS: wants conv" in a and "بالليل" in a for a in bot.notifier.sent)
        await client.aclose()

    run(scenario())


def test_the_follow_up_while_waiting_for_the_number(knowledge_dir, settings):
    bot, client = _bot(knowledge_dir, settings)

    async def scenario():
        await _to_the_yes(bot, "c7")
        await bot.on_customer_message("c7", "إنستاباي", "PAY_1", [])
        past = time.time() - 3 * 3600
        bot.store.update("c7", last_customer_at=past - 60, last_bot_at=past)
        assert await bot.run_followups() == 1
        assert "ابعتلي اسم حضرتك ورقم الواتساب وأبعتلك بيانات التحويل" in bot.messenger.sent[-1].text
        await client.aclose()

    run(scenario())


# ---------------------------------------------------------------------------- «عايز أكلم بروف ماركو»
def test_asking_for_prof_marco_takes_the_number_and_the_time(knowledge_dir, settings):
    bot, client = _bot(knowledge_dir, settings, discovery=True)

    async def scenario():
        await bot.on_customer_message("k1", "تفاصيل", None, [])
        calls = _ai_calls(bot)
        await bot.on_customer_message("k1", "ممكن أتكلم مع بروف ماركو؟", None, [])
        ask = bot.messenger.sent[-1]
        assert "عشان Prof. Marco يكلمك بنفسه" in ask.text and "رقم الواتساب" in ask.text
        assert _payloads(ask) == ["SLOT_MORNING", "SLOT_EVENING", "SLOT_ANY"]
        assert bot.store.get("k1")["stage"] == "callback" and not bot.store.get("k1")["person_owns"]
        await bot.on_customer_message("k1", "الصبح", "SLOT_MORNING", [])
        assert "ابعتلي رقم الواتساب اللي Prof. Marco يكلمك عليه" in bot.messenger.sent[-1].text
        await bot.on_customer_message("k1", "+39 345 123 4567", None, [])  # a customer in Italy
        assert bot.messenger.sent[-1].text == "تمام، وصلني. Prof. Marco هيكلمك الصبح على الواتساب."
        conv = bot.store.get("k1")
        assert conv["person_owns"] == 1 and conv["time_pref"] == "الصبح" and conv["contact_at"]
        assert any(a.startswith("Lead") and "CALLBACK: wants Prof. Marco to call (الصبح)" in a
                   for a in bot.notifier.sent)
        assert not any("345" in a for a in bot.notifier.sent) and _ai_calls(bot) == calls
        n = len(bot.messenger.sent)
        await bot.on_customer_message("k1", "تمام شكرا", None, [])
        assert len(bot.messenger.sent) == n  # Prof. Marco's chat now
        await client.aclose()

    run(scenario())


def test_the_number_and_the_time_in_the_same_message(knowledge_dir, settings):
    bot, client = _bot(knowledge_dir, settings, discovery=True)

    async def scenario():
        await bot.on_customer_message("k2", f"عايز اكلم ماركو، رقمي {NUMBER} وبالليل أحسن", None, [])
        assert bot.messenger.sent[-1].text == "تمام، وصلني. Prof. Marco هيكلمك بالليل على الواتساب."
        assert bot.store.get("k2")["person_owns"] == 1
        await client.aclose()

    run(scenario())


def test_the_number_first_then_the_time(knowledge_dir, settings):
    bot, client = _bot(knowledge_dir, settings, discovery=True)

    async def scenario():
        await bot.on_customer_message("k3", "عايز أكلم حد", None, [])
        await bot.on_customer_message("k3", NUMBER, None, [])
        assert "الصبح ولا بالليل" in bot.messenger.sent[-1].text
        await bot.on_customer_message("k3", "أي وقت", "SLOT_ANY", [])
        assert "هيكلمك في أقرب وقت" in bot.messenger.sent[-1].text
        await client.aclose()

    run(scenario())


def test_a_number_given_for_the_payment_is_not_asked_again(knowledge_dir, settings):
    bot, client = _bot(knowledge_dir, settings)

    async def scenario():
        await _to_the_yes(bot, "k4")
        await bot.on_customer_message("k4", "إنستاباي", "PAY_1", [])
        await bot.on_customer_message("k4", f"أحمد {NUMBER} بالليل", None, [])
        await bot.on_customer_message("k4", "ممكن بروف ماركو يكلمني الأول؟", None, [])
        assert bot.messenger.sent[-1].text == "تمام، وصلني. Prof. Marco هيكلمك بالليل على الواتساب."
        await client.aclose()

    run(scenario())


def test_no_number_after_asking_for_marco_goes_to_a_person(knowledge_dir, settings):
    bot, client = _bot(knowledge_dir, settings, discovery=True)

    async def scenario():
        await bot.on_customer_message("k5", "عايز أكلم مستر ماركو", None, [])
        await bot.on_customer_message("k5", "لا مش هينفع رقم، كلموني هنا", None, [])
        assert bot.store.get("k5")["person_owns"] == 1
        assert any("didn't leave a WhatsApp number" in a for a in bot.notifier.sent)
        await client.aclose()

    run(scenario())


def test_the_ai_can_ask_for_a_call(knowledge_dir, settings):
    def model(last):
        return {"reply": "أكيد، Prof. Marco هيكلمك بنفسه.", "action": "request_call"}

    bot, client = _bot(knowledge_dir, settings, discovery=True, script=model)

    async def scenario():
        await bot.on_customer_message("k6", "تفاصيل", None, [])
        await bot.on_customer_message("k6", "أنا بفهم أكتر على التليفون، ينفع نتواصل مباشرة؟", None, [])
        out = texts(bot)[-2:]
        assert out[0] == "أكيد، Prof. Marco هيكلمك بنفسه." and "رقم الواتساب" in out[1]
        assert bot.store.get("k6")["stage"] == "callback"
        await client.aclose()

    run(scenario())


def test_the_follow_up_after_asking_for_marco(knowledge_dir, settings):
    bot, client = _bot(knowledge_dir, settings, discovery=True)

    async def scenario():
        await bot.on_customer_message("k7", "عايز أكلم حد", None, [])
        past = time.time() - 3 * 3600
        bot.store.update("k7", last_customer_at=past - 60, last_bot_at=past)
        assert await bot.run_followups() == 1
        nudge = bot.messenger.sent[-1]
        assert "لسه حابب Prof. Marco يكلمك؟" in nudge.text and _payloads(nudge)[0] == "SLOT_MORNING"
        await client.aclose()

    run(scenario())


# ---------------------------------------------------------------------------- pieces
def test_numbers_times_and_the_export():
    from app import intents
    for text in (NUMBER, "اسمي منى +39 345 123 4567", "0020 100 123 4567", "١٠١٢٣٤٥٦٧٨٩ ده رقمي"):
        assert intents.has_whatsapp_number(text), text
    for text in ("الساعة 7", "خلصت A1 من سنتين", "250 جنيه"):
        assert not intents.has_whatsapp_number(text), text
    assert intents.time_pref("بالليل بعد الشغل") == "بالليل" and intents.time_pref("الصبح") == "الصبح"
    assert intents.time_pref("اي وقت") == "أي وقت"
    assert intents.time_pref("مساء الخير") is None and intents.time_pref("صباح الخير يا فندم") is None
    for text in ("ممكن أتكلم مع بروف ماركو؟", "ابعتلي رقم المستر", "خليه يكلمني", "عايز أكلم حد"):
        assert intents.wants_human(text), text
    store = Store(":memory:")
    store.get_or_create("e1")
    store.update("e1", contact_at=time.time(), time_pref="بالليل")
    row = store.export_rows()[0]
    assert row["time_pref"] == "بالليل" and row["contact_at"]
