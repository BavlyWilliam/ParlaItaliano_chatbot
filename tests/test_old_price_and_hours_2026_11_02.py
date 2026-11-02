"""2 Nov 2026: a lead quoted 350 on 24 Oct came back at 22:49 and asked «ممكن تفاصيل». The model copied 350 from
the chat, the guard blocked it, and the customer only got «الفريق بيرد من 10:00 لـ 22:00». Now:
- a draft blocked only for a wrong price gets one rewrite with the current prices before any hand-over;
- hours.always_open: customers are answered at any hour, follow-ups still wait for start-end."""
from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from app.brain import Brain
from app.config import Settings
from tests.conftest import close_bot, edit_business, make_bot, run


class ScriptedRouter:
    """Returns the scripted model outputs in order and records the prompts it was given."""

    def __init__(self, outputs: list[str]):
        self.outputs = list(outputs)
        self.calls: list[list[dict]] = []

    async def complete(self, messages, temperature=0.4, max_tokens=600):
        self.calls.append(messages)
        return self.outputs.pop(0), "scripted"

    def seconds_until_available(self):
        return None

    def share_used(self):
        return 0.0

    def usage(self):
        return {}


def _out(reply: str, **kw) -> str:
    return json.dumps({"reply": reply, "action": "none", "stage": "closing", "product": "a1", **kw},
                      ensure_ascii=False)


def _brain(bot, outputs):
    router = ScriptedRouter(outputs)
    return Brain(bot.biz, router), router


def test_old_price_is_rewritten_not_handed_over(bot):
    a1 = bot.biz.product_prices()["a1"]
    brain, router = _brain(bot, [
        _out("الـ 350 جنيه ده اشتراك مستوى A1 كامل."),
        _out(f"السعر دلوقتي بقى {a1} جنيه لمستوى A1 كامل."),
    ])
    history = [{"role": "bot", "text": "الاشتراك بـ350 جنيه."}, {"role": "customer", "text": "ممكن تفاصيل"}]
    d = run(brain.decide({"stage": "awaiting_payment", "product": "a1"}, history))
    assert d.action != "handoff_human" and not d.blocked
    assert a1 in d.reply and "350" not in d.reply
    assert len(router.calls) == 2
    assert "350" in router.calls[1][-1]["content"]  # the rewrite request names the problem
    assert any("rewrote" in f for f in d.fixes)


def test_price_still_wrong_after_rewrite_hands_over(bot):
    brain, router = _brain(bot, [_out("بـ350 جنيه لمستوى A1."), _out("بـ350 جنيه لمستوى A1 برضه.")])
    d = run(brain.decide({"stage": "closing"}, [{"role": "customer", "text": "بكام"}]))
    assert d.action == "handoff_human" and d.blocked and len(router.calls) == 2


def test_claim_block_is_not_retried(bot):
    brain, router = _brain(bot, [_out("الكتاب ده مضمون هتنجح في الامتحان.")])
    d = run(brain.decide({"stage": "closing"}, [{"role": "customer", "text": "هنجح؟"}]))
    assert d.action == "handoff_human" and len(router.calls) == 1


def test_prompt_warns_about_old_prices(bot):
    prompt = Brain(bot.biz, ScriptedRouter([])).system_prompt({"stage": "closing"}, "ممكن تفاصيل")
    assert "no longer valid" in prompt


def _late_night_bot(settings: Settings, always_open: bool):
    def change(data):
        data["hours"] = {"timezone": "Africa/Cairo", "start": "10:00", "end": "22:00", "always_open": always_open}
    edit_business(__import__("pathlib").Path(settings.knowledge_dir), change)
    return make_bot(settings)


def _at(hh_mm: str) -> float:
    h, m = map(int, hh_mm.split(":"))
    return datetime(2026, 11, 2, h, m, tzinfo=ZoneInfo("Africa/Cairo")).timestamp()


def test_always_open_answers_at_night_but_followups_wait(settings):
    bot, client = _late_night_bot(settings, True)
    try:
        assert bot.within_hours(_at("22:49")) and bot.within_hours(_at("03:00"))
        assert not bot.in_send_window(_at("22:49")) and not bot.in_send_window(_at("03:00"))
        assert bot.in_send_window(_at("12:00"))
        prompt = bot.brain.system_prompt({"stage": "closing"}, "hi")
        assert "any time" in prompt and "10:00 to 22:00" not in prompt
    finally:
        close_bot(client)


def test_hours_come_back_when_always_open_is_false(settings):
    bot, client = _late_night_bot(settings, False)
    try:
        assert not bot.within_hours(_at("22:49")) and bot.within_hours(_at("12:00"))
        assert "10:00 to 22:00" in bot.brain.system_prompt({"stage": "closing"}, "hi")
    finally:
        close_bot(client)
