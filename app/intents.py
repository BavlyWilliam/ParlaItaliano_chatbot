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


def chosen_method(text: str, names: list[str]) -> tuple[int | None, set[int]]:
    """Which payment method (1-based) a message picks, and which it refuses ("معنديش انستاباي")."""
    t = normalize_text(text)
    named: set[int] = set()
    refused: set[int] = set()
    for clause, _ in clauses(t):
        for i, name in enumerate(names, 1):
            n = normalize_text(name)
            pos = clause.find(n) if n else -1
            if pos < 0:
                continue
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
