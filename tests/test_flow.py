import json
import time

from app.llm import MockProvider
from tests.conftest import TEST_PRICE, edit_business, make_bot, run, texts


def test_full_sale_with_buttons(bot):
    async def scenario():
        psid = "u1"
        await bot.on_customer_message(psid, "عايز أعرف سعر كتاب A2 – C3", None, [])
        conv = bot.store.get(psid)
        assert conv["cell"] == "C3" and conv["stage"] == "qualifying_level"
        first = bot.messenger.sent[-1]
        assert str(TEST_PRICE) in first.text
        assert [p for _, p in first.quick_replies] == ["LEVEL_BEGINNER", "LEVEL_UNSURE", "LEVEL_DONE",
                                                       "LEVEL_A2_DONE", "OFFLINE"]

        await bot.on_customer_message(psid, "خلصت A1", "LEVEL_DONE", [])
        assert bot.store.get(psid)["stage"] == "qualifying_reason"
        assert len(bot.messenger.sent[-1].quick_replies) == 7  # 1 Nov: + Concentrix, living in Italy

        await bot.on_customer_message(psid, "شغل", "REASON_WORK", [])
        conv = bot.store.get(psid)
        assert conv["qualified"] == 1 and conv["reason"] == "work"

        await bot.on_customer_message(psid, "ابعت الصفحات", "SAMPLES_A2", [])
        conv = bot.store.get(psid)
        assert conv["stage"] == "closing" and conv["samples_sent"] == 1
        # 5 Nov 2026: the pages come with an Audio Books track (the demo)
        assert [m.kind for m in bot.messenger.sent[-5:]] == ["text", "image", "image", "audio", "text"]
        # 1 Nov 2026: after the pages, their opinion; the payment question waits for a yes
        assert [p for _, p in bot.messenger.sent[-1].quick_replies] == ["BOOK_NOW", "QUESTION"]
        assert "تدفع" not in bot.messenger.sent[-1].text

        await bot.on_customer_message(psid, "عجبني، عايز أحجز", "BOOK_NOW", [])
        assert [p for _, p in bot.messenger.sent[-1].quick_replies] == ["PAY_1", "PAY_2", "QUESTION"]
        await bot.on_customer_message(psid, "إنستاباي", "PAY_1", [])
        assert "حساب الاختبار 1" in bot.messenger.sent[-1].text
        assert str(TEST_PRICE) in bot.messenger.sent[-1].text
        assert bot.store.get(psid)["stage"] == "awaiting_payment"

        await bot.on_customer_message(psid, "", None, [{"type": "image", "payload": {"url": "x"}}])
        conv = bot.store.get(psid)
        assert conv["stage"] == "payment_claimed" and conv["paused_until"] > time.time()
        assert any(a.startswith("PAYMENT: screenshot") for a in bot.notifier.sent)

        n = len(bot.messenger.sent)
        await bot.on_customer_message(psid, "وصل؟", None, [])
        assert len(bot.messenger.sent) == n  # paused: a person handles delivery

    run(scenario())


def test_each_payment_method_sends_its_own_details(bot):
    async def scenario():
        await bot.on_customer_message("p2", "عايز أعرف سعر كتاب A2 – C2", None, [])
        await bot.on_customer_message("p2", "محفظة", "PAY_2", [])
        assert "حساب الاختبار 2" in texts(bot)[-1] and "حساب الاختبار 1" not in texts(bot)[-1]
        assert bot.store.get("p2")["pay_method"] == "2"

    run(scenario())


def test_typed_method_name_works_like_a_tap(bot):
    async def scenario():
        await bot.on_customer_message("p3", "عايز أعرف سعر كتاب A2 – C2", None, [])
        await bot.on_customer_message("p3", "خلصت A1", "LEVEL_DONE", [])
        await bot.on_customer_message("p3", "دراسة", "REASON_STUDY", [])
        await bot.on_customer_message("p3", "ابعت الصفحات", None, [])  # typed, not tapped
        assert bot.store.get("p3")["samples_sent"] == 1
        await bot.on_customer_message("p3", "انستاباي", None, [])  # no hamza, typed by hand
        assert "حساب الاختبار 1" in texts(bot)[-1]

    run(scenario())


def test_typed_text_only_matches_the_buttons_just_shown(bot):
    async def scenario():
        await bot.on_customer_message("p4", "بكام", None, [])
        await bot.on_customer_message("p4", "هبدأ من الصفر", None, [])  # offered A1, with "ابعت صفحات A1"
        # Not the A2 button. Since 5 Nov 2026 a typed demo request gets the demo of the book they were offered (A1).
        await bot.on_customer_message("p4", "ابعت الصفحات", None, [])
        conv = bot.store.get("p4")
        assert conv["product"] == "a1" and conv["samples_sent"]
        media = [m.text for m in bot.messenger.sent if m.kind in ("image", "audio")]
        assert media and all("a1" in m for m in media)

    run(scenario())


def test_typed_button_text_works_like_a_tap(bot):
    async def scenario():
        await bot.on_customer_message("u2", "بكام", None, [])
        await bot.on_customer_message("u2", "هبدأ من الصفر", None, [])
        conv = bot.store.get("u2")
        assert conv["product"] == "a1" and conv["level"] == "beginner"
        assert "111" in bot.messenger.sent[-1].text

    run(scenario())


def test_missing_sample_pages_hand_over_without_pushing_payment(knowledge_dir, settings):
    edit_business(knowledge_dir, lambda d: d.update(sample_pages={"a2": [], "a1": []}))
    bot, client = make_bot(settings)

    async def scenario():
        await bot.on_customer_message("s1", "عايز أعرف سعر كتاب A2 – C1", None, [])
        await bot.on_customer_message("s1", "ابعت الصفحات", "SAMPLES_A2", [])
        last = bot.messenger.sent[-1]
        assert "الصفحات" in last.text and not last.quick_replies  # no payment buttons before the pages
        assert bot.store.get("s1")["paused_until"] > time.time()
        assert any("sample pages" in a for a in bot.notifier.sent)
        await client.aclose()

    run(scenario())


def test_voice_note_gets_a_text_request(bot):
    async def scenario():
        await bot.on_customer_message("u3", "", None, [{"type": "audio", "payload": {"url": "x"}}])
        assert "الرسالة الصوتية" in texts(bot)[-1] and "تكتب" in texts(bot)[-1]
        assert any(a.startswith("VOICE:") for a in bot.notifier.sent)  # a person listens, soon
        assert not (bot.store.get("u3")["paused_until"] or 0)  # a typed question still gets the bot

    run(scenario())


# ---------------------------------------------------------------------- payment claims (no model involved)
def test_book_not_received_goes_straight_to_a_person(bot):
    async def scenario():
        await bot.on_customer_message("c1", "حولت الفلوس من ساعة ومجاليش الكتاب", None, [])
        assert "التحويل" in texts(bot)[-1]
        assert bot.store.get("c1")["paused_until"] > time.time()
        assert any(a.startswith("Lead") and "PAYMENT" in a for a in bot.notifier.sent)
        assert bot.store.events_of("ai_reply") == []  # the model was never asked

    run(scenario())


def test_paid_claim_after_details_asks_for_the_screenshot(bot):
    async def scenario():
        await bot.on_customer_message("c2", "عايز أعرف سعر كتاب A2 – C4", None, [])
        await bot.on_customer_message("c2", "إنستاباي", "PAY_1", [])
        await bot.on_customer_message("c2", "حوّلتلك دلوقتي", None, [])
        assert "صورة التحويل" in texts(bot)[-1]
        assert bot.store.get("c2")["stage"] == "awaiting_payment"
        assert any("says they paid by إنستاباي" in a for a in bot.notifier.sent)

    run(scenario())


# ---------------------------------------------------------------------- a person taking over
def _echo(psid, app_id, mid, metadata=None):
    message = {"is_echo": True, "app_id": app_id, "text": "أهلاً", "mid": mid}
    if metadata:
        message["metadata"] = metadata
    return {"sender": {"id": "999000"}, "recipient": {"id": psid}, "message": message}


def test_person_replying_from_the_inbox_pauses_the_bot(bot):
    async def scenario():
        await bot.on_customer_message("u4", "عايز أعرف سعر كتاب A2 – C1", None, [])
        bot.store.update("u4", last_customer_at=time.time() - 120)  # the person answers two minutes later
        await bot.handle_messaging(_echo("u4", 263902037430900, "m-human"))
        assert bot.store.get("u4")["paused_until"] > time.time()
        n = len(bot.messenger.sent)
        await bot.on_customer_message("u4", "تمام شكراً", None, [])
        assert len(bot.messenger.sent) == n

    run(scenario())


def test_bot_ignores_its_own_echo_and_meta_automations(bot):
    async def scenario():
        await bot.on_customer_message("u5", "عايز أعرف سعر كتاب A2 – C1", None, [])
        # our own message, recognised by its metadata even without an app id match
        await bot.handle_messaging(_echo("u5", 555, "m-own", metadata="parla-bot"))
        # an ad greeting or instant reply: arrives seconds after the customer's message
        await bot.handle_messaging(_echo("u5", 777, "m-auto"))
        assert (bot.store.get("u5")["paused_until"] or 0) == 0
        assert bot.store.stats()["echo_app_ids"] == {"777": 1}

    run(scenario())


def test_ignored_app_ids_never_pause(knowledge_dir, settings):
    settings.echo_ignore_app_ids = ["888"]
    bot, client = make_bot(settings)

    async def scenario():
        await bot.on_customer_message("u6", "عايز أعرف سعر كتاب A2 – C1", None, [])
        bot.store.update("u6", last_customer_at=time.time() - 120)
        await bot.handle_messaging(_echo("u6", 888, "m-ignored"))
        assert (bot.store.get("u6")["paused_until"] or 0) == 0
        await client.aclose()

    run(scenario())


# ---------------------------------------------------------------------- the model
def test_free_text_goes_to_the_model(bot):
    async def scenario():
        await bot.on_customer_message("m1", "عايز أعرف سعر كتاب A2 – C2", None, [])
        await bot.on_customer_message("m1", "غالي", None, [])
        assert texts(bot)[-1] == "غالي؟"
        assert bot.store.events_of("ai_reply")[-1]["provider"] == "mock"

    run(scenario())


def test_forbidden_claim_from_the_model_is_never_sent(bot):
    class Liar(MockProvider):
        async def complete(self, messages, temperature, max_tokens):
            return json.dumps({"reply": "الكتاب فيه تسجيلات صوتية وهعملك خصم", "action": "none"}, ensure_ascii=False)

    bot.brain.router.providers = [Liar()]

    async def scenario():
        await bot.on_customer_message("m2", "عايز أعرف سعر كتاب A2 – C1", None, [])
        await bot.on_customer_message("m2", "فيه صوت؟", None, [])
        assert all("تسجيلات صوتية و" not in t for t in texts(bot))
        assert bot.store.get("m2")["paused_until"] > time.time()
        assert any("needs a person" in a for a in bot.notifier.sent)

    run(scenario())


def test_model_wants_to_send_payment_but_no_method_chosen(bot):
    class Payer(MockProvider):
        async def complete(self, messages, temperature, max_tokens):
            return json.dumps({"reply": "تمام.", "action": "send_payment_steps"}, ensure_ascii=False)

    bot.brain.router.providers = [Payer()]

    async def scenario():
        await bot.on_customer_message("m3", "عايز أعرف سعر كتاب A2 – C1", None, [])
        await bot.on_customer_message("m3", "خلاص هشتري", None, [])
        last = bot.messenger.sent[-1]
        assert "حساب الاختبار" not in last.text  # it asks how they want to pay instead of guessing
        assert [p for _, p in last.quick_replies][:2] == ["PAY_1", "PAY_2"]
        await bot.on_customer_message("m3", "بالمحفظة", None, [])
        assert "حساب الاختبار 2" in texts(bot)[-1]

    run(scenario())


# ---------------------------------------------------------------------- plumbing
def test_duplicate_webhook_delivery_is_processed_once(bot):
    async def scenario():
        event = {"sender": {"id": "u8"}, "recipient": {"id": "999000"},
                 "message": {"mid": "m-1", "text": "عايز أعرف سعر كتاب A2 – C4"}}
        await bot.handle_messaging(event)
        await bot.handle_messaging(event)
        assert len(bot.messenger.sent) == 1

    run(scenario())


def test_kill_switch_stops_all_replies(bot):
    async def scenario():
        bot.store.kv_set("paused", "1")
        await bot.on_customer_message("u9", "بكام", None, [])
        assert bot.messenger.sent == []

    run(scenario())


def test_comment_private_reply_continues_in_messenger(knowledge_dir, settings):
    settings.comments_enabled = True
    bot, client = make_bot(settings)

    async def scenario():
        await bot.handle_feed({"item": "comment", "verb": "add", "from": {"id": "fan1"},
                               "post_id": "999000_1", "comment_id": "cm1"})
        kinds = [m.kind for m in bot.messenger.sent]
        assert kinds == ["private_reply", "comment_reply"]
        psid = "commenter-cm1"
        assert bot.store.get(psid)["stage"] == "qualifying_level"
        await bot.on_customer_message(psid, "أيوه", None, [])  # short answer to the question in the private reply
        assert not any(m.text.startswith("أهلاً بحضرتك") for m in bot.messenger.sent[2:])  # no second price card
        await client.aclose()

    run(scenario())


def test_inbox_labels_follow_the_funnel(knowledge_dir, settings):
    settings.inbox_labels = True
    bot, client = make_bot(settings)

    async def scenario():
        await bot.on_customer_message("l1", "عايز أعرف سعر كتاب A2 – C3", None, [])
        await bot.on_customer_message("l1", "خلصت A1", "LEVEL_DONE", [])
        await bot.on_customer_message("l1", "سفر", "REASON_TRAVEL", [])
        await bot.on_customer_message("l1", "إنستاباي", "PAY_1", [])
        assert [name for _, name in bot.messenger.labels] == ["C3", "Qualified", "Price sent"]
        await client.aclose()

    run(scenario())


def test_unanswered_chat_alerts_a_person_once(bot):
    async def scenario():
        await bot.on_customer_message("w1", "عايز أعرف سعر كتاب A2 – C5", None, [])
        now = time.time()
        bot.store.update("w1", last_customer_at=now - 20 * 60, last_bot_at=now - 25 * 60)
        assert await bot.check_unanswered(now) == 1
        assert await bot.check_unanswered(now + 60) == 0
        assert any("waited 20 min" in a for a in bot.notifier.sent)

    run(scenario())


def test_old_database_gets_new_columns(tmp_path):
    import sqlite3

    from app.store import Store

    path = tmp_path / "old.sqlite3"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE conversations (psid TEXT PRIMARY KEY, stage TEXT)")
    db.commit()
    db.close()
    store = Store(str(path))
    store.get_or_create("x")
    store.update("x", pay_method="2", qualified=1)
    assert store.get("x")["pay_method"] == "2"
