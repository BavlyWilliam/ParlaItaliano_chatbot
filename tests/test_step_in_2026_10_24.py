"""24 Oct 2026: Marco answered Jana at 13:47, she asked how to book at 14:26, and the bot stayed out of the chat for
12 hours while she waited. Now, 20 minutes after an unanswered message in a chat a person took over, the bot answers
and takes the chat back. The person's next reply from the inbox pauses it again."""
import dataclasses
import time

from tests.conftest import close_bot, make_bot, run

PAGE = "999000"
SORRY = "آسفين جداً على التأخير في الرد."


def person_bot(settings, **changes):
    return make_bot(dataclasses.replace(settings, opener_style="discovery", **changes))


async def person_took_over(bot, psid, text="اه يا فندم متاح دروس لتالتة اعدادي"):
    """A chat a person owns: their reply came from the inbox (an echo), more than a few seconds after the customer."""
    bot.store.get_or_create(psid)
    bot.store.update(psid, last_customer_at=time.time() - 3600)
    await bot.handle_messaging({"sender": {"id": PAGE}, "recipient": {"id": psid},
                                "message": {"is_echo": True, "mid": f"echo-{psid}", "text": text, "app_id": "263"}})
    assert bot.store.get(psid)["person_owns"] == 1


def test_the_bot_answers_20_minutes_after_a_person_went_quiet(settings):
    bot, client = person_bot(settings)

    async def scenario():
        await person_took_over(bot, "jana")
        await bot.handle_messaging({"sender": {"id": "jana"}, "message": {"mid": "j2", "text": "وطريقة الحجز ازاى؟"}})
        assert not bot.messenger.sent  # a person owns the chat: quiet at first
        now = time.time()
        assert await bot.step_in(now + 19 * 60) == 0
        assert await bot.step_in(now + 21 * 60) == 1
        out = [m for m in bot.messenger.sent if m.psid == "jana"]
        assert len(out) == 1 and out[0].text.startswith(SORRY)
        conv = bot.store.get("jana")
        assert conv["person_owns"] == 0 and (conv["paused_until"] or 0) < time.time()  # the bot has the chat again
        assert any("took over" in a and "answered" in a for a in bot.notifier.sent)
        assert await bot.step_in(now + 30 * 60) == 0  # once per customer message

    run(scenario())
    close_bot(client)


def test_after_stepping_in_the_bot_keeps_answering_until_the_person_replies(settings):
    bot, client = person_bot(settings)

    async def scenario():
        await person_took_over(bot, "c2")
        await bot.handle_messaging({"sender": {"id": "c2"}, "message": {"mid": "c2a", "text": "طيب والسعر كام؟"}})
        await bot.step_in(time.time() + 21 * 60)
        n = len(bot.messenger.sent)
        await bot.handle_messaging({"sender": {"id": "c2"}, "message": {"mid": "c2b", "text": "تمام وايه المواعيد؟"}})
        assert len(bot.messenger.sent) > n  # answered at once now

    run(scenario())
    close_bot(client)


def test_a_chat_the_bot_handed_over_waits_for_a_person(settings):
    bot, client = person_bot(settings)

    async def scenario():
        await bot.handle_messaging({"sender": {"id": "h1"}, "message": {"mid": "h1a", "text": "عايز أكلم حد من الفريق"}})
        assert bot.store.get("h1")["person_owns"] == 1  # the bot handed over and promised a person
        await bot.handle_messaging({"sender": {"id": "h1"}, "message": {"mid": "h1b", "text": "فين حد يرد؟"}})
        n = len(bot.messenger.sent)
        assert await bot.step_in(time.time() + 40 * 60) == 0
        assert len(bot.messenger.sent) == n

    run(scenario())
    close_bot(client)


def test_thanks_or_a_photo_after_a_person_needs_no_bot(settings):
    bot, client = person_bot(settings)

    async def scenario():
        await person_took_over(bot, "t1")
        await bot.handle_messaging({"sender": {"id": "t1"}, "message": {"mid": "t1a", "text": "شكرا"}})
        await person_took_over(bot, "t2")
        await bot.handle_messaging({"sender": {"id": "t2"}, "message": {"mid": "t2a", "attachments": [
            {"type": "image", "payload": {"url": "https://example.test/x.png"}}]}})
        assert await bot.step_in(time.time() + 25 * 60) == 0
        assert not bot.messenger.sent

    run(scenario())
    close_bot(client)


def test_payment_checks_stay_with_the_person(settings):
    bot, client = person_bot(settings)

    async def scenario():
        await person_took_over(bot, "p1")
        bot.store.update("p1", stage="payment_claimed")
        await bot.handle_messaging({"sender": {"id": "p1"}, "message": {"mid": "p1a", "text": "وصل التحويل؟"}})
        assert await bot.step_in(time.time() + 25 * 60) == 0

    run(scenario())
    close_bot(client)


def test_zero_minutes_switches_it_off(settings):
    bot, client = person_bot(settings, person_reply_grace_minutes=0)

    async def scenario():
        await person_took_over(bot, "z1")
        await bot.handle_messaging({"sender": {"id": "z1"}, "message": {"mid": "z1a", "text": "طيب والحجز؟"}})
        assert await bot.step_in(time.time() + 60 * 60) == 0

    run(scenario())
    close_bot(client)
