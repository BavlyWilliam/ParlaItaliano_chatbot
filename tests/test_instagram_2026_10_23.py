"""Instagram Direct through the same Page and app (23 Oct 2026).

Instagram webhooks arrive as object "instagram". The bot answers them with the same engine as Messenger;
only the sending differs: no button template (links go in the text), no Page labels, no uploaded images, and
echoes are recognised by the message ids the bot sent.
"""
import time

from tests.conftest import TEST_PRICE, edit_business, make_bot, run

IG_ACCOUNT = "17841400000000000"


def _ig(sender, mid, text="", **message):
    return {"object": "instagram", "entry": [{"id": IG_ACCOUNT, "time": 1, "messaging": [
        {"sender": {"id": sender}, "recipient": {"id": IG_ACCOUNT}, "timestamp": 1,
         "message": {"mid": mid, "text": text, **message}}]}]}


def _ig_echo(customer, mid, app_id=None):
    message = {"mid": mid, "text": "أهلاً", "is_echo": True}
    if app_id:
        message["app_id"] = app_id
    return {"object": "instagram", "entry": [{"id": IG_ACCOUNT, "time": 1, "messaging": [
        {"sender": {"id": IG_ACCOUNT}, "recipient": {"id": customer}, "timestamp": 1, "message": message}]}]}


def _ig_bot(settings):
    settings.instagram_enabled = True
    settings.ig_account_id = IG_ACCOUNT
    settings.inbox_labels = True
    return make_bot(settings)


def test_instagram_is_off_until_switched_on(bot):
    async def scenario():
        await bot.handle_webhook(_ig("igs1", "ig-m0", "بكام الكتاب؟"))
        assert bot.messenger.sent == []
        assert bot.store.get("igs1") is None

    run(scenario())


def test_instagram_message_gets_the_price_card_on_instagram(knowledge_dir, settings):
    bot, client = _ig_bot(settings)

    async def scenario():
        await bot.handle_webhook(_ig("igs1", "ig-m1", "عايز أعرف سعر كتاب A2"))
        first = bot.messenger.sent[-1]
        assert first.channel == "ig" and str(TEST_PRICE) in first.text
        assert [p for _, p in first.quick_replies][:1] == ["LEVEL_BEGINNER"]  # quick replies work on Instagram
        conv = bot.store.get("igs1")
        assert conv["source"] == "instagram" and bot.channel_of("igs1") == "ig"
        assert bot.messenger.labels == []  # Page labels are Messenger-only
        assert "Instagram" in bot._lead("igs1")
        await client.aclose()

    run(scenario())


def test_messenger_chats_are_unchanged_when_instagram_is_on(knowledge_dir, settings):
    bot, client = _ig_bot(settings)

    async def scenario():
        await bot.handle_webhook({"object": "page", "entry": [{"id": "999000", "messaging": [
            {"sender": {"id": "fb1"}, "recipient": {"id": "999000"},
             "message": {"mid": "fb-m1", "text": "عايز أعرف سعر كتاب A2 – C3"}}]}]})
        sent = bot.messenger.sent[-1]
        assert sent.channel == "fb" and bot.store.get("fb1")["source"] == "page"
        assert [name for _, name in bot.messenger.labels] == ["C3"]
        await client.aclose()

    run(scenario())


def test_instagram_test_link_is_sent_as_text_with_the_url(knowledge_dir, settings):
    bot, client = _ig_bot(settings)

    async def scenario():
        await bot.handle_webhook(_ig("igs2", "ig-m2", "عايز أعرف سعر كتاب A2"))
        await bot.handle_webhook(_ig("igs2", "ig-m3", "درست شوية", quick_reply={"payload": "LEVEL_UNSURE"}))
        last = bot.messenger.sent[-1]
        assert last.kind == "text" and last.channel == "ig"
        assert "https://docs.google.com/forms" in last.text  # no button template on Instagram
        await client.aclose()

    run(scenario())


def test_instagram_echo_of_our_own_message_does_not_pause(knowledge_dir, settings):
    bot, client = _ig_bot(settings)

    async def scenario():
        await bot.handle_webhook(_ig("igs3", "ig-m4", "عايز أعرف سعر كتاب A2"))
        bot.store.update("igs3", last_customer_at=time.time() - 120)  # past the automation window
        await bot.handle_webhook(_ig_echo("igs3", bot.messenger.last_mid))  # no app id, no metadata
        assert (bot.store.get("igs3")["paused_until"] or 0) == 0
        await client.aclose()

    run(scenario())


def test_person_answering_on_instagram_pauses_the_bot(knowledge_dir, settings):
    bot, client = _ig_bot(settings)

    async def scenario():
        await bot.handle_webhook(_ig("igs4", "ig-m5", "عايز أعرف سعر كتاب A2"))
        bot.store.update("igs4", last_customer_at=time.time() - 120)
        await bot.handle_webhook(_ig_echo("igs4", "ig-human-1"))
        assert bot.store.get("igs4")["paused_until"] > time.time()
        await client.aclose()

    run(scenario())


def test_shared_reel_is_read_like_a_message(knowledge_dir, settings):
    bot, client = _ig_bot(settings)

    async def scenario():
        await bot.handle_webhook(_ig("igs5", "ig-m6", "", attachments=[{"type": "ig_reel", "payload": {"url": "x"}}]))
        assert not any("image_unknown" in e.get("type", "") for e in bot.store.events_of("handoff"))
        assert bot.messenger.sent  # answered, not handed to a person
        await client.aclose()

    run(scenario())


def test_deleted_and_own_account_events_are_ignored(knowledge_dir, settings):
    bot, client = _ig_bot(settings)

    async def scenario():
        await bot.handle_webhook(_ig("igs6", "ig-m7", "", is_deleted=True))
        await bot.handle_webhook(_ig(IG_ACCOUNT, "ig-m8", "test"))
        assert bot.messenger.sent == []
        await client.aclose()

    run(scenario())


def test_local_sample_pages_hand_over_on_instagram(knowledge_dir, settings):
    edit_business(knowledge_dir, lambda d: d.update(sample_pages={"a2": ["knowledge/Pages/a2/x.png"], "a1": []}))
    bot, client = _ig_bot(settings)

    async def scenario():
        await bot.handle_webhook(_ig("igs7", "ig-m9", "عايز أعرف سعر كتاب A2"))
        await bot.handle_webhook(_ig("igs7", "ig-m10", "ابعت الصفحات", quick_reply={"payload": "SAMPLES_A2"}))
        assert not any(m.kind == "image" for m in bot.messenger.sent)
        assert any("sample pages failed" in a for a in bot.notifier.sent)
        await client.aclose()

    run(scenario())
