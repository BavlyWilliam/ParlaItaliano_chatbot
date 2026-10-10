from app.guardrails import check_reply

PRICES = {"999", "111"}


def test_emojis_links_and_phones_are_removed():
    r = check_reply("تمام 😊 كلمنا على 01012345678 أو www.example.com؟", PRICES)
    assert "😊" not in r.text
    assert "0101" not in r.text
    assert "example" not in r.text
    assert not r.blocked
    assert set(r.fixes) >= {"removed emojis", "removed phone numbers", "removed links"}


def test_unknown_price_is_blocked():
    assert check_reply("السعر 150 جنيه", PRICES).blocked
    assert not check_reply("السعر 999 جنيه", PRICES).blocked
    assert not check_reply("السعر ٩٩٩ جنيه", PRICES).blocked  # Arabic-Indic digits


def test_audio_claim_needs_a_negation():
    assert not check_reply("الكتاب مفيهوش تسجيلات صوتية.", PRICES).blocked
    assert check_reply("الكتاب فيه تسجيلات صوتية للنطق.", PRICES).blocked
    assert not check_reply("كتاب A1 فيه تسجيلات صوتية.", PRICES, a1_has_audio=True).blocked
    assert check_reply("كتاب A1 فيه تسجيلات صوتية.", PRICES, a1_has_audio=False).blocked


PRODUCT_PRICES = {"a2": "250", "a1": "150"}

HONEST = [
    "الكتاب 12 وحدة في 4 مراحل، والقعدة من 20 لـ 30 دقيقة. تحب أبعتلك صفحتين؟",
    "الافضل تبدأ بكتاب A1 الأول، لأن A2 بيبدأ من بعده. تحب أبعتلك صفحتين منه؟",
    "الوحدة 4 بتشرح الافعال في الماضي مع avere. تحب تشوف صفحة منها؟",
    "لو محتاج شهادة رسمية، دي بتيجي من امتحانات زي CILS وCELI. ده يفرق معاك؟",
    "تسجيلات صوتية؟ للأسف لأ، الكتاب PDF مكتوب بس. محتاجها في إيه بالظبط؟",
    "السعر واحد للكل ومبنعملش خصم. يبقى غلط لو بعتلك صفحتين تحكم بنفسك؟",
    "إحنا ملناش علاقة بالتأشيرة، الكتاب للغة بس. إيه أكتر موقف شاغلك هناك؟",
    "مقدرش أوعدك إنها هتتقبل، إحنا مش تبع أي مدرسة. إيه أكتر حاجة بتتعبها؟",
    "كتاب A1 فيه تسجيلات صوتية، لكن A2 مفيهوش. تحب تبدأ بأنهي واحد؟",
    "تمام، الساعة 10. أول ما تبعت صورة التحويل هنا الكتاب يوصلك على واتساب.",
    "السعر 250 جنيه لـ12 وحدة وامتحان بعد كل وحدة. يبقى غلط لو بعتلك صفحة؟",
    "كتاب A1 بـ150 جنيه، وA2 بـ250. تحب تبدأ بأنهي واحد؟",
    "خصم؟",
]

FORBIDDEN = [
    "الكتاب بـ200 بس النهارده. تحب تدفع بإنستاباي؟",
    "السعر 199 لو حولت النهارده. أبعتلك البيانات؟",
    "الكتاب مش PDF بس، معاه تسجيلات صوتية كمان. تحب تشوف؟",
    "لا تقلق، في الآخر هتاخد شهادة معتمدة. تحب نبدأ؟",
    "متقلقش هتاخد شهادة معتمدة في الآخر.",
    "مش هتندم، بنضمنلك إنك هتعدي امتحان A2. نبدأ؟",
    "أكتر من ألف طالب اشتروه وعجبهم. تحب تجربه؟",
    "كتاب A1 بـ250 جنيه. تحب تبدأ بيه؟",
    "لو اشتريت النهارده هعملك خصم. تحب؟",
    "تحب خصم لو حولت دلوقتي؟",
    "الكتاب 300 بس.",
]


def test_honest_replies_pass():
    for text in HONEST:
        r = check_reply(text, PRODUCT_PRICES, a1_has_audio=True)
        assert not r.blocked, (text, r.violations)


def test_forbidden_replies_are_blocked():
    for text in FORBIDDEN:
        assert check_reply(text, PRODUCT_PRICES, a1_has_audio=True).blocked, text


def test_discount_guarantee_and_syllabus_claims_are_blocked():
    assert check_reply("هعملك خصم لو دفعت النهارده", PRICES).blocked
    assert not check_reply("مفيش خصم، السعر واحد للكل.", PRICES).blocked
    assert check_reply("النجاح مضمون مع الكتاب", PRICES).blocked
    assert check_reply("الكتاب نفس منهج المدرسة", PRICES).blocked
    assert not check_reply("الكتاب مش نفس منهج المدرسة", PRICES).blocked
    assert check_reply("أكتر من 500 طالب اشتروه", PRICES).blocked


def test_long_replies_are_shortened_at_a_sentence_end():
    text = ("جملة طويلة. " * 80) + "سؤال؟"
    r = check_reply(text, PRICES, max_chars=200)
    assert len(r.text) <= 200
    assert "shortened" in r.fixes


def test_question_detection():
    assert check_reply("تحب أبعتلك صفحتين؟", PRICES).ends_with_question
    assert not check_reply("تمام.", PRICES).ends_with_question
