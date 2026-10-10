"""Realistic Egyptian Arabic messages for the rules that never go through the AI."""
import pytest

from app.intents import chosen_method, is_courtesy, payment_signal

# (message, payment details already sent?, expected)
CASES = [
    # clear claims that they paid us
    ("حولتلك", False, "paid_claim"),
    ("حولتهولك من شوية", False, "paid_claim"),
    ("حولتلكو المبلغ", False, "paid_claim"),
    ("بعتلك الفلوس", False, "paid_claim"),
    ("بعتلكم الفلوس على انستاباي", False, "paid_claim"),
    ("عملت التحويل", False, "paid_claim"),
    ("تم التحويل", False, "paid_claim"),
    ("الفلوس اتخصمت", False, "paid_claim"),
    ("حولت المبلغ خلاص", False, "paid_claim"),
    ("حوّلت على إنستاباي", False, "paid_claim"),
    # bare "I paid": a claim only once they have the payment details
    ("دفعت", True, "paid_claim"),
    ("حولته من ساعة", True, "paid_claim"),
    ("دفعته خلاص", True, "paid_claim"),
    ("سددت المبلغ", True, "paid_claim"),
    ("خلصت التحويل", True, "paid_claim"),
    ("دفعت", False, None),
    # not claims: conditionals, the future, someone else, other meanings
    ("لو دفعت دلوقتي الكتاب يوصل امتى؟", True, None),
    ("لو حولت بالليل هيوصلني امتى؟", True, None),
    ("لو بعت الفلوس دلوقتي توصل امتى", True, None),
    ("دفعت قبل كده لصفحة ومحدش بعت حاجة، ده نصب؟", False, None),
    ("دفعت فلوس كتير في كورسات ومستفدتش", False, None),
    ("كنت في معهد وحولت لكورس اونلاين", False, None),
    ("ينفع ادفع فودافون كاش؟", True, None),
    ("هحول بكرة", True, None),
    ("هحول بالليل إن شاء الله", True, None),
    ("ممكن أدفع على دفعتين؟", True, None),
    ("لسه مدفعتش", True, None),
    ("هبعت الفلوس بكرة", True, None),
    ("عايز أعرف سعر كتاب A2 – C1", False, None),
    # the book didn't arrive
    ("حولت الفلوس من ساعة ومجاليش الكتاب", False, "not_received"),
    ("الكتاب موصليش", False, "not_received"),
    ("الكتاب لسه موصلناش", False, "not_received"),
    ("لسه مجاتليش حاجة", True, "not_received"),
    ("محدش بعتلي الكتاب لحد دلوقتي", False, "not_received"),
    ("الكتاب موصلش", False, "not_received"),
    ("لسه مستلمتش الكتاب", False, "not_received"),
    ("حولت ومجاليش حاجة", False, "not_received"),
    ("الملف مجاش", False, "not_received"),
    # not delivery complaints
    ("انا لسه موصلتش لمستوى A2، الكتاب ينفعني؟", False, None),
    ("لسه مستلمتش المرتب، هحول اول ما اقبض", True, None),
    ("اول ما استلمت المرتب هحولك", True, None),
    ("المدرس بتاعي مجاش بقاله اسبوع", False, None),
    ("لسه مجاتليش حاجة", False, None),
]


@pytest.mark.parametrize("text, paying, expected", CASES)
def test_payment_signal(text, paying, expected):
    assert payment_signal(text, paying) == expected


@pytest.mark.parametrize("text, choice, refused", [
    ("انستاباي", 1, set()),
    ("بالمحفظة", 2, set()),
    ("مش هعرف احول انستاباي، معايا محفظة بس", 2, {1}),
    ("معنديش انستاباي", 2, {1}),
    ("انستاباي ولا محفظة؟", None, set()),
    ("مش عارف، هحول انستاباي", 1, set()),
    ("خلاص هشتري", None, set()),
])
def test_chosen_method(text, choice, refused):
    assert chosen_method(text, ["إنستاباي", "محفظة"]) == (choice, refused)


def test_courtesy():
    assert is_courtesy("شكرا جزيلا يا فندم")
    assert is_courtesy("تمام")
    assert not is_courtesy("تمام بس الملف مش بيفتح")
    assert not is_courtesy("")
