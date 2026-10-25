"""25 Oct 2026: a customer in Italy asked «ممكن حضرتك تبعتلى رقم انستا», then answered «انستا», and the bot asked
«تحب تدفع بإنستاباي ولا محفظة؟» four times. Marco sent the InstaPay number within seconds of «انستا»; the bot took
his message for an automatic reply and kept asking.

- «انستا», «فودافون كاش» and other usual short forms now pick the payment method.
- The bot never asks the same question twice in a day: it sends the rest of its message, or hands over.
- Mid-chat, a fast Page message is a person: the bot steps back.
- A Business Suite label (HUMAN_LABELS, default Admin) keeps the bot out of a chat."""
import dataclasses
import json
import time

from app.bot import question_of, same_question
from app.llm import MockProvider
from tests.conftest import close_bot, make_bot, run, texts

PAGE = "999000"
CHOICE = "تحب تدفع بـإنستاباي ولا محفظة؟"
INSTAPAY = "حساب الاختبار 1"  # the InstaPay details in the tests' business.yaml (live: Marco's number)
WALLET = "حساب الاختبار 2"


class Scripted(MockProvider):
    """A model that answers with the given replies, in order (the last one repeats)."""

    def __init__(self, *replies: dict):
        super().__init__()
        self.replies = list(replies)

    async def complete(self, messages, temperature, max_tokens):
        self.calls.append(messages)
        reply = self.replies[min(len(self.calls), len(self.replies)) - 1]
        return json.dumps(reply, ensure_ascii=False)


def at_payment_choice(bot, psid):
    """A chat where the bot has just asked how they'll pay, with the payment buttons."""
    async def go():
        bot.store.get_or_create(psid)
        bot.store.update(psid, stage="closing", product="a2", samples_sent=1, last_customer_at=time.time() - 60)
        bot.store.add_message(psid, "customer", "عايز أبدأ")
        await bot._say(psid, bot.biz.choice_close(), bot.biz.quick_replies("payment"))
    return go()


def msg(psid, mid, text):
    return {"sender": {"id": psid}, "message": {"mid": mid, "text": text}}


def echo(psid, mid, text, app_id=263902037430900):
    return {"sender": {"id": PAGE}, "recipient": {"id": psid},
            "message": {"is_echo": True, "app_id": app_id, "text": text, "mid": mid}}


def asked_choice(bot, psid) -> int:
    return sum(1 for m in bot.messenger.sent if m.psid == psid and m.kind == "text" and "تحب تدفع" in m.text)


# ---------------------------------------------------------------------- how people name the method
def test_typing_insta_after_the_buttons_sends_the_instapay_details(bot):
    async def scenario():
        await at_payment_choice(bot, "it1")
        await bot.handle_messaging(msg("it1", "m1", "انستا"))
        last = texts(bot)[-1]
        assert "إنستاباي" in last and INSTAPAY in last
        assert bot.store.get("it1")["pay_method"] == "1"
        assert asked_choice(bot, "it1") == 1

    run(scenario())


def test_typing_vodafone_cash_picks_the_wallet(bot):
    async def scenario():
        await at_payment_choice(bot, "it2")
        await bot.handle_messaging(msg("it2", "m1", "هحول فودافون كاش"))
        assert bot.store.get("it2")["pay_method"] == "2"

    run(scenario())


def test_asking_for_the_insta_number_gets_the_details(bot):
    bot.brain.router.providers = [Scripted({"reply": "تمام.", "stage": "awaiting_payment",
                                            "action": "send_payment_steps"})]

    async def scenario():
        await at_payment_choice(bot, "it3")
        await bot.handle_messaging(msg("it3", "m1", "تمام ممكن حضرتك تبعتلى رقم انستا"))
        assert INSTAPAY in texts(bot)[-1]
        assert asked_choice(bot, "it3") == 1

    run(scenario())


def test_the_method_can_be_in_the_message_before(bot):
    bot.brain.router.providers = [
        Scripted({"reply": "أكيد، مفيش مشكلة خالص لو حد من مصر هو اللي هيحول.", "action": "none"},
                 {"reply": "تمام.", "stage": "awaiting_payment", "action": "send_payment_steps"})]

    async def scenario():
        bot.store.get_or_create("it4")
        bot.store.update("it4", stage="closing", product="a2")
        await bot.handle_messaging(msg("it4", "m1", "ينفع حد من مصر يحول انستا؟ انا في ايطاليا"))
        await bot.handle_messaging(msg("it4", "m2", "تمام ابعتلي الرقم"))
        assert INSTAPAY in texts(bot)[-1]
        assert bot.store.get("it4")["pay_method"] == "1"

    run(scenario())


# ---------------------------------------------------------------------- never the same question twice
def test_the_same_question_twice_goes_to_a_person_instead(bot):
    bot.brain.router.providers = [Scripted({"reply": "تمام.", "stage": "closing", "action": "send_payment_steps"})]

    async def scenario():
        await at_payment_choice(bot, "rp1")
        await bot.handle_messaging(msg("rp1", "m1", "مش فاهم قصدك"))
        assert asked_choice(bot, "rp1") == 1  # not asked again
        conv = bot.store.get("rp1")
        assert conv["person_owns"] == 1 and conv["paused_until"] > time.time()
        assert texts(bot)[-1] == bot.biz.text("handoff_open" if bot.within_hours() else "handoff_closed")
        assert any("same question again" in a for a in bot.notifier.sent)
        assert bot.store.events_of("repeat_blocked")

    run(scenario())


def test_an_answer_that_ends_on_a_question_already_asked_is_sent_without_it(bot):
    answer = "الكتاب مش مبني على منهج معهد معين، بس بيغطي مستوى A2 كله."
    bot.brain.router.providers = [Scripted({"reply": f"{answer} {CHOICE}", "stage": "closing", "action": "none"})]

    async def scenario():
        await at_payment_choice(bot, "rp2")
        await bot.handle_messaging(msg("rp2", "m1", "هو الكتاب ماشي على منهج المعهد؟"))
        sent = [m for m in bot.messenger.sent if m.psid == "rp2"]
        assert sent[-1].text == answer and not sent[-1].quick_replies
        assert asked_choice(bot, "rp2") == 1
        assert not bot.store.get("rp2")["person_owns"]

    run(scenario())


def test_payment_details_asked_for_again_come_without_the_question(bot):
    async def scenario():
        await at_payment_choice(bot, "rp3")
        await bot.handle_messaging(msg("rp3", "m1", "انستا"))
        await bot._send_payment_steps("rp3", 1)  # «ابعتلي الرقم تاني»
        first, again = [m.text for m in bot.messenger.sent if m.psid == "rp3" and INSTAPAY in m.text]
        assert first.endswith("؟") and not again.endswith("؟") and INSTAPAY in again

    run(scenario())


def test_designed_follow_ups_still_go_out(settings):
    bot, client = make_bot(dataclasses.replace(settings, opener_style="discovery"))

    async def scenario():
        await bot.handle_messaging(msg("fu1", "m1", "عايز اعرف التفاصيل"))
        t = bot.store.get("fu1")["last_bot_at"]
        assert await bot.run_followups(now=t + 3 * 3600) == 1
        assert texts(bot)[-1].startswith("ولا يهمك")  # re-asks the level in other words: allowed

    run(scenario())
    close_bot(client)


def test_question_matching():
    assert question_of("تمام.\nهتحوّل إمتى تقريباً؟") == "هتحوّل إمتى تقريباً؟"
    assert question_of("تمام، شكراً.") == ""
    assert same_question("تحب تدفع بـإنستاباي ولا محفظة؟", "تحب تدفع بإنستاباي ولا محفظة ؟")
    assert same_question("وإيه اللي مخليك عايز تتعلم إيطالي دلوقتي؟", "إيه اللي مخليك عايز تتعلم إيطالي دلوقتي؟")
    assert not same_question("هتبدأ إيطالي من الصفر، ولا درست قبل كده؟",
                             "لما يبقى عندك دقيقة قولي: هتبدأ إيطالي من الصفر، ولا درست قبل كده؟")
    assert not same_question("تحب أبعتلك صفحتين؟", "تحب أبعتلك لينك الاختبار؟")


# ---------------------------------------------------------------------- a person answers fast
def test_a_fast_person_reply_mid_chat_pauses_the_bot(bot):
    async def scenario():
        await at_payment_choice(bot, "fp1")
        bot.store.update("fp1", last_customer_at=time.time())  # the customer just wrote
        await bot.handle_messaging(echo("fp1", "e1", "01210766749"))  # Marco, two seconds later
        conv = bot.store.get("fp1")
        assert conv["person_owns"] == 1 and conv["paused_until"] > time.time()
        n = len(bot.messenger.sent)
        await bot.handle_messaging(msg("fp1", "m2", "بيبقى معاد البدا امتى"))
        assert len(bot.messenger.sent) == n

    run(scenario())


def test_an_automatic_reply_to_a_first_message_still_does_not_pause(bot):
    async def scenario():
        await bot.handle_messaging(msg("fp2", "m1", "عايز أعرف سعر كتاب A2 – C1"))
        await bot.handle_messaging(echo("fp2", "e1", "أهلاً! إزاي نقدر نساعدك؟", app_id=777))
        assert (bot.store.get("fp2")["paused_until"] or 0) == 0

    run(scenario())


def test_a_reply_on_its_way_is_dropped_when_a_person_took_the_chat(bot):
    async def scenario():
        await at_payment_choice(bot, "fp3")
        bot.store.update("fp3", paused_until=time.time() + 3600, person_owns=1)
        n = len(bot.messenger.sent)
        assert await bot._say("fp3", "دول صفحتين من الكتاب.") is False
        assert len(bot.messenger.sent) == n

    run(scenario())


def test_the_whole_25_oct_chat(bot):
    """The screenshot, replayed: one choice question at most, the details at «انستا», silence after Marco."""
    bot.brain.router.providers = [Scripted(
        {"reply": "تمام.", "stage": "awaiting_payment", "action": "send_payment_steps"},
        {"reply": "أكيد، مفيش مشكلة لو حد من مصر هو اللي هيحول.", "action": "none"},
    )]

    async def scenario():
        await at_payment_choice(bot, "it")
        await bot.handle_messaging(msg("it", "m1", "تمام ممكن حضرتك تبعتلى رقم انستا"))
        await bot.handle_messaging(msg("it", "m2", "عشان اخلى حد من مصر يحولك لان انا فى ايطاليا"))
        await bot.handle_messaging(msg("it", "m3", "انستا"))
        await bot.handle_messaging(echo("it", "e1", "01210766749"))  # Marco, within seconds
        n = len(bot.messenger.sent)
        await bot.handle_messaging(msg("it", "m4", "بيبقى معاد البدا امتى"))
        assert len(bot.messenger.sent) == n  # Marco has the chat
        assert asked_choice(bot, "it") == 1
        assert sum(INSTAPAY in t for t in texts(bot)) >= 1

    run(scenario())


# ---------------------------------------------------------------------- a label puts the chat on a person
def test_a_chat_labelled_admin_gets_no_reply(bot):
    async def scenario():
        bot.messenger.person_labels["lb1"] = ["Intake", "admin"]
        calls = len(bot.brain.router.providers[0].calls)
        await bot.handle_messaging(msg("lb1", "m1", "عايز أعرف سعر كتاب A2 – C1"))
        await bot.handle_messaging(msg("lb1", "m2", "الحصص امتى؟"))
        assert not [m for m in bot.messenger.sent if m.psid == "lb1"]
        assert len(bot.brain.router.providers[0].calls) == calls  # no AI spent on it either
        assert bot.store.events_of("held_by_label")

    run(scenario())


def test_no_follow_up_or_step_in_in_a_labelled_chat(bot):
    async def scenario():
        await bot.handle_messaging(msg("lb2", "m1", "عايز أعرف سعر كتاب A2 – C1"))
        bot.messenger.person_labels["lb2"] = ["Admin"]
        bot._label_cache.clear()
        n = len(bot.messenger.sent)
        t = bot.store.get("lb2")["last_bot_at"]
        await bot.run_followups(now=t + 3 * 3600)
        assert len(bot.messenger.sent) == n

    run(scenario())


def test_removing_the_label_brings_the_bot_back(bot):
    async def scenario():
        bot.messenger.person_labels["lb3"] = ["Admin"]
        await bot.handle_messaging(msg("lb3", "m1", "عايز أعرف سعر كتاب A2 – C1"))
        assert not [m for m in bot.messenger.sent if m.psid == "lb3"]
        bot.messenger.person_labels["lb3"] = []
        bot._label_cache.clear()  # a minute later the label is read again
        await bot.handle_messaging(msg("lb3", "m2", "عايز أعرف سعر كتاب A2 – C1"))
        assert [m for m in bot.messenger.sent if m.psid == "lb3"]

    run(scenario())


def test_labels_can_be_switched_off_and_a_failed_read_keeps_the_bot_working(settings):
    bot, client = make_bot(dataclasses.replace(settings, human_labels=[]))

    async def scenario():
        bot.messenger.person_labels["lb4"] = ["Admin"]
        await bot.handle_messaging(msg("lb4", "m1", "عايز أعرف سعر كتاب A2 – C1"))
        assert [m for m in bot.messenger.sent if m.psid == "lb4"]

    run(scenario())
    close_bot(client)

    bot2, client2 = make_bot(settings)

    async def broken(psid):
        raise RuntimeError("(#100) Page Contact Terms not accepted")

    bot2.messenger.labels_of = broken

    async def scenario2():
        await bot2.handle_messaging(msg("lb5", "m1", "عايز أعرف سعر كتاب A2 – C1"))
        assert [m for m in bot2.messenger.sent if m.psid == "lb5"]

    run(scenario2())
    close_bot(client2)
