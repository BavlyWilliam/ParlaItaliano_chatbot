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
    sessions = biz.session_prices()
    # 1 Nov 2026 price list
    assert not check_reply("Package الكتاب A1 بـ250 جنيه للمستوى كله.", prices).blocked
    assert not check_reply("الكتابين مع 8 حصص بـ 500 جنيه.", prices).blocked
    assert not check_reply("حصص Conversation لمستوى A1 وA2 الحصة بـ100 جنيه.", prices, session_prices=sessions).blocked
    assert not check_reply("Conversation B1 الحصة بـ150 جنيه.", prices, session_prices=sessions).blocked
    assert not check_reply("تحضير إنترفيو Concentrix الحصة بـ250 جنيه.", prices, session_prices=sessions).blocked
    assert not check_reply("الحصة الأوفلاين في السنتر بـ120 جنيه.", prices).blocked
    assert not check_reply("اختبار تحديد المستوى مع جزء الكلام بـ150 جنيه.", prices).blocked
    assert check_reply("الكتاب بـ 999 جنيه.", prices).blocked
    assert check_reply("كتاب A2 بـ 100 جنيه.", prices, session_prices=sessions).blocked  # 100 is a session, not A2
    # Retired prices must never go out again
    for old in ("الكتاب بـ350 جنيه.", "الكتابين بـ600 جنيه بدل 700.", "الحصة البرايفت بـ80 جنيه."):
        assert check_reply(old, prices).blocked, old


def test_every_worked_example_passes_the_guardrails():
    """The model copies the examples' style; an example the guardrails would block teaches a blocked reply."""
    biz = real_business()
    values = biz.values()
    for ex in biz.examples:
        for turn in ex.turns:
            (role, text), = turn.items()
            if role != "assistant":
                continue
            allow = {"audio"} if biz.a1_has_audio and biz.a2_has_audio else set()  # as the brain checks
            result = check_reply(fill(text, values), biz.product_prices(), allow_claims=allow,
                                 a1_has_audio=biz.a1_has_audio, session_prices=biz.session_prices())
            assert not result.blocked, (ex.id, result.violations, text)
