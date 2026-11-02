"""2 Nov 2026, 23:19-23:22: the chat of a lead quoted 350 on 24 Oct, replayed.
- «أيوه، لسه مهتم» got the InstaPay number: the 24 Oct payment details counted as "they already said yes".
- "Bot always" clicked twice gave two answers at once; the second found no free model and said «حد من الفريق».
- «Fy 7aga conversation bs?»: no model answered, and the customer got the hand-over line instead of an answer."""
import json
import time

from app.brain import Brain
from tests.conftest import run
from tests.test_old_price_and_hours_2026_11_02 import ScriptedRouter

PSID = "lead350"


def _old_lead(bot):
    """The chat as it was: payment details sent 9 days ago, the customer just wrote again."""
    now = time.time()
    bot.store.get_or_create(PSID)
    bot.store.update(PSID, stage="awaiting_payment", product="a1", level="beginner", reason="school", qualified=1,
                     payment_sent_at=now - 9 * 86400, pay_method="1", last_bot_at=now - 9 * 86400,
                     last_customer_at=now - 60)
    bot.store.add_message(PSID, "bot", "حوّل 350 جنيه على إنستاباي")
    bot.store.add_message(PSID, "customer", "أيوه، لسه مهتم")


def _router(bot, outputs):
    r = ScriptedRouter(outputs)
    bot.brain = Brain(bot.biz, r)
    return r


def _out(reply, action="none", **kw):
    return json.dumps({"reply": reply, "action": action, "stage": kw.pop("stage", "awaiting_payment"),
                       "product": "a1", **kw}, ensure_ascii=False)


def _sent(bot):
    return [m.text for m in bot.messenger.sent if m.kind == "text"]


def test_still_interested_after_old_payment_details_is_not_a_yes(bot):
    _old_lead(bot)
    _router(bot, [_out("تمام.", action="send_payment_steps")])
    run(bot.answer_waiting(PSID))
    sent = "\n".join(_sent(bot))
    assert "حساب الاختبار" not in sent  # no payment details
    assert sent  # but a real question instead


def test_double_click_answers_once(bot):
    import asyncio
    _old_lead(bot)
    router = _router(bot, [_out("أهلاً بيك تاني، تحب أوضحلك الباكدج؟", stage="matching"),
                           _out("رد تاني", stage="matching")])

    async def both():
        await asyncio.gather(bot.answer_waiting(PSID), bot.answer_waiting(PSID))

    run(both())
    assert len(router.calls) == 1 and len(_sent(bot)) == 1


class FailingThenWorking(ScriptedRouter):
    def __init__(self, fails, outputs):
        super().__init__(outputs)
        self.fails = fails

    async def complete(self, messages, temperature=0.4, max_tokens=600):
        if self.fails:
            self.fails -= 1
            from app.llm import LLMError
            raise LLMError("gemini: timeout; groq: minute limit reached")
        return await super().complete(messages, temperature, max_tokens)

    def seconds_until_available(self):
        return 30.0  # busy for now, not out for the day


def test_no_model_retries_instead_of_handing_over(bot):
    _old_lead(bot)
    bot.store.update(PSID, payment_sent_at=None)
    router = FailingThenWorking(1, [_out("أيوه في Conversation Sessions لوحدها، الحصة بـ100 جنيه.", stage="matching",
                                         product="conv")])
    bot.brain = Brain(bot.biz, router, max_wait=0)
    run(bot.answer_waiting(PSID))
    assert not _sent(bot) and not bot.person_has(PSID)  # nothing said yet, the chat is still the bot's
    assert run(bot.retry_ai(time.time() + 61)) == 1
    assert _sent(bot) and "حد من الفريق" not in _sent(bot)[-1]
    assert not bot.person_has(PSID)


def test_no_model_three_retries_then_a_person(bot):
    _old_lead(bot)
    router = FailingThenWorking(10, [])
    bot.brain = Brain(bot.biz, router, max_wait=0)
    run(bot.answer_waiting(PSID))
    t = time.time()
    for wait in (61, 181, 421):
        run(bot.retry_ai(t + wait))
    assert bot.person_has(PSID)
