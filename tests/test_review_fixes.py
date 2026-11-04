"""Regression tests for problems found in the pre-launch code review."""
import json
import time

from app.llm import MockProvider
from app.main import resume_chat
from tests.conftest import edit_business, make_bot, run, texts


async def _to_payment_details(bot, psid, cell="C1"):
    await bot.on_customer_message(psid, f"عايز أعرف سعر كتاب A2 – {cell}", None, [])
    await bot.on_customer_message(psid, "إنستاباي", "PAY_1", [])


# ---------------------------------------------------------------------- follow-ups never chase a payer
def test_no_payment_reminder_after_they_say_they_paid(bot):
    async def scenario():
        await _to_payment_details(bot, "f1")
        await bot.on_customer_message("f1", "حولتلك", None, [])
        t = bot.store.get("f1")["last_customer_at"]
        assert await bot.run_followups(now=t + 3 * 3600) == 0
        assert await bot.run_followups(now=t + 21 * 3600) == 0

    run(scenario())


def test_no_follow_up_after_a_hand_over_even_when_the_pause_ends(bot):
    async def scenario():
        await _to_payment_details(bot, "f2")
        await bot.on_customer_message("f2", "حولت ومجاليش حاجة", None, [])
        t = bot.store.get("f2")["last_customer_at"]
        bot.store.update("f2", last_bot_at=t + 60)  # a person answered from the inbox
        assert await bot.run_followups(now=t + 13 * 3600) == 0

    run(scenario())


def test_no_follow_up_in_a_chat_a_person_took_over(bot):
    async def scenario():
        await bot.on_customer_message("f3", "عايز أعرف سعر كتاب A2 – C1", None, [])
        bot.store.update("f3", last_customer_at=time.time() - 120)
        await bot.handle_messaging({"sender": {"id": "999000"}, "recipient": {"id": "f3"},
                                    "message": {"is_echo": True, "app_id": 263902037430900, "text": "أهلاً", "mid": "e3"}})
        t = time.time()
        assert await bot.run_followups(now=t + 13 * 3600) == 0

    run(scenario())


def test_one_failed_send_does_not_stop_the_other_follow_ups(bot):
    async def scenario():
        for psid in ("ok1", "blocked1"):
            await bot.on_customer_message(psid, "عايز أعرف سعر كتاب A2 – C2", None, [])
            t = bot.store.get(psid)["last_customer_at"]
            bot.store.update(psid, last_bot_at=t + 5)
        original = bot.messenger.send_text

        async def flaky(psid, text, quick_replies=None, messaging_type="RESPONSE"):
            if psid == "blocked1":
                raise RuntimeError("(#551) This person isn't available right now")
            await original(psid, text, quick_replies, messaging_type)

        bot.messenger.send_text = flaky
        t = bot.store.get("ok1")["last_customer_at"]
        assert await bot.run_followups(now=t + 3 * 3600) == 1
        assert bot.store.get("blocked1")["followups_sent"] == 3
        assert bot.messenger.sent[-1].messaging_type == "UPDATE"  # a follow-up the bot starts, not a reply

    run(scenario())


# ---------------------------------------------------------------------- payment details and screenshots
def test_an_image_before_payment_details_is_not_a_screenshot(bot):
    async def scenario():
        await bot.on_customer_message("i1", "عايز أعرف سعر كتاب A2 – C1", None, [])
        await bot.on_customer_message("i1", "ابعت الصفحات", "SAMPLES_A2", [])
        await bot.on_customer_message("i1", "", None, [{"type": "image", "payload": {"url": "x"}}])
        conv = bot.store.get("i1")
        assert conv["stage"] != "payment_claimed" and not conv["screenshot_at"]
        assert "صورة التحويل" not in texts(bot)[-1]
        assert not any(a.startswith("PAYMENT") for a in bot.notifier.sent)

    run(scenario())


def test_refused_method_is_never_sent(bot):
    class Payer(MockProvider):
        async def complete(self, messages, temperature, max_tokens):
            return json.dumps({"reply": "تمام.", "action": "send_payment_steps"}, ensure_ascii=False)

    bot.brain.router.providers = [Payer()]

    async def scenario():
        await _to_payment_details(bot, "m1")  # picked InstaPay first
        await bot.on_customer_message("m1", "مش هعرف احول انستاباي، معايا محفظة بس", None, [])
        assert "حساب الاختبار 2" in texts(bot)[-1]
        await bot.on_customer_message("m1", "معنديش محفظة كمان", None, [])
        assert "حساب الاختبار 1" in texts(bot)[-1]

    run(scenario())


def test_live_mode_never_sends_a_blank(knowledge_dir, settings):
    edit_business(knowledge_dir, lambda d: d["payment"]["methods"][1].update(details=None))
    settings.live_mode = True
    bot, client = make_bot(settings)

    async def scenario():
        await bot.on_customer_message("b1", "عايز أعرف سعر كتاب A2 – C1", None, [])
        await bot.on_customer_message("b1", "محفظة", "PAY_2", [])
        assert all("[بيانات الدفع]" not in t for t in texts(bot))
        assert bot.store.get("b1")["payment_sent_at"] is None
        assert any("blank from business.yaml" in a for a in bot.notifier.sent)
        await client.aclose()

    run(scenario())


# ---------------------------------------------------------------------- a person and the bot never talk at once
def test_a_person_replying_while_the_model_writes_wins(bot):
    class SlowModel(MockProvider):
        async def complete(self, messages, temperature, max_tokens):
            bot.store.update("h1", last_customer_at=time.time() - 120)
            await bot.handle_messaging({"sender": {"id": "999000"}, "recipient": {"id": "h1"},
                                        "message": {"is_echo": True, "app_id": 263902037430900,
                                                    "text": "أنا معاك", "mid": "e-h1"}})
            return json.dumps({"reply": "تحب أبعتلك صفحتين؟", "action": "none"}, ensure_ascii=False)

    bot.brain.router.providers = [SlowModel()]

    async def scenario():
        await bot.on_customer_message("h1", "عايز أعرف سعر كتاب A2 – C1", None, [])
        n = len(bot.messenger.sent)
        await bot.on_customer_message("h1", "هو الكتاب ينفع للسفر؟", None, [])
        assert len(bot.messenger.sent) == n

    run(scenario())


def test_bot_back_on_works_after_the_model_handed_over(bot):
    class Handover(MockProvider):
        async def complete(self, messages, temperature, max_tokens):
            return json.dumps({"reply": "", "action": "none", "stage": "human"}, ensure_ascii=False)

    async def scenario():
        await bot.on_customer_message("r1", "عايز أعرف سعر كتاب A2 – C1", None, [])
        bot.brain.router.providers = [Handover()]
        await bot.on_customer_message("r1", "هو الكتاب ده مناسب لابني؟", None, [])  # the model hands over
        conv = bot.store.get("r1")
        assert conv["stage"] != "human" and conv["paused_until"] > time.time()
        resume_chat(bot, "r1")
        bot.brain.router.providers = [MockProvider()]
        n = len(bot.messenger.sent)
        await bot.on_customer_message("r1", "طيب الكتاب فيه كام وحدة؟", None, [])
        assert len(bot.messenger.sent) == n + 1

    run(scenario())


def test_page_reply_in_a_chat_from_before_the_bot_counts_as_a_person(bot):
    async def scenario():
        echo = {"sender": {"id": "999000"}, "recipient": {"id": "old1"},
                "message": {"is_echo": True, "app_id": 263902037430900, "text": "هبعتلك الكتاب حالا", "mid": "e-old"}}
        await bot.handle_messaging(echo)
        bot.store.kv_set("echo_first:old1", f"{time.time() - 60}")  # the customer answers a minute later
        await bot.on_customer_message("old1", "تمام مستنيك", None, [])
        assert bot.messenger.sent == []  # no price card on top of the person's reply

    run(scenario())


def test_greeting_just_before_the_first_message_does_not_pause(bot):
    async def scenario():
        echo = {"sender": {"id": "999000"}, "recipient": {"id": "g1"},
                "message": {"is_echo": True, "app_id": 777, "text": "أهلاً! إزاي نقدر نساعدك؟", "mid": "e-g1"}}
        await bot.handle_messaging(echo)
        await bot.on_customer_message("g1", "عايز أعرف سعر كتاب A2 – C3", None, [])  # seconds later
        assert texts(bot) and texts(bot)[-1].startswith("أهلاً بحضرتك")

    run(scenario())


def test_kill_switch_also_stops_comment_replies(knowledge_dir, settings):
    settings.comments_enabled = True
    bot, client = make_bot(settings)

    async def scenario():
        bot.store.kv_set("paused", "1")
        await bot.handle_feed({"item": "comment", "verb": "add", "from": {"id": "fan2"},
                               "post_id": "999000_1", "comment_id": "cm2"})
        assert bot.messenger.sent == []
        await client.aclose()

    run(scenario())


# ---------------------------------------------------------------------- measurement and alerts
def test_a_level_mentioned_by_the_customer_is_not_an_ad_cell(bot):
    async def scenario():
        await bot.on_customer_message("c1", "عندكم كتب لحد مستوى C1؟", None, [])
        assert bot.store.get("c1")["cell"] is None
        await bot.on_customer_message("c2", "عايز أعرف سعر كتاب A2 - C4", None, [])
        assert bot.store.get("c2")["cell"] == "C4"

    run(scenario())


def test_ad_id_mapping_sets_the_cell(knowledge_dir, settings):
    settings.ad_cells = {"120211": "C5"}
    bot, client = make_bot(settings)

    async def scenario():
        await bot.on_customer_message("c3", "السعر كام؟", None, [], referral={"source": "ADS", "ad_id": "120211"})
        conv = bot.store.get("c3")
        assert conv["cell"] == "C5" and conv["source"] == "ad"
        await client.aclose()

    run(scenario())


def test_thanks_does_not_trigger_an_unanswered_alert(bot):
    async def scenario():
        await _to_payment_details(bot, "t1")
        await bot.on_customer_message("t1", "", None, [{"type": "image", "payload": {"url": "x"}}])
        await bot.on_customer_message("t1", "شكرا جزيلا", None, [])
        now = time.time() + 30 * 60
        assert await bot.check_unanswered(now) == 0

    run(scenario())


def test_quick_answer_to_a_person_in_an_older_chat_keeps_the_bot_quiet(bot):
    async def scenario():
        echo = {"sender": {"id": "999000"}, "recipient": {"id": "old2"},
                "message": {"is_echo": True, "app_id": 263902037430900, "text": "هبعتلك الكتاب حالا", "mid": "e-old2"}}
        await bot.handle_messaging(echo)
        await bot.on_customer_message("old2", "تمام مستنيك", None, [])  # seconds later, not an ad start
        assert bot.messenger.sent == []

    run(scenario())


def test_malformed_webhooks_are_ignored(bot):
    async def scenario():
        for payload in ([], "x", {"object": "page", "entry": [None]}, {"object": "page", "entry": [{"messaging": [1]}]}):
            await bot.handle_webhook(payload)
        assert bot.messenger.sent == []

    run(scenario())
