"""2 Nov 2026 (Bavly): "an option to make the bot handle a chat if I don't want to handle it, e.g. a test chat".
"Bot always" on the admin page: the bot answers that chat for good, even after a person writes in it from the inbox
or a hand-over; the team still gets the alerts. "Normal" puts the usual rules back."""
import dataclasses
import time

from tests.conftest import close_bot, make_bot, run
from tests.test_step_in_2026_10_24 import PAGE, person_took_over


def _bot(settings):
    return make_bot(dataclasses.replace(settings, opener_style="discovery"))


def _echo(psid, mid, text="تجربة من الإنبوكس"):
    return {"sender": {"id": PAGE}, "recipient": {"id": psid},
            "message": {"is_echo": True, "mid": mid, "text": text, "app_id": "263"}}


def test_bot_always_takes_back_a_person_chat_and_answers_the_waiting_message(settings):
    bot, client = _bot(settings)

    async def scenario():
        await person_took_over(bot, "test")
        await bot.handle_messaging({"sender": {"id": "test"}, "message": {"mid": "t1", "text": "ممكن تفاصيل"}})
        assert not bot.messenger.sent  # a person's chat: the bot stays out
        bot.set_bot_owns("test", True)
        assert await bot.answer_waiting("test")
        assert bot.messenger.sent  # the waiting message got an answer

    try:
        run(scenario())
    finally:
        close_bot(client)


def test_a_person_writing_does_not_take_a_bot_always_chat(settings):
    bot, client = _bot(settings)

    async def scenario():
        bot.store.get_or_create("test")
        bot.set_bot_owns("test", True)
        bot.store.update("test", last_customer_at=time.time() - 3600)
        await bot.handle_messaging(_echo("test", "e1"))
        conv = bot.store.get("test")
        assert not conv["person_owns"] and not bot.person_wrote("test") and not bot.person_has("test")
        n = len(bot.messenger.sent)
        await bot.handle_messaging({"sender": {"id": "test"}, "message": {"mid": "t2", "text": "مرحبا"}})
        assert len(bot.messenger.sent) > n

    try:
        run(scenario())
    finally:
        close_bot(client)


def test_handoff_in_a_bot_always_chat_alerts_but_keeps_the_bot(settings):
    bot, client = _bot(settings)
    alerts = []

    async def fake_alert(text):
        alerts.append(text)

    bot.notifier.alert = fake_alert

    async def scenario():
        bot.store.get_or_create("test")
        bot.set_bot_owns("test", True)
        await bot._handoff("test", "blocked ['price 350 is not the A1 price']")
        assert not bot.person_has("test")
        assert alerts and "bot-only chat" in alerts[-1]

    try:
        run(scenario())
    finally:
        close_bot(client)


def test_normal_puts_the_usual_rules_back(settings):
    bot, client = _bot(settings)

    async def scenario():
        bot.store.get_or_create("test")
        bot.set_bot_owns("test", True)
        bot.set_bot_owns("test", False)
        bot.store.update("test", last_customer_at=time.time() - 3600)
        await bot.handle_messaging(_echo("test", "e2"))
        assert bot.person_has("test")

    try:
        run(scenario())
    finally:
        close_bot(client)


def test_admin_buttons(settings):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.store import hash_id

    s = dataclasses.replace(settings, admin_token="tok")
    app = create_app(s)
    with TestClient(app) as c:
        bot = app.state.bot
        bot.store.get_or_create("test")
        bot.store.update("test", person_owns=1, paused_until=time.time() + 3600, last_customer_at=time.time())
        from app.main import _render_admin
        page = _render_admin(bot, s)
        assert "Bot back on" in page and "Bot always" in page
        r = c.post("/admin/mark", data={"lead": hash_id("test"), "outcome": "bot_owns", "token": "tok"},
                   headers={"accept": "application/json"})
        assert r.status_code == 200 and bot.bot_owns("test") and not bot.person_has("test")
        assert "bot always" in _render_admin(bot, s) and "Normal (person can take over)" in _render_admin(bot, s)
        r = c.post("/admin/mark", data={"lead": hash_id("test"), "outcome": "bot_normal", "token": "tok"},
                   headers={"accept": "application/json"})
        assert r.status_code == 200 and not bot.bot_owns("test")


def test_bot_back_on_answers_the_waiting_message(settings):
    """2 Nov 23:12: "Bot back on" cleared the pause, the button hid itself, and the customer's «أيوه، لسه مهتم»
    stayed unanswered ("waiting")."""
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.store import hash_id

    s = dataclasses.replace(settings, admin_token="tok", opener_style="discovery")
    app = create_app(s)
    with TestClient(app) as c:
        bot = app.state.bot
        run(person_took_over(bot, "cust"))
        run(bot.handle_messaging({"sender": {"id": "cust"}, "message": {"mid": "w1", "text": "أيوه، لسه مهتم"}}))
        assert not bot.messenger.sent
        r = c.post("/admin/mark", data={"lead": hash_id("cust"), "outcome": "resume", "token": "tok"},
                   headers={"accept": "application/json"})
        assert r.status_code == 200 and bot.messenger.sent and not bot.person_has("cust")
