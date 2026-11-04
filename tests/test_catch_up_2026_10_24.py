"""Catch-up, 24 Oct 2026: chats the bot never heard about get an answer while Meta's 24 hours are open.

On 24 Oct no webhook reached the PC from about 09:30 to 13:45, and Instagram messages never reached the bot at all.
hoba (Instagram, 07:13) answered the Business Suite auto-reply with her level and goal and waited 7 hours; EMY and
BaTot waited too. The bot now reads the inbox every few minutes and answers every chat where the customer wrote last.
"""
import dataclasses
import time
from datetime import datetime, timezone

import httpx

from app.messenger import GraphError, Thread, ThreadMessage
from tests.conftest import close_bot, make_bot, run

IG_AUTO_REPLY = ("أهلاً بحضرتك في Parla Italiano مع Prof. Marco Ashraf.\nوصلت رسالتك، وحد من الفريق هيكمل معاك "
                 "بنفسه.\nهتبدأ إيطالي من الصفر، ولا درست قبل كده؟ وإيه اللي مخليك عايز تتعلمه دلوقتي؟")
SORRY = "آسفين جداً على التأخير في الرد."


def customer(mid, ts, text="", kinds=None):
    return ThreadMessage(mid, ts, False, text, kinds or [])


def page(mid, ts, text):
    return ThreadMessage(mid, ts, True, text)


def discovery_bot(settings, **changes):
    return make_bot(dataclasses.replace(settings, opener_style="discovery", instagram_enabled=True, **changes))


def sent_to(bot, psid):
    return [m for m in bot.messenger.sent if m.psid == psid]


def test_instagram_chat_answered_after_the_auto_reply(settings):
    bot, client = discovery_bot(settings)

    async def scenario():
        now = time.time()
        t0 = now - 7 * 3600
        bot.messenger.threads["ig"] = [Thread("ig-hoba", "ig", [
            customer("ig1", t0, "ما هي محتويات الكورس؟"),
            page("ig2", t0 + 3, IG_AUTO_REPLY),  # Business Suite's auto-reply: not an answer
            customer("ig3", t0 + 60, "درست لوحدي"),
            customer("ig4", t0 + 70, "محتاجاه للشغل"),
        ])]
        status = await bot.catch_up(now)
        assert status["channels"]["ig"] == {"chats_checked": 1, "answered": 1}
        out = sent_to(bot, "ig-hoba")
        assert out and out[0].channel == "ig"
        assert out[0].text.startswith(SORRY)  # 7 hours late: say sorry first
        conv = bot.store.get("ig-hoba")
        assert conv["source"] == "instagram"
        assert abs(conv["last_customer_at"] - (t0 + 70)) < 1  # Meta's 24 hours count from her message
        history = [(h["role"], h["text"]) for h in bot.store.history("ig-hoba")]
        assert history[:2] == [("customer", "ما هي محتويات الكورس؟"), ("bot", IG_AUTO_REPLY)]
        assert ("customer", "درست لوحدي\nمحتاجاه للشغل") in history  # her two answers read as one
        # The auto-reply asked her level and goal, so the bot doesn't send its own opener again.
        assert not any("هتبدأ إيطالي من الصفر" in m.text for m in out)
        # The next run finds nothing new to answer.
        n = len(bot.messenger.sent)
        await bot.catch_up(now + 120)
        assert len(bot.messenger.sent) == n

    run(scenario())
    close_bot(client)


def test_missed_messenger_price_question_gets_the_opener_with_an_apology(settings):
    bot, client = discovery_bot(settings)

    async def scenario():
        now = time.time()
        bot.messenger.threads["fb"] = [Thread("fb-1", "fb", [customer("m1", now - 2 * 3600, "بكام الكورس؟")])]
        await bot.catch_up(now)
        out = sent_to(bot, "fb-1")
        assert len(out) == 1 and out[0].channel == "fb"
        assert out[0].text.startswith(SORRY + "\nأهلاً بحضرتك")
        assert "أكيد هقولك التكلفة" in out[0].text  # opener_price: the price is promised
        assert [p for _, p in out[0].quick_replies][:1] == ["REASON_WORK"]  # 5 Nov 2026: the motive first
        assert bot.store.get("fb-1")["stage"] == "qualifying_reason"

    run(scenario())
    close_bot(client)


def test_a_few_minutes_late_needs_no_apology(settings):
    bot, client = discovery_bot(settings)

    async def scenario():
        now = time.time()
        bot.messenger.threads["fb"] = [Thread("fb-2", "fb", [customer("m1", now - 4 * 60, "بكام الكورس؟")])]
        await bot.catch_up(now)
        assert sent_to(bot, "fb-2")[0].text.startswith("أهلاً بحضرتك")

    run(scenario())
    close_bot(client)


def test_chats_someone_answered_are_left_alone_and_the_bot_steps_back(settings):
    bot, client = discovery_bot(settings)

    async def scenario():
        now = time.time()
        t = now - 3 * 3600
        bot.messenger.threads["fb"] = [Thread("fb-jana", "fb", [
            customer("j1", t, "عايزة دروس لتالتة إعدادي"),
            page("j2", t + 2 * 3600, "أهلاً بحضرتك، ..."),  # Marco, by hand, while the bot was offline
        ])]
        status = await bot.catch_up(now)
        assert status["channels"]["fb"]["answered"] == 0
        assert not sent_to(bot, "fb-jana")
        conv = bot.store.get("fb-jana")
        assert conv["person_owns"] == 1 and conv["paused_until"] > now  # as if the lost echo had arrived

    run(scenario())
    close_bot(client)


def test_the_bots_own_quick_reply_is_an_answer_not_a_person(settings):
    bot, client = discovery_bot(settings)

    async def scenario():
        now = time.time()
        t = now - 3600
        bot.store.seen("q1")  # the webhook brought it and the bot answered within seconds
        bot.messenger.threads["fb"] = [Thread("fb-q", "fb", [customer("q1", t, "بكام"), page("q2", t + 6, "أهلاً")])]
        await bot.catch_up(now)
        assert not sent_to(bot, "fb-q")
        assert (bot.store.get("fb-q") or {}).get("person_owns") in (None, 0)

    run(scenario())
    close_bot(client)


def test_messages_the_webhook_already_brought_are_not_answered_twice(settings):
    bot, client = discovery_bot(settings)

    async def scenario():
        now = time.time()
        await bot.handle_messaging({"sender": {"id": "fb-w"}, "message": {"mid": "w1", "text": "شكرا"}})
        n = len(bot.messenger.sent)
        bot.messenger.threads["fb"] = [Thread("fb-w", "fb", [customer("w1", now - 600, "شكرا")])]
        await bot.catch_up(now)
        assert len(bot.messenger.sent) == n

    run(scenario())
    close_bot(client)


def test_too_old_for_meta_or_still_the_webhooks_turn(settings):
    bot, client = discovery_bot(settings)

    async def scenario():
        now = time.time()
        bot.messenger.threads["fb"] = [
            Thread("fb-old", "fb", [customer("o1", now - 23.6 * 3600, "بكام")]),
            Thread("fb-new", "fb", [customer("n1", now - 30, "بكام")]),
        ]
        await bot.catch_up(now)
        assert not sent_to(bot, "fb-old") and not sent_to(bot, "fb-new")
        assert not bot.store.was_seen("n1")  # left for the webhook, or for the next run

    run(scenario())
    close_bot(client)


def test_a_chat_a_person_owns_stays_quiet(settings):
    bot, client = discovery_bot(settings)

    async def scenario():
        now = time.time()
        bot.store.get_or_create("fb-p")
        bot.store.update("fb-p", stage="matching", paused_until=now + 3600, person_owns=1,
                         last_customer_at=now - 7200, last_bot_at=now - 7000)
        bot.messenger.threads["fb"] = [Thread("fb-p", "fb", [customer("p1", now - 600, "طيب والحصص امتى؟")])]
        await bot.catch_up(now)
        assert not sent_to(bot, "fb-p")
        assert bot.store.was_seen("p1")

    run(scenario())
    close_bot(client)


def test_paused_bot_reads_nothing(settings):
    bot, client = discovery_bot(settings)

    async def scenario():
        bot.store.kv_set("paused", "1")
        bot.messenger.threads["fb"] = [Thread("fb-x", "fb", [customer("x1", time.time() - 600, "بكام")])]
        status = await bot.catch_up()
        assert status["skipped"] == "the bot is paused"
        assert not bot.messenger.sent

    run(scenario())
    close_bot(client)


def test_an_instagram_read_error_is_shown_and_messenger_still_runs(settings):
    bot, client = discovery_bot(settings)

    async def scenario():
        now = time.time()
        bot.messenger.threads["ig"] = GraphError("Graph API conversations failed: 403 (#3) no permission", 403, 3)
        bot.messenger.threads["fb"] = [Thread("fb-y", "fb", [customer("y1", now - 600, "بكام")])]
        status = await bot.catch_up(now)
        assert "no permission" in status["channels"]["ig"]["error"]
        assert status["channels"]["fb"]["answered"] == 1
        assert bot.catchup_status is status

    run(scenario())
    close_bot(client)


def test_instagram_is_read_only_when_switched_on(settings):
    bot, client = make_bot(dataclasses.replace(settings, opener_style="discovery", instagram_enabled=False))

    async def scenario():
        status = await bot.catch_up()
        assert list(status["channels"]) == ["fb"]

    run(scenario())
    close_bot(client)


def test_a_failed_send_is_tried_again_on_the_next_run(settings):
    bot, client = discovery_bot(settings)

    async def scenario():
        now = time.time()
        bot.messenger.threads["fb"] = [Thread("fb-z", "fb", [customer("z1", now - 600, "بكام")])]
        bot.messenger.fail_next = httpx.ConnectError("internet down")
        status = await bot.catch_up(now)
        assert status["channels"]["fb"]["failed"] == 1 and not sent_to(bot, "fb-z")
        assert not bot.store.was_seen("z1")
        await bot.catch_up(now + 120)
        assert len(sent_to(bot, "fb-z")) == 1

    run(scenario())
    close_bot(client)


def test_an_instagram_photo_goes_to_a_person(settings):
    bot, client = discovery_bot(settings)

    async def scenario():
        now = time.time()
        bot.messenger.threads["ig"] = [Thread("ig-ph", "ig", [customer("ph1", now - 900)])]
        await bot.catch_up(now)
        assert not sent_to(bot, "ig-ph")
        assert any("photo, sticker or voice note" in a for a in bot.notifier.sent)

    run(scenario())
    close_bot(client)


# ---------------------------------------------------------------- follow-ups survive an internet drop

def _due_followup(bot, psid):
    now = time.time()
    bot.store.get_or_create(psid)
    bot.store.update(psid, stage="qualifying_level", last_customer_at=now - 3 * 3600, last_bot_at=now - 3 * 3600 + 5)
    return now


def test_a_followup_that_failed_on_a_network_error_is_sent_later(settings):
    bot, client = discovery_bot(settings)

    async def scenario():
        now = _due_followup(bot, "fu1")
        bot.messenger.fail_next = httpx.ConnectError("internet down")
        assert await bot.run_followups(now) == 0
        assert bot.store.get("fu1")["followups_sent"] == 0  # not given up
        assert await bot.run_followups(now + 60) == 0       # waits 15 minutes before trying again
        assert await bot.run_followups(now + 16 * 60) == 1
        assert bot.store.get("fu1")["followups_sent"] == 1
        assert bot.store.kv_get("fu_fail:fu1") is None

    run(scenario())
    close_bot(client)


def test_a_followup_outside_metas_window_stops_for_good(settings):
    bot, client = discovery_bot(settings)

    async def scenario():
        now = _due_followup(bot, "fu2")
        bot.messenger.fail_next = GraphError("(#10) outside allowed window", 400, 10, 2018278)
        await bot.run_followups(now)
        assert bot.store.get("fu2")["followups_sent"] == 3

    run(scenario())
    close_bot(client)


# ---------------------------------------------------------------- reading the inbox from Meta

def test_live_client_reads_instagram_conversations():
    from app.messenger import Messenger

    seen_urls = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(request.url)
        if request.url.path.endswith("/999000") and "instagram_business_account" in str(request.url):
            return httpx.Response(200, json={"instagram_business_account": {"id": "1784", "username": "parla"},
                                             "id": "999000"})
        assert request.url.params["platform"] == "instagram"
        assert request.url.params["fields"] == "updated_time,messages.limit(10){id,created_time,from,message}"
        return httpx.Response(200, json={"data": [
            {"updated_time": "2026-10-24T04:14:30+0000", "id": "c1", "messages": {"data": [
                {"id": "m3", "created_time": "2026-10-24T04:14:30+0000", "from": {"username": "hoba", "id": "IG9"},
                 "message": "محتاجاه للشغل"},
                {"id": "m2", "created_time": "2026-10-24T04:13:55+0000", "from": {"username": "parla", "id": "17841"},
                 "message": "أهلاً بحضرتك"},
                {"id": "m1", "created_time": "2026-10-24T04:13:52+0000", "from": {"username": "hoba", "id": "IG9"},
                 "message": ""},
            ]}},
            {"updated_time": "2026-10-20T10:00:00+0000", "id": "c2", "messages": {"data": []}},
        ], "paging": {"next": "https://graph.facebook.com/v26.0/next?access_token=x"}})

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            m = Messenger("999000", "TOKEN", "v26.0", client)
            since = datetime(2026, 10, 23, 12, tzinfo=timezone.utc).timestamp()
            return await m.recent_threads("ig", since)

    threads = run(scenario())
    assert len(threads) == 1  # c2 is older than `since`, and the next page isn't fetched
    t = threads[0]
    assert (t.psid, t.channel) == ("IG9", "ig")
    assert [(x.mid, x.from_page, x.text) for x in t.messages] == [
        ("m1", False, ""), ("m2", True, "أهلاً بحضرتك"), ("m3", False, "محتاجاه للشغل")]
    assert t.messages[0].ts == datetime(2026, 10, 24, 4, 13, 52, tzinfo=timezone.utc).timestamp()
    assert len(seen_urls) == 2


def test_live_client_reads_messenger_attachments_and_meta_error_codes():
    from app.messenger import Messenger, is_permanent

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(400, json={"error": {"message": "(#10) This message is sent outside of allowed "
                                                       "window.", "code": 10, "error_subcode": 2018278}})
        assert "attachments{mime_type}" in request.url.params["fields"]
        return httpx.Response(200, json={"data": [
            {"updated_time": "2026-10-24T08:00:00+0000", "messages": {"data": [
                {"id": "v1", "created_time": "2026-10-24T08:00:00+0000", "from": {"name": "X", "id": "PSID1"},
                 "message": "", "attachments": {"data": [{"mime_type": "audio/mpeg"}]}},
            ]}}]})

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            m = Messenger("999000", "TOKEN", "v26.0", client)
            threads = await m.recent_threads("fb", 0)
            try:
                await m.send_text("PSID1", "hi")
            except GraphError as exc:
                return threads, exc

    threads, exc = run(scenario())
    assert threads[0].psid == "PSID1" and threads[0].messages[0].kinds == ["audio"]
    assert exc.code == 10 and exc.subcode == 2018278 and is_permanent(exc)
    assert "TOKEN" not in str(exc)
    assert not is_permanent(httpx.ConnectError("getaddrinfo failed"))


def test_live_client_reads_past_an_old_chat_and_fetches_missing_senders():
    """24 Oct 14:41: Instagram showed "0 chats checked" with no error. The reader no longer stops at the first old
    chat, fetches a message's sender when the list gives only its id, and reports what Meta returned."""
    from app.messenger import Messenger

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/999000"):
            return httpx.Response(200, json={"instagram_business_account": {"id": "1784", "username": "parla"}})
        if path.endswith("/conversations"):
            return httpx.Response(200, json={"data": [
                {"updated_time": "2026-10-20T10:00:00+0000", "messages": {"data": []}},  # old, listed first
                {"updated_time": "2026-10-24T01:40:00+0000", "messages": {"data": [
                    {"id": "mx", "created_time": "2026-10-24T01:40:00+0000"}]}},  # no sender in the list
            ]})
        assert path.endswith("/mx")
        return httpx.Response(200, json={"id": "mx", "created_time": "2026-10-24T01:40:00+0000",
                                         "from": {"username": "marco", "id": "IGM"}, "message": "???"})

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            m = Messenger("999000", "TOKEN", "v26.0", client)
            since = datetime(2026, 10, 23, 12, tzinfo=timezone.utc).timestamp()
            return await m.recent_threads("ig", since), m.last_read["ig"]

    threads, read = run(scenario())
    assert [(t.psid, t.messages[0].text) for t in threads] == [("IGM", "???")]
    assert read == {"from_meta": 2, "last_24h": 1, "with_customer": 1}


def test_health_shows_what_meta_returned(settings):
    bot, client = discovery_bot(settings)

    async def scenario():
        bot.messenger.last_read = {"fb": {"from_meta": 5, "last_24h": 5, "with_customer": 5}}
        status = await bot.catch_up()
        assert status["channels"]["fb"]["meta_returned"] == {"from_meta": 5, "last_24h": 5, "with_customer": 5}

    run(scenario())
    close_bot(client)
