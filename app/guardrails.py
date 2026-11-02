"""Checks every AI-written reply before it reaches a customer.

The model is told the rules; this module enforces them. A reply that makes a forbidden claim or quotes a
price that isn't in business.yaml is never sent: the bot hands over to a person instead.

Arabic is checked clause by clause (split at commas, full stops and question marks), on a normalized copy
of the text, so a negation in one clause can't excuse a claim in the next.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
TASHKEEL_RE = re.compile("[ؐ-ًؚ-ٰٟۖ-ۭـ]")

EMOJI_RE = re.compile(
    "["
    "\U0001F000-\U0001FAFF"  # pictographs, emoticons, transport, symbols
    "☀-➿"          # misc symbols, dingbats
    "⬀-⯿"
    "️‍⃣"
    "]+"
)
URL_RE = re.compile(r"(https?://\S+|www\.\S+|\b\S+\.(?:com|net|org|eg|me|ly)\S*)", re.IGNORECASE)
PHONE_RE = re.compile(r"(?:\+?20|0)?1[0125][\s-]?\d{3,4}[\s-]?\d{4}")

CLAUSE_RE = re.compile(r"([^،,.!؟?\n؛;:]+)([،,.!؟?\n؛;:]*)")
WORD_RE = re.compile(r"[\w%]+")
NUMBER_RE = re.compile(r"(?<![a-z\d])(\d+(?:[.,]\d+)?)(?![\d])")

NEGATIONS = {"مش", "مفيش", "مافيش", "لا", "ليس", "بدون", "غير", "ولا", "بلاش", "مفيهوش", "مفيهاش", "مافيهوش",
             "معندناش", "ماعندناش", "ملناش", "مالناش", "مقدرش", "مانقدرش", "منقدرش", "لاء"}
CONDITIONALS = {"لو", "اذا", "لما", "ان"}
UNIT_WORDS = ("وحد", "مرحل", "مراحل", "دقيق", "دقايق", "ساع", "يوم", "ايام", "صفح", "امتحان", "شهر", "شهور",
              "سن", "مستوي", "طالب", "قاعد", "جمل", "كلم", "درس", "دروس", "مره", "مرات", "%")
CURRENCY_WORDS = {"جنيه", "جنيها", "جنية", "ج", "جم", "egp", "le", "pound", "pounds"}
PRICE_WORDS = {"السعر", "سعر", "سعره", "سعرها", "بسعر", "المبلغ", "مبلغ", "بكام", "تمنه", "تمن", "التمن"}
# «الحصة بـ100 جنيه» in a sentence about A1/A2 conversation is a session price, not a wrong A1 price (1 Nov 2026).
SESSION_WORDS = ("حصه", "الحصه", "للحصه", "سيشن", "السيشن", "session", "محادثه", "conversation")
NOT_PRICE_BEFORE = {"الوحده", "وحده", "الساعه", "ساعه", "سنه", "السنه", "صفحه", "الصفحه", "رقم", "يوم", "مستوي"}


@dataclass
class Claim:
    name: str
    pattern: re.Pattern
    if_ok: bool        # "لو محتاج شهادة..." (if you need a certificate...) is not a claim
    question_ok: bool  # "تسجيلات صوتية؟" (asking back) is not a claim; a 1-2 word mirror always is fine


# Matched against normalize_text() output: no hamza on alef, ة -> ه, ى -> ي.
CLAIMS: list[Claim] = [
    Claim("audio", re.compile(r"تسجيلات|ملفات صوت|صوتيات|\bاوديو|\baudio"), True, True),
    Claim("certificate", re.compile(r"شهاده (?:معتمده|رسميه|من)|هتاخد شهاده|بتديك شهاده|معاه شهاده|بشهاده"), True, True),
    Claim("guarantee", re.compile(r"مضمون|ضمان|\bنضمن|\bبنضمن|\bاضمن|اكيد هتنجح|هتنجح في|هتعدي (?:ال)?امتحان|"
                                  r"هتتقبل|هيتقبل|100 ?%"), False, False),
    Claim("discount", re.compile(r"خصم|تخفيض|عرض خاص|\bاوفر\b|كوبون|بنص السعر|سعر خاص"), False, False),
    Claim("syllabus", re.compile(r"نفس منهج|مطابق (?:ل|لل)منهج|ماشي مع منهج|زي منهج"), True, True),
    Claim("visa_job", re.compile(r"تاشيره|فيزا السفر|فيزا ايطاليا|الفيزا هتطلع|هتلاقي شغل|وظيفه مضمونه"), False, False),
    Claim("social_proof", re.compile(
        r"\b(?:بال|و)?(?:الاف|مئات)\b|\b(?:الف|مية|ميت)\s+(?:طالب|شخص|حد|واحد)|"
        r"(?:اكتر من|فوق|حوالي)\s+\S+\s+(?:طالب|شخص|حد|واحد)|كل اللي اشتروا|"
        r"(?:طلاب|ناس|كتير)\s+(?:اشتروه|اشتروا|جربوه|نجحوا)"), False, False),
]


@dataclass
class GuardResult:
    text: str
    violations: list[str] = field(default_factory=list)
    fixes: list[str] = field(default_factory=list)

    @property
    def blocked(self) -> bool:
        return bool(self.violations)

    @property
    def ends_with_question(self) -> bool:
        return self.text.rstrip().endswith(("؟", "?"))


def normalize_digits(text: str) -> str:
    return (text or "").translate(ARABIC_DIGITS)


def normalize_text(text: str) -> str:
    """For matching only: lower case, Western digits, no diacritics or tatweel, one spelling of alef/ya/ta marbuta."""
    t = TASHKEEL_RE.sub("", normalize_digits(text).lower())
    t = re.sub("[أإآٱ]", "ا", t).replace("ى", "ي").replace("ة", "ه")
    return re.sub(r"\s+", " ", t).strip()


def is_negation(word: str) -> bool:
    """Egyptian negation: a negation word, or a ما...ش verb (مبنعملش, ملناش). Not a "don't" order (متقلقش)."""
    for w in (word, word[1:] if word.startswith("و") and len(word) > 3 else ""):
        if not w:
            continue
        if w in NEGATIONS:
            return True
        if len(w) >= 4 and w.startswith("م") and w.endswith("ش") and not w.startswith("مت"):
            return True
    return False


def words_before(clause: str, pos: int, n: int) -> list[str]:
    """The n whole words before position pos (a word the match starts inside of doesn't count)."""
    head = clause[:pos]
    words = WORD_RE.findall(head)
    if head and not head[-1].isspace() and words:
        words = words[:-1]
    return words[-n:]


def clauses(normalized: str) -> list[tuple[str, str]]:
    """(clause text, the punctuation that ends it)."""
    return [(m.group(1).strip(), m.group(2)) for m in CLAUSE_RE.finditer(normalized) if m.group(1).strip()]


def _claim_hits(normalized: str, a1_has_audio: bool, allow: set[str]) -> list[str]:
    hits: list[str] = []
    for clause, end in clauses(normalized):
        words = WORD_RE.findall(clause)
        is_question = "؟" in end or "?" in end
        mentions_a1, mentions_a2 = "a1" in words, "a2" in words
        for claim in CLAIMS:
            if claim.name in allow or claim.name in hits:
                continue
            if claim.name == "audio" and a1_has_audio and mentions_a1 and not mentions_a2:
                continue  # true for A1 when business.yaml says A1 includes recordings
            for m in claim.pattern.finditer(clause):
                if is_question and (claim.question_ok or len(words) <= 2):
                    continue
                if any(is_negation(w) for w in words_before(clause, m.start(), 3)):
                    continue
                if claim.if_ok and any(w in CONDITIONALS for w in words_before(clause, m.start(), 6)):
                    continue
                hits.append(claim.name)
                break
    return hits


def _price_hits(normalized: str, prices: dict[str, str | None], session_prices: set[str] | None = None) -> list[str]:
    """Every amount of money in the reply must be the price of the product it is said about."""
    allowed = {p for p in prices.values() if p}
    session_prices = session_prices or set()
    hits: list[str] = []
    for clause, _ in clauses(normalized):
        words = WORD_RE.findall(clause)
        product = "a1" if "a1" in words and "a2" not in words else "a2" if "a2" in words and "a1" not in words else None
        for m in NUMBER_RE.finditer(clause):
            amount = m.group(1).replace(",", ".")
            amount = amount[:-2] if amount.endswith(".0") else amount
            after = WORD_RE.findall(clause[m.end():])[:2]
            before_text = clause[: m.start()]
            before = WORD_RE.findall(before_text)[-2:]
            attached = re.search(r"(?:^|\s)(ب|بـ|ل|لـ)$", before_text)  # "بـ250" (for 250) vs "لـ12 وحدة"
            if after and any(after[0].startswith(u) for u in UNIT_WORDS):
                continue
            if before and before[-1] in NOT_PRICE_BEFORE:
                continue
            money = (after and after[0] in CURRENCY_WORDS) or any(w in PRICE_WORDS for w in before) \
                or (attached and attached.group(1).startswith("ب"))
            try:
                value = float(amount)
            except ValueError:
                continue
            big = 50 <= value <= 100000 and not (1900 <= value <= 2100 and "." not in amount)
            if not (money or big):
                continue
            expected = prices.get(product) if product else None
            per_session = amount in session_prices and any(w in clause for w in SESSION_WORDS)
            if product and expected and amount != expected and not per_session:
                hits.append(f"price {amount} is not the {product.upper()} price")
            elif amount not in allowed:
                hits.append(f"price {amount} not in business.yaml")
    return hits


def mentions_money(text: str) -> bool:
    """True if the text names an amount of money (any amount): used to keep prices out of early messages."""
    return bool(_price_hits(normalize_text(EMOJI_RE.sub("", text or "")), {}))


def check_reply(
    text: str,
    allowed_prices: set[str] | dict[str, str | None],
    max_chars: int = 500,
    allow_claims: set[str] | None = None,
    a1_has_audio: bool = False,
    session_prices: set[str] | None = None,
) -> GuardResult:
    """allowed_prices: {"a2": "250", "a1": "150"} (or a plain set when the product doesn't matter)."""
    result = GuardResult(text=(text or "").strip())
    if not result.text:
        result.violations.append("empty")
        return result

    cleaned = EMOJI_RE.sub("", result.text)
    if cleaned != result.text:
        result.fixes.append("removed emojis")
    if URL_RE.search(cleaned):
        cleaned = URL_RE.sub("", cleaned)
        result.fixes.append("removed links")
    if PHONE_RE.search(normalize_digits(cleaned)):
        # Payment numbers are only ever sent by the code, never by the model.
        cleaned = PHONE_RE.sub("", normalize_digits(cleaned))
        result.fixes.append("removed phone numbers")

    prices = allowed_prices if isinstance(allowed_prices, dict) else {f"p{i}": p for i, p in enumerate(allowed_prices)}
    normalized = normalize_text(cleaned)
    result.violations.extend(_price_hits(normalized, prices, session_prices))
    result.violations.extend(f"claim:{h}" for h in _claim_hits(normalized, a1_has_audio, allow_claims or set()))

    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip()
    if len(cleaned) > max_chars:
        cut = max(cleaned.rfind(ch, 0, max_chars) for ch in ("؟", "?", ".", "!", "\n"))
        cleaned = cleaned[: cut + 1] if cut > max_chars // 3 else cleaned[:max_chars].rstrip()
        result.fixes.append("shortened")
    result.text = cleaned
    return result
