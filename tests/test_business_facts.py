"""The real knowledge files: filled in, and consistent with the guardrails."""
from __future__ import annotations

from pathlib import Path

from app.guardrails import check_reply
from app.knowledge import fill, load_business

ROOT = Path(__file__).resolve().parent.parent


def real_business():
    return load_business(ROOT / "knowledge")


def test_live_mode_blockers_are_filled():
    assert real_business().problems() == []


def test_extra_prices_are_allowed_and_others_still_blocked():
    biz = real_business()
    prices = biz.product_prices()
    assert not check_reply("الكتابين مع 8 حصص بـ 600 جنيه بدل 700.", prices).blocked
    assert not check_reply("الحصة البرايفت بـ80 جنيه لمدة ساعة ونص.", prices).blocked
    assert not check_reply("اختبار تحديد المستوى مع جزء الكلام بـ150 جنيه.", prices).blocked
    assert check_reply("الكتاب بـ 999 جنيه.", prices).blocked
    assert check_reply("كتاب A2 بـ 600 جنيه.", prices).blocked  # 600 is the bundle, not A2


def test_every_worked_example_passes_the_guardrails():
    """The model copies the examples' style; an example the guardrails would block teaches a blocked reply."""
    biz = real_business()
    values = biz.values()
    for ex in biz.examples:
        for turn in ex.turns:
            (role, text), = turn.items()
            if role != "assistant":
                continue
            result = check_reply(fill(text, values), biz.product_prices(), a1_has_audio=biz.a1_has_audio)
            assert not result.blocked, (ex.id, result.violations, text)
