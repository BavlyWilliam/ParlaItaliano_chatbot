"""The few customer intents that must not depend on the AI.

- payment_signal: "I paid" and "it didn't arrive". Money moments go to a person, so a miss costs a sale
  and a false alarm silences the bot in a chat: both directions are tested in tests/test_intents.py.
- chosen_method: which payment method a typed message picks (or refuses).
- is_courtesy: "شكرا", "تمام": messages that don't need an answer.

Everything works on normalize_text() output, word by word, so Arabic's attached "و" (and) and the many
spellings of the same verb don't need one regex each.
"""
from __future__ import annotations

import re

from .guardrails import WORD_RE, clauses, is_negation, normalize_text

# ---------------------------------------------------------------------------- "I paid"
_ADDRESSEE = "(?:لك|لكم|لكو|ليك|ليكم|ليكو|هولك|هولكم|هولكو|هالك|هالكم)"
PAID_VERB = re.compile(rf"^(?:حول|دفع|سدد)(?:ت|نا)(?:ه|ها|هم|هو)?{_ADDRESSEE}?$")
PAID_STRONG_VERB = re.compile(rf"^(?:حول|دفع|سدد)(?:ت|نا)(?:ه|ها|هم|هو)?{_ADDRESSEE}$")
SENT_MONEY_VERB = re.compile(rf"^بعت(?:ت|نا)?{_ADDRESSEE}?$")
DEDUCTED_VERB = re.compile(r"^اتخصم(?:ت|وا)?(?:لي|ي)?$|^اتحول(?:ت|وا)?$")
PAID_PHRASES = re.compile(r"\bتم (?:التحويل|الدفع)\b|\b(?:عملت|خلصت|عملنا|خلصنا) (?:التحويل|الدفع)\b")
MONEY_OBJECTS = {"الفلوس", "المبلغ", "التمن", "الحساب"}
ADDRESSEE_WORDS = {"لحضرتك", "لك", "ليك", "لكم", "ليكم", "ليكو", "لكو"}
NOT_ABOUT_US_BEFORE = {"لو", "لما", "اول", "قبل", "عشان", "ممكن", "ينفع", "هل", "ازاي", "امتي", "اما"}

# ---------------------------------------------------------------------------- "it didn't arrive"
NOT_ARRIVED_WORD = re.compile(
    r"^(?:ما ?)?(?:موصل|ماوصل)(?:ش|يش|نيش|ليش|ناش|تش|تنيش|تليش|تناش)$"
    r"|^ما?جا(?:ش|ليش|نيش|ناش|تش|تليش|تنيش|تناش)$"
    r"|^ما?جت(?:ش|ليش|نيش|ناش)$"
    r"|^ما?(?:ستلمت|استلمت|استلمنا|ستلمنا)ش$"
    r"|^ما?بعت(?:ليش|لناش|وليش|ولناش|وش|ش|تليش|تش|وهليش|وهوليش)$"
)
NOT_ARRIVED_PHRASES = re.compile(r"محدش بعت|لسه مستني(?:ن)? (?:الكتاب|الملف)")
BOOK_WORDS = {"الكتاب", "كتاب", "الملف", "ملف", "pdf", "الفايل", "اللينك", "لينك", "الرابط", "النسخه"}
NOT_ABOUT_DELIVERY = {"مستوي", "لمستوي", "المرتب", "مرتبي", "القبض", "الماهيه", "المدرس", "مدرس", "الاستاذ"}

# ---------------------------------------------------------------------------- courtesy
COURTESY_WORDS = {
    "شكرا", "تمام", "ماشي", "اوكي", "اوك", "ok", "okay", "متشكر", "متشكره", "متشكرين", "الله", "ربنا", "يكرمك",
    "يخليك", "تسلم", "تسلمي", "ايدك", "حاضر", "جزيلا", "ليك", "لحضرتك", "جزاك", "خيرا", "خير", "يا", "فندم",
    "باشا", "كتير", "جدا", "thanks", "thank", "you", "ميرسي", "merci", "grazie", "اتفقنا", "حلو", "جميل", "👍",
}


def _words(text: str) -> list[str]:
    return WORD_RE.findall(text)


def _variants(word: str) -> tuple[str, ...]:
    """The word, and the word without an attached "و" (and)."""
    return (word, word[1:]) if word.startswith("و") and len(word) > 3 else (word,)


def paid_claim_strength(text: str) -> str | None:
    """'strong' (clearly says they paid us), 'weak' (a bare 'I paid'), or None."""
    t = normalize_text(text)
    best: str | None = None
    for clause, _ in clauses(t):
        if PAID_PHRASES.search(clause):
            return "strong"
        words = _words(clause)
        for i, raw in enumerate(words):
            for w in _variants(raw):
                before, after = words[max(0, i - 3):i], words[i + 1:i + 5]
                if any(b in NOT_ABOUT_US_BEFORE for b in before):
                    continue  # "لو حولت..." (if I transfer...), "قبل ما ادفع"
                if DEDUCTED_VERB.match(w):
                    return "strong"
                if SENT_MONEY_VERB.match(w) and after and after[0] in MONEY_OBJECTS:
                    return "strong"
                if not PAID_VERB.match(w):
                    continue
                if "قبل" in after and ("كده" in after or "كدا" in after):
                    continue  # "دفعت قبل كده لصفحة" (I paid another page before)
                nxt = after[0] if after else ""
                if nxt == "فلوس" or nxt == "في" or (nxt.startswith("ل") and nxt not in ADDRESSEE_WORDS):
                    continue  # "دفعت فلوس كتير في كورسات", "حولت لكورس اونلاين"
                if PAID_STRONG_VERB.match(w) or nxt in ADDRESSEE_WORDS or nxt == "علي" \
                        or set(after[:2]) & MONEY_OBJECTS:
                    return "strong"
                best = "weak"
    return best


def not_arrived(text: str, paying: bool) -> bool:
    """'The book didn't arrive'. Needs a mention of the book or the payment, unless they already paid or have
    the payment details (paying=True)."""
    t = normalize_text(text)
    words = [v for w in _words(t) for v in _variants(w)]
    if any(w in NOT_ABOUT_DELIVERY for w in words):
        return False
    hit = NOT_ARRIVED_PHRASES.search(t) or any(NOT_ARRIVED_WORD.match(w) for w in words)
    if not hit:
        return False
    return paying or any(w in BOOK_WORDS for w in words) or paid_claim_strength(text) is not None


def payment_signal(text: str, paying: bool) -> str | None:
    """'not_received', 'paid_claim' or None. paying: payment details were sent (or a screenshot came)."""
    if not (text or "").strip():
        return None
    if not_arrived(text, paying):
        return "not_received"
    strength = paid_claim_strength(text)
    if strength == "strong" or (strength == "weak" and paying):
        return "paid_claim"
    return None


def method_pattern(name: str) -> re.Pattern | None:
    """How people write a payment method: its name from business.yaml plus the usual short forms.
    25 Oct: «رقم انستا» and «انستا» weren't read as InstaPay, so the bot asked «تحب تدفع بإنستاباي ولا محفظة؟»
    three times. A whole word only («انستاجرام» is not InstaPay), with the attached «ب/بال/عال/و» allowed."""
    n = normalize_text(name)
    if not n:
        return None
    forms = [re.escape(n)]
    for key, aliases in METHOD_ALIASES.items():
        if key in n:
            forms += aliases
    prefix = r"(?:و)?(?:بال|عال|لل|ال|ب|ع|ل)?"
    return re.compile(rf"(?<!\w){prefix}(?:{'|'.join(forms)})(?!\w)")


# Keyed by a piece of the method's normalized name in business.yaml.
METHOD_ALIASES: dict[str, list[str]] = {
    "انستا": [r"انست[اه] ?باي", r"انست[اه]", r"insta ?pay", r"insta", r"انستاباي"],
    "insta": [r"انست[اه] ?باي", r"انست[اه]", r"insta ?pay", r"insta"],
    "محفظ": [r"محفظ\w*", r"محافظ", r"فودافون(?: ?كاش)?", r"كاش", r"vodafone(?: ?cash)?", r"vf ?cash",
             r"اتصالات ?كاش", r"اورنج ?كاش", r"وي ?باي", r"e ?-?wallet", r"wallet"],
    "wallet": [r"محفظ\w*", r"فودافون(?: ?كاش)?", r"كاش", r"vodafone(?: ?cash)?", r"e ?-?wallet", r"wallet"],
}


def chosen_method(text: str, names: list[str]) -> tuple[int | None, set[int]]:
    """Which payment method (1-based) a message picks, and which it refuses ("معنديش انستاباي")."""
    t = normalize_text(text)
    named: set[int] = set()
    refused: set[int] = set()
    patterns = [method_pattern(name) for name in names]
    for clause, _ in clauses(t):
        for i, pattern in enumerate(patterns, 1):
            match = pattern.search(clause) if pattern else None
            if not match:
                continue
            pos = match.start()
            before = _words(clause[:pos])[-3:]
            if any((is_negation(w) and w != "ولا") or w in {"غير", "بدل"} for w in before):  # "X ولا Y" = X or Y
                refused.add(i)
            else:
                named.add(i)
    named -= refused
    if len(named) == 1:
        return next(iter(named)), refused
    if not named and refused and len(names) - len(refused) == 1:
        return next(i for i in range(1, len(names) + 1) if i not in refused), refused
    return None, refused


def is_courtesy(text: str) -> bool:
    """A short thanks/okay that doesn't need a reply (used to keep unanswered-chat alerts quiet)."""
    words = _words(normalize_text(text))
    return 0 < len(words) <= 5 and all(w in COURTESY_WORDS for w in words)


# ---------------------------------------------------------------------------- what an opener asks about
# Click-to-Messenger ads show Meta's suggested questions, and 23 of 26 ad chats on 11-12 Oct opened with one
# of them (often two at once). They are answered by code, instantly, never with «استفسار حضرتك بخصوص ايه».
TOPIC_PATTERNS: dict[str, re.Pattern] = {
    # «ممكن اعرف الباكدجات كلها» asks for the price too. 5 Nov 2026: «فى كام مستوى عندكم» asks how many levels,
    # not the price (Omar got the price hold and his level question again).
    "price": re.compile(r"سعر|بكام|\bكام\b(?!\s*(?:مستوي|مستويات|level|ليفل|وحده|وحدات|حصه|حصص|سيشن|session|"
                        r"صفحه|صفحات|ساعه|ساعات|يوم|ايام|شهر|شهور|اسبوع|دقيقه|دقايق|كتاب|كتب|طالب|واحد|مره))|"
                        r"تكلفه|تكلف|التمن|تمنه|الفلوس|price|cost|how much|"
                        r"باكدج|باكيدج|باكدجات|الباقات|\bpackages?\b"),
    # Meta's English ice-breakers («What services do you offer?», «Can I book an appointment?»): 4 Nov 2026 they went
    # to the AI as a chat's first message and got a bare level question with no greeting.
    "services": re.compile(r"\bservices?\b|\bwhat do you offer\b|\bappointment\b|خدمات|بتقدموا ايه|بتقدمو ايه|"
                           r"عندكم ايه|عندكو ايه"),
    "books": re.compile(r"الكتب|كتب\b|الكتاب|كتاب|المنهج|book"),
    "daily": re.compile(r"كل يوم|يومي|يوميا|كل اليوم|daily|every day"),
    "details": re.compile(r"تفاصيل|معلومات|details|info\b|ممكن اعرف"),
    "offline": re.compile(r"اوفلاين|اوف لاين|offline|سنتر|السنتر|حضوري|المكان فين|فين المكان|مكانكم|العنوان|"
                          r"مكانه فين|مكانها فين|شبرا|روض الفرج|المقر"),
    # Arabic, English, and Franco-Arabic (Arabic typed in Latin letters: «fy test mmkn a3mlo?», «e5tbar»)
    "test": re.compile(r"اختبار|امتحان تحديد|تحديد (?:ال)?مستوي|level test|placement|\btest\b|\bexam\b|"
                       r"\be(?:5|kh)t[ie]?bar|\b[ei]mt[ie]?7an"),
}

# "Where's the link?" in Arabic, English or Franco-Arabic. The code answers it when the test was just offered.
LINK_RE = re.compile(r"لينك|اللينك|الرابط|\blink\b|\blinks\b|\blenk\b")


def asks_for_link(text: str) -> bool:
    return bool(LINK_RE.search(normalize_text(text)))


# Meta's suggested questions, word for word as they arrive (seen 11-17 Oct). Only these exact texts count as a
# "second tap" that the price card already answered; a real follow-up question with the same words gets a reply.
ICEBREAKERS = (
    "كم سعر الدورة التدريبية",
    "ما هي الكتب التي ستستخدم في الدراسة",
    "هل يمكنني الحصول على دروس إيطالي أونلاين كل يوم",
    "ما تكلفة الخدمات التي تقدمها",
    "ممكن تفاصيل أكثر",
    "هل يمكنني الحصول على مزيد من المعلومات",
    "مرحبا هل يمكنني الحصول على مزيد من المعلومات حول هذا",
)
_PUNCT_RE = re.compile(r"[؟?!.,،]+")


def is_icebreaker(text: str) -> bool:
    t = _PUNCT_RE.sub("", normalize_text(text)).strip()
    return any(t == _PUNCT_RE.sub("", normalize_text(q)).strip() for q in ICEBREAKERS)


ADMISSION_RE = re.compile(r"قبول|دون بوسكو|دون بسكو|don bosco|المعهد|معهد")


def opener_topics(text: str) -> set[str]:
    """Which of the standard questions a message asks: price, services, books, daily, details, offline, test."""
    t = normalize_text(text)
    topics = {name for name, pattern in TOPIC_PATTERNS.items() if pattern.search(t)}
    if "test" in topics and ADMISSION_RE.search(t):
        topics.discard("test")  # «اختبار القبول» is the school's entrance exam, not our level test
    return topics


# ---------------------------------------------------------------------------- "both books"
BUNDLE_RE = re.compile(r"الكتابين|(?<!يوم )(?<!يوم ال)الاتنين|(?<!يوم )الاثنين|الباقه|الكتب الاتنين|"
                       r"a1 ?(?:و|and|\+) ?a2|both|المستويين")


def wants_bundle(text: str) -> bool:
    """'الكتابين' / 'الاتنين' / 'A1 و A2': they want both books (the bundle: 500 since 1 Nov 2026), not one."""
    return bool(BUNDLE_RE.search(normalize_text(text)))


# ---------------------------------------------------------------------------- "I want to book"
# 1 Nov 2026: the payment question comes only after the customer says yes. "No" is not a yes, even when the AI
# suggests payment details.
BOOK_RE = re.compile(
    r"(?:عايز|عاوز|عايزه|عاوزه|حابب|حابه|ممكن|نفسي|هو) ?(?:ا)?حجز|\bاحجز\b|\bهحجز\b|\bنحجز\b|"
    r"(?:عايز|عاوز|عايزه|عاوزه|حابب|حابه) ?(?:ا)?شترك|\bهشترك\b|\bاشترك ازاي|"
    r"ازاي (?:ا|ن)?(?:حجز|دفع|اشترك)|طريقه (?:الحجز|الدفع)|(?:ا|ن)دفع ازاي|"
    r"ابعت(?:لي|ي|ولي)? (?:طريقه |بيانات )?(?:الحجز|الدفع|التحويل)|"
    r"\bمعاكم\b|\bمعاكو\b|\bمعاكوا\b|(?:تمام|يلا|خلاص) (?:ن|ه)?بدا|"
    r"(?:عايز|عاوز|عايزه|عاوزه|حابب|حابه) ?(?:ا|ن)بدا\b(?! (?:من|ب|بال|في|ايطالي))|"
    r"\b(?:ه|ن)شتري\b|(?:عايز|عاوز|عايزه|عاوزه|حابب|حابه) ?(?:ا)?شتري|\bهاخد(?:ه|ها)\b|"
    r"\bهاخد (?:ال)?(?:كتاب|عرض|باكدج|package)|"
    r"\bbook(?:ing)?\b|sign me up|how (?:do|can) i pay")


def wants_to_book(text: str) -> bool:
    """«عايز أحجز», «ازاي أدفع», «معاكم»: the customer said yes. Not «مش عايز أحجز دلوقتي»."""
    t = normalize_text(text)
    for clause, _ in clauses(t):
        m = BOOK_RE.search(clause)
        if not m:
            continue
        if any(is_negation(w) and w != "ولا" for w in _words(clause[:m.start()])[-3:]):
            continue
        return True
    return False


# ---------------------------------------------------------------------------- "I'll pay tomorrow morning"
# A promise to pay later, with or without a time. ابو مينا (13 Oct) wrote «بكرة الصباح ان شاء الله احولك
# الفلوس ٣٥٠» and got a generic «جاهزين؟» the next afternoon; nobody wrote at the time he chose.
FUTURE_PAY = re.compile(
    r"\b(?:ه|ا|هن|ن)?(?:حول|احول|دفع|ادفع|سدد|اسدد)(?:لك|لكم|ليك|ليكم|هالك|هولك|ها|ه)?\b"
    r"|\bهبعت(?:لك|ليك)? (?:الفلوس|المبلغ|التحويل)|\bهحول|\bهدفع|\bهسدد|\bاحولك|\bادفعلك|\bهبعتلك الفلوس"
)
PAST_PAY = re.compile(r"\b(?:حولت|دفعت|سددت|حولتلك|دفعتلك|حولنا|دفعنا)\b")
WHEN_WORDS = {
    "tomorrow": re.compile(r"بكره|بكرة|بكرا|tomorrow"),
    "morning": re.compile(r"الصبح|الصباح|صباحا|بدري|morning"),
    "noon": re.compile(r"الضهر|الظهر|بعد الضهر|العصر"),
    "evening": re.compile(r"بالليل|الليله|بليل|المسا|بالمسا|مساء|tonight"),
    "hour": re.compile(r"(?:كمان|بعد) (?:ساعه|ساعتين|شويه|نص ساعه)"),
    "today": re.compile(r"النهارده|النهاردة|انهارده|today"),
    "later": re.compile(r"اول الشهر|اخر الشهر|بعد القبض|لما اقبض|الاسبوع الجاي|الخميس|الجمعه|السبت|الحد|الاتنين|التلات|الاربع"),
}


def promise_to_pay(text: str, asked_when: bool = False) -> dict | None:
    """{'when': <word set>} when the customer promises to pay later; None otherwise (or if they say they paid).
    asked_when: the bot's last message asked «هتحوّل إمتى؟», so a bare «بكرة الصبح» is a promise too."""
    t = normalize_text(text)
    if PAST_PAY.search(t):
        return None
    if not FUTURE_PAY.search(t) and not (asked_when and len(t.split()) <= 8):
        return None
    words = {name for name, pattern in WHEN_WORDS.items() if pattern.search(t)}
    if not words:
        return None  # "هحول" with no time is answered by the AI (it asks when)
    return {"when": words}


def promise_time(when: set[str], now_local) -> tuple[object | None, str]:
    """The local datetime to remind at, and how to say it. None = a day we can't reach inside 24 hours."""
    from datetime import timedelta
    day = now_local
    if "later" in when:
        return None, ""
    if "hour" in when:
        at = now_local + timedelta(minutes=75)
        return at, "كمان ساعة"
    if "tomorrow" in when:
        day = now_local + timedelta(days=1)
        if "evening" in when:
            return day.replace(hour=19, minute=30, second=0, microsecond=0), "بكرة الساعة 7 ونص بالليل"
        if "noon" in when:
            return day.replace(hour=13, minute=30, second=0, microsecond=0), "بكرة الساعة 1 ونص الضهر"
        return day.replace(hour=11, minute=0, second=0, microsecond=0), "بكرة الساعة 11 الصبح"
    if "evening" in when:
        at = now_local.replace(hour=20, minute=30, second=0, microsecond=0)
        if at <= now_local:
            at = now_local + timedelta(hours=1)
        return at, "النهارده الساعة 8 ونص بالليل"
    if "noon" in when:
        at = now_local.replace(hour=14, minute=0, second=0, microsecond=0)
        if at <= now_local:
            at = now_local + timedelta(hours=1)
        return at, "النهارده الساعة 2 الضهر"
    if "morning" in when:
        at = now_local.replace(hour=11, minute=0, second=0, microsecond=0)
        if at <= now_local:
            at = at + timedelta(days=1)
            return at, "بكرة الساعة 11 الصبح"
        return at, "النهارده الساعة 11 الصبح"
    # "today" only
    at = now_local + timedelta(hours=3)
    return at, "النهارده بعد 3 ساعات"


# ---------------------------------------------------------------------------- "I want a person"
# Answered by code: an AI call that only ends in a hand-over wastes the free quota (18 Oct test chat).
WANTS_HUMAN = re.compile(
    r"(?:عايز|عاوز|محتاج|ممكن|حابب|اريد|أريد) ?(?:ا|أ)?كلم|اكلم (?:حد|الاستاذ|مستر|بروف|prof|ماركو|marco)|"
    r"كلمني|بني ?ادم|حد من الفريق|موظف|خدمه العملاء|"
    # 5 Nov 2026: «ممكن أتكلم مع بروف ماركو؟», «ابعتلي رقم المستر», «خليه يكلمني»
    r"(?:ا|ن)?تكلم مع (?:حد|بروف|prof|ماركو|marco|المستر|مستر|الاستاذ|الدكتور)|"
    r"(?:رقم|نمره) (?:بروف|prof|ماركو|marco|المستر|مستر|الاستاذ|الدكتور)|يكلمني|يتصل بيا|\bcall me\b|"
    r"\b(?:3a[yw]z|3awz|3ayez|momken|7abeb)? ?a(?:k|kh)a?l(?:e)?m\b|\bkalem(?:ny|ni)\b|"
    r"\b(?:real person|human|agent|talk to (?:someone|marco|a person))\b")


def wants_human(text: str) -> bool:
    return bool(WANTS_HUMAN.search(normalize_text(text)))


# ---------------------------------------------------------------------------- "remind me in 15 minutes"
REMIND_RE = re.compile(r"فكرني|فكرنى|ذكرني|افتكرني|نبهني|تفكرني|\bt?fa?k+a?rn[iy]\b|\bt?fek+rn[iy]\b|"
                       r"\bremind(?:er| me)?\b")
MINUTES_RE = re.compile(r"(\d{1,3}) ?(?:دقيقه|دقايق|دقيقة|دق|min|mins|minute|minutes|da2i2a|da2aye2|d2ay2)\b")
HOURS_RE = re.compile(r"(\d{1,2}) ?(?:ساعه|ساعات|ساعة|hour|hours|hr|hrs|sa3a|sa3at)\b")
ONE_HOUR_RE = re.compile(r"(?:بعد|كمان) ساعه|\b(?:ba3d|kaman) sa3a\b|\bin an hour\b")
TWO_HOURS_RE = re.compile(r"ساعتين|\bsa3t[ei]+n\b")
HALF_HOUR_RE = re.compile(r"نص ساعه|\bnos sa3a\b|half an hour")


def reminder_request(text: str, now_local) -> dict | None:
    """None if this isn't «remind me ...». Otherwise {"at": datetime or None, "said": how to say it}:
    at is None when they didn't say when (the bot asks)."""
    from datetime import timedelta
    t = normalize_text(text)
    if not REMIND_RE.search(t):
        return None
    if m := MINUTES_RE.search(t):
        n = max(1, int(m.group(1)))
        return {"at": now_local + timedelta(minutes=n), "said": f"كمان {n} دقيقة"}
    if HALF_HOUR_RE.search(t):
        return {"at": now_local + timedelta(minutes=30), "said": "كمان نص ساعة"}
    if TWO_HOURS_RE.search(t):
        return {"at": now_local + timedelta(hours=2), "said": "كمان ساعتين"}
    if m := HOURS_RE.search(t):
        n = max(1, int(m.group(1)))
        return {"at": now_local + timedelta(hours=n), "said": f"كمان {n} ساعة"}
    if ONE_HOUR_RE.search(t):
        return {"at": now_local + timedelta(hours=1), "said": "كمان ساعة"}
    words = {name for name, pattern in WHEN_WORDS.items() if pattern.search(t)} - {"hour"}
    if words:
        at, said = promise_time(words, now_local)
        return {"at": at, "said": said or "في الميعاد اللي قلته"}
    return {"at": None, "said": ""}


# ---------------------------------------------------------------------------- contact details (offline leads)
PHONE_IN_TEXT = re.compile(r"(?:\+?20|0)?1[0125][\s-]?\d{3,4}[\s-]?\d{4}")
# 5 Nov 2026: a WhatsApp number before the transfer or for a call from Prof. Marco. Egyptian mobiles, or an
# international number (customers in Italy: +39 3xx...).
INTL_PHONE = re.compile(r"(?:\+|\b00)\d{1,3}[\s-]?\d[\d\s-]{7,14}\d")


def has_phone(text: str) -> bool:
    return bool(PHONE_IN_TEXT.search(normalize_text(text)))


def has_whatsapp_number(text: str) -> bool:
    t = normalize_text(text)
    return bool(PHONE_IN_TEXT.search(t) or INTL_PHONE.search(t))


# The time that suits them for the Sessions or a call (5 Nov 2026). «صباح الخير» / «مساء الخير» are greetings.
GREETINGS_RE = re.compile(r"(?:صباح|مساء) (?:الخير|النور|الفل|الورد)|good (?:morning|evening)")
TIME_PREFS = (
    ("أي وقت", re.compile(r"(?:اي|أي) وقت|في اي وقت|any ?time|مش فارق|مش فارقه|زي ما تحب")),
    ("بالليل", re.compile(r"بالليل|بليل|\bليل|المسا|مساء|بعد الشغل|evening|night|\bbel?leil\b")),
    ("الصبح", re.compile(r"الصبح|صباحا|صباحي|بدري|الضهر|الظهر|morning|\bel ?sob7\b")),
)


def time_pref(text: str) -> str | None:
    """«بالليل», «الصبح», «أي وقت», or None. Not a greeting like «مساء الخير»."""
    t = GREETINGS_RE.sub(" ", normalize_text(text))
    for label, pattern in TIME_PREFS:
        if pattern.search(t):
            return label
    return None


# ---------------------------------------------------------------------------- "I finished the test"
FINISHED_TEST = re.compile(r"^(?:خلاص )?(?:خلصت|خلصته|خلصتها|خلصنا|تم|done|finished)(?: (?:الاختبار|الامتحان|الفورم|ال?test))?$")


def finished_test(text: str) -> bool:
    return bool(FINISHED_TEST.match(_PUNCT_RE.sub("", normalize_text(text)).strip()))


# ---------------------------------------------------------------------------- "delete my data"
# The privacy page (docs/privacy.html) promises this works, so it is handled by code, never by the AI.
DELETE_DATA = re.compile(r"(?:احذف|امسح|احذفو|امسحو|احذفي|امسحي|شيل|شيلو)(?:ا)? ?(?:كل )?(?:بياناتي|البيانات بتاعتي|الداتا بتاعتي|داتا بتاعتي|معلوماتي|بيانات المحادثه)"
                         r"|delete (?:all )?my (?:data|info|information)|remove my data")


def wants_data_deleted(text: str) -> bool:
    return bool(DELETE_DATA.search(normalize_text(text)))


# ---------------------------------------------------------------------------- "can I see / hear it first?"
# 3-4 Nov 2026: three people asked to try before paying and none got a demo from the bot: «لازم يكون فى ديمو سيشن
# على الاقل اجرب طريقه الشرح», «ممكن تبعتلي نموذج صفحة من كتاب A1 ودقيقة صوت عشان أجرب قبل ما ادفع؟»,
# «عايزاشوف المحاضر». The demo (sample pages + an Audio Books track) is sent by code.
DEMO_RE = re.compile(
    r"ديمو|\bdemo\b|\bsample\b|\btrial\b|عينه|نموذج|تجريبي|"
    r"\b(?:ا|ن)?جرب(?:ه|ها)?\b|"
    r"اشوف (?:ال)?(?:شرح|محتوي|كتاب|صفح|محاضر|مدرس|استاذ|مستر|بروف|prof|طريقه الشرح)|"
    r"اسمع (?:ال)?(?:صوت|نطق|تسجيل|audio|اوديو|بروف|prof|مدرس|شرح)|"
    r"دقيقه صوت|تسجيل صوتي|"
    r"صفحتين|(?:ابعت|ابعتلي|ابعتيلي|ممكن|عايز|عاوز|عايزه|عاوزه)\s*(?:ا?شوف )?(?:ال)?صفحات|"
    r"صفحه من (?:ال)?كتاب")


def wants_demo(text: str) -> bool:
    """«ممكن أشوف الصفحتين», «عايز ديمو», «أجرب الأول»: they want to see the book and hear the audio before deciding.
    Not «مش محتاج ديمو» and not «جربت قبل كده»."""
    t = normalize_text(text)
    for clause, _ in clauses(t):
        m = DEMO_RE.search(clause)
        if not m:
            continue
        # «مفيش سيشن تجريبية؟» asks for one (4 Nov, Hager); «مش محتاج ديمو» doesn't.
        if any(is_negation(w) and w not in {"ولا", "مفيش", "مافيش"} for w in _words(clause[:m.start()])[-3:]):
            continue
        return True
    return False


def is_long_question(text: str) -> bool:
    """A message with several questions or a long paragraph (4 Nov: seven questions in one message). The scripted
    steps would answer none of them, so the AI reads it."""
    t = text or ""
    return t.count("?") + t.count("؟") >= 2 or len(_words(normalize_text(t))) >= 25
