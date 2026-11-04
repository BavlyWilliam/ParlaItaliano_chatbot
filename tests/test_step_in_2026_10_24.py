"""24 Oct 2026: Marco answered Jana at 13:47, she asked how to book at 14:26, and the bot stayed out of the chat for
12 hours while she waited. The bot then stepped in after 20 minutes.
1 Nov 2026 (Bavly): "if a person handles the chat, the bot should never touch that chat again". The bot no longer steps
in, answers, follows up or reminds in a chat a person wrote in, not even after HUMAN_PAUSE_HOURS. The team gets the
unanswered-chat alert instead, and "Bot back on" is the only way to give the chat back."""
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


def test_the_bot_never_touches_a_chat_a_person_wrote_in(settings):
    bot, client = person_bot(settings)

    async def scenario():
        await person_took_over(bot, "jana")
        await bot.handle_messaging({"sender": {"id": "jana"}, "message": {"mid": "j2", "text": "وطريقة الحجز ازاى؟"}})
        assert not bot.messenger.sent
        now = time.time()
        assert await bot.step_in(now + 21 * 60) == 0
        assert await bot.check_unanswered(now + 20 * 60) == 1  # the team is told she's waiting
        # Past HUMAN_PAUSE_HOURS: still the person's chat. No answer, no follow-up.
        bot.store.update("jana", paused_until=0)
        await bot.handle_messaging({"sender": {"id": "jana"}, "message": {"mid": "j3", "text": "حد هنا؟"}})
        assert await bot.run_followups(now + 3 * 3600) == 0
        assert not bot.messenger.sent
        assert bot.store.events_of("bot_stepped_in") == []

    run(scenario())
    close_bot(client)


def test_bot_back_on_gives_the_chat_back_until_the_person_writes_again(settings):
    from app.main import resume_chat
    bot, client = person_bot(settings)

    async def scenario():
        await person_took_over(bot, "c2")
        resume_chat(bot, "c2")
        await bot.handle_messaging({"sender": {"id": "c2"}, "message": {"mid": "c2a", "text": "طيب والسعر كام؟"}})
        n = len(bot.messenger.sent)
        assert n >= 1  # the bot answers again
        await bot.handle_messaging({"sender": {"id": PAGE}, "recipient": {"id": "c2"},
                                    "message": {"is_echo": True, "mid": "echo-c2b", "text": "أهلاً", "app_id": "263"}})
        bot.store.update("c2", paused_until=0)
        await bot.handle_messaging({"sender": {"id": "c2"}, "message": {"mid": "c2b", "text": "تمام وايه المواعيد؟"}})
        assert len(bot.messenger.sent) == n  # the person wrote again: theirs again

    run(scenario())
    close_bot(client)


def test_a_chat_the_bot_handed_over_waits_for_a_person(settings):
    bot, client = person_bot(settings)

    async def scenario():
        await bot.handle_messaging({"sender": {"id": "h1"}, "message": {"mid": "h1a", "text": "عايز أكلم حد من الفريق"}})
        assert bot.store.get("h1")["stage"] == "callback"  # 5 Nov 2026: their number and a time first
        await bot.handle_messaging({"sender": {"id": "h1"}, "message": {"mid": "h1b", "text": "فين حد يرد؟"}})
        assert bot.store.get("h1")["person_owns"] == 1  # no number: the bot handed over and promised a person
        await bot.handle_messaging({"sender": {"id": "h1"}, "message": {"mid": "h1c", "text": "ألو؟"}})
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
