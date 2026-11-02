import time

from tests.conftest import run


def test_followup_schedule_inside_the_24_hour_window(bot):
    async def scenario():
        psid = "f1"
        await bot.on_customer_message(psid, "عايز أعرف سعر كتاب A2 – C1", None, [])
        conv = bot.store.get(psid)
        t0 = conv["last_customer_at"]
        bot.store.update(psid, last_bot_at=t0 + 5)

        assert await bot.run_followups(now=t0 + 60 * 60) == 0          # 1 hour: too early
        assert await bot.run_followups(now=t0 + 2 * 3600 + 10) == 1    # 2 hours: first follow-up
        assert bot.store.get(psid)["followups_sent"] == 1
        assert await bot.run_followups(now=t0 + 10 * 3600) == 0        # nothing new yet
        assert await bot.run_followups(now=t0 + 20 * 3600 + 10) == 1   # 20 hours: second follow-up
        assert bot.messenger.sent[-1].text.rstrip().endswith("لسه حابب تبدأ الإيطالي مع Prof. Marco؟")  # «لسه مهتم؟» with buttons
        assert [p for _, p in bot.messenger.sent[-1].quick_replies] == ["CHECKIN_YES", "CHECKIN_LATER", "CHECKIN_NO"]
        assert await bot.run_followups(now=t0 + 30 * 3600) == 0        # past 24 h: the bot stays silent
        assert await bot.run_followups(now=t0 + 49 * 3600) == 0        # day 2+: a person is alerted instead
        assert any("quiet 2 days" in a for a in bot.notifier.sent)

    run(scenario())


def test_no_followup_when_the_customer_spoke_last(bot):
    async def scenario():
        psid = "f2"
        await bot.on_customer_message(psid, "عايز أعرف سعر كتاب A2 – C1", None, [])
        now = time.time()
        bot.store.update(psid, last_customer_at=now, last_bot_at=now - 100)
        assert await bot.run_followups(now=now + 3 * 3600) == 0

    run(scenario())
