"""Loads the business facts, the sales playbook and the worked examples."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .guardrails import normalize_text

PLACEHOLDER = {
    "a2_price": "[السعر]",
    "a1_price": "[سعر A1]",
    "a2_delivery": "[المدة]",
    "details": "[بيانات الدفع]",
    "a1_includes": "[اللي بيشمله A1]",
    "method_1": "[طريقة 1]",
    "bundle_price": "[سعر الباقة]",
    "test_url": "[لينك الاختبار]",
}

# Products a chat can end up buying. "bundle" = A1 + A2 with 8 sessions. (No printed copy since 1 Nov 2026.)
# Since 1 Nov 2026 also sessions sold one at a time (business.yaml "packages"): conv = conversation A1/A2,
# conv_b1 = conversation B1, concentrix = Concentrix interview practice, italy = living in Italy, no basics yet.
PRODUCTS = ("a2", "a1", "bundle", "conv", "conv_b1", "concentrix", "italy")
SESSION_PRODUCTS = ("conv", "conv_b1", "concentrix", "italy")

# With one payment method, "بـX ولا {method_2}" becomes "بـX".
_SECOND_METHOD_RE = re.compile(r"\s*(?:ولا|أو|او)\s*\{method_2\}")


class _SafeDict(dict):
    """str.format_map that leaves unknown {keys} untouched."""

    def __missing__(self, key: str) -> str:  # pragma: no cover - trivial
        return "{" + key + "}"


def fill(text: str, values: dict[str, str]) -> str:
    if not values.get("method_2"):
        text = _SECOND_METHOD_RE.sub("", text)
    return text.format_map(_SafeDict(values))


def _fmt_price(value: Any) -> str | None:
    if value in (None, ""):
        return None
    try:
        number = float(value)
        return str(int(number)) if number.is_integer() else str(number)
    except (TypeError, ValueError):
        return str(value)


@dataclass
class Example:
    id: str
    cells: list[str]
    triggers: list[str]
    turns: list[dict[str, str]]

    def render(self, values: dict[str, str]) -> str:
        lines = []
        for turn in self.turns:
            (role, text), = turn.items()
            if role == "action":  # what the code does after the line above (e.g. send_offer sends the offer)
                lines.append(f"(action: {text})")
                continue
            who = "Customer" if role == "customer" else "Assistant"
            lines.append(f"{who}: {fill(text, values)}")
        return "\n".join(lines)


@dataclass
class PaymentMethod:
    name: str
    details: str | None


@dataclass
class Business:
    raw: dict[str, Any]
    playbook: str
    examples: list[Example] = field(default_factory=list)

    # ---- values -------------------------------------------------------
    @property
    def a2_price(self) -> str | None:
        return _fmt_price(self.raw["products"]["a2"].get("price"))

    @property
    def a1_price(self) -> str | None:
        return _fmt_price(self.raw["products"]["a1"].get("price"))

    @property
    def bundle_price(self) -> str | None:
        return self.extra_prices().get("bundle")

    def package(self, product: str) -> dict[str, Any]:
        """A per-session offer from business.yaml "packages" (conv, conv_b1, concentrix, italy)."""
        return dict((self.raw.get("packages") or {}).get(product) or {})

    def session_price(self, product: str) -> str | None:
        """The price of one session of a per-session offer, or None when business.yaml leaves it empty."""
        return _fmt_price(self.package(product).get("price"))

    def price_of(self, product: str | None) -> str:
        if product in SESSION_PRODUCTS:
            return self.session_price(product) or PLACEHOLDER["a2_price"]
        if product == "bundle":
            return self.bundle_price or PLACEHOLDER["bundle_price"]
        price = self.a1_price if product == "a1" else self.a2_price
        return price or PLACEHOLDER["a1_price" if product == "a1" else "a2_price"]

    def delivery_of(self, product: str | None) -> str:
        products = self.raw["products"]
        a2 = products["a2"].get("delivery")
        value = (products["a1"].get("delivery") or a2) if product == "a1" else a2
        return value or PLACEHOLDER["a2_delivery"]

    @property
    def methods(self) -> list[PaymentMethod]:
        out = []
        for m in (self.raw.get("payment") or {}).get("methods") or []:
            name = str((m or {}).get("name") or "").strip()
            if name:
                details = (m or {}).get("details")
                out.append(PaymentMethod(name, str(details).strip() if details not in (None, "") else None))
        return out[:2]

    @property
    def ask_contact_first(self) -> bool:
        """5 Nov 2026: the name and WhatsApp number before the transfer details (payment.ask_contact_first)."""
        return bool((self.raw.get("payment") or {}).get("ask_contact_first", True))

    @property
    def method_1(self) -> str:
        methods = self.methods
        return methods[0].name if methods else PLACEHOLDER["method_1"]

    @property
    def method_2(self) -> str:
        methods = self.methods
        return methods[1].name if len(methods) > 1 else ""

    def method(self, index: int) -> PaymentMethod:
        """index is 1-based, matching the PAY_1 / PAY_2 buttons."""
        methods = self.methods
        if 1 <= index <= len(methods):
            return methods[index - 1]
        return PaymentMethod(self.method_1, None)

    def method_from_text(self, text: str) -> int | None:
        """Which payment method a typed message names, if any (1-based)."""
        t = normalize_text(text)
        hits = [i for i, m in enumerate(self.methods, 1) if normalize_text(m.name) in t]
        return hits[0] if len(hits) == 1 else None

    @property
    def hours(self) -> dict[str, str]:
        return self.raw.get("hours", {"timezone": "Africa/Cairo", "start": "10:00", "end": "22:00"})

    @property
    def always_open(self) -> bool:
        """2 Nov 2026: no team hours for customers. start/end only time the bot's own follow-ups."""
        return bool(self.hours.get("always_open"))

    @property
    def placement_test_url(self) -> str:
        return str((self.raw.get("links") or {}).get("placement_test_url") or "").strip()

    @property
    def placement_test_button(self) -> str:
        """The label on the test's link button. Meta cuts button labels at 20 characters."""
        return str((self.raw.get("links") or {}).get("placement_test_button") or "Parla Italiano test").strip()

    def values(self) -> dict[str, str]:
        products = self.raw["products"]
        sessions = self.raw.get("sessions") or {}
        offline = self.raw.get("offline") or {}
        links = self.raw.get("links") or {}
        extra = self.extra_prices()
        return {
            "a2_price": self.a2_price or PLACEHOLDER["a2_price"],
            "a1_price": self.a1_price or PLACEHOLDER["a1_price"],
            "a2_delivery": products["a2"].get("delivery") or PLACEHOLDER["a2_delivery"],
            "method_1": self.method_1,
            "method_2": self.method_2,
            "a1_includes": products["a1"].get("includes") or PLACEHOLDER["a1_includes"],
            "agent_name": self.raw.get("agent_name") or "",
            "hours_start": self.hours.get("start", "10:00"),
            "hours_end": self.hours.get("end", "22:00"),
            "bundle_price": extra.get("bundle") or PLACEHOLDER["bundle_price"],
            "private_price": extra.get("private_class") or "",
            "session_slot": str(sessions.get("slot") or "حصة كل أسبوع"),
            "session_length": str(sessions.get("length") or ""),
            "group_max": str(sessions.get("group_max") or ""),
            "offline_place": str(offline.get("place") or ""),
            "offline_price": _fmt_price(offline.get("price")) or extra.get("offline_class") or "",
            "offline_length": str(offline.get("length") or ""),
            "offline_includes": str(offline.get("includes") or ""),
            "test_url": self.placement_test_url or PLACEHOLDER["test_url"],
            "test_minutes": str(links.get("placement_test_minutes") or 20),
            # Per-session offers (1 Nov 2026). Empty when business.yaml has no price: the templates that use
            # them are only sent when the price is set.
            "conv_price": self.session_price("conv") or "",
            "b1_price": self.session_price("conv_b1") or "",
            "concentrix_price": self.session_price("concentrix") or "",
            "italy_price": self.session_price("italy") or "",
        }

    def extra_prices(self) -> dict[str, str]:
        """Other amounts the bot may say (bundle, offline class, speaking test...), from business.yaml."""
        out: dict[str, str] = {}
        for key, value in (self.raw.get("extra_prices") or {}).items():
            price = _fmt_price(value)
            if price and str(key) not in ("a1", "a2"):
                out[str(key)] = price
        for key in SESSION_PRODUCTS:  # the per-session offers are prices the bot may say too
            price = self.session_price(key)
            if price:
                out.setdefault(f"session_{key}", price)
        return out

    def session_prices(self) -> set[str]:
        """Prices that are per session: «100 جنيه للحصة» about A1/A2 conversation must not read as a wrong A1 price."""
        prices = {self.session_price(k) for k in SESSION_PRODUCTS} | {self.extra_prices().get("offline_class")}
        return {p for p in prices if p}

    def allowed_prices(self) -> set[str]:
        return {p for p in (self.a2_price, self.a1_price) if p} | set(self.extra_prices().values())

    def product_prices(self) -> dict[str, str | None]:
        return {"a2": self.a2_price, "a1": self.a1_price, **self.extra_prices()}

    @property
    def a1_has_audio(self) -> bool:
        includes = normalize_text(str(self.raw["products"]["a1"].get("includes") or ""))
        return any(w in includes for w in ("تسجيل", "صوت", "audio", "اوديو"))

    @property
    def a2_has_audio(self) -> bool:
        """1 Nov 2026: both books come with the Audio Books (Prof. Marco's voice) and 4 sessions."""
        includes = normalize_text(str(self.raw["products"]["a2"].get("includes") or ""))
        return any(w in includes for w in ("تسجيل", "صوت", "audio", "اوديو"))

    # ---- templates ----------------------------------------------------
    def text(self, key: str, **extra: str) -> str:
        node: Any = self.raw["templates"]
        for part in key.split("."):
            node = node[part]
        return fill(str(node), self.values() | extra).strip()

    def choice_close(self) -> str:
        return self.text("choice_close" if len(self.methods) > 1 else "choice_close_single")

    def payment_text(self, key: str, product: str | None, method_index: int) -> str:
        """payment_steps / followup_1_awaiting_payment, filled for one product and one method."""
        m = self.method(method_index)
        return self.text(key, price=self.price_of(product), method=m.name,
                         details=m.details or PLACEHOLDER["details"], delivery=self.delivery_of(product))

    def quick_replies(self, key: str) -> list[tuple[str, str]]:
        if key == "payment":
            buttons = [(m.name[:20], f"PAY_{i}") for i, m in enumerate(self.methods, 1)]
            extra = self.raw["quick_replies"].get("after_payment_methods") or []
            return buttons + [(str(t)[:20], str(p)) for t, p in extra]
        return [(str(t)[:20], str(p)) for t, p in self.raw["quick_replies"][key]]

    def sample_pages(self, product: str) -> list[str]:
        return [str(p) for p in (self.raw.get("sample_pages", {}).get(product, []) or []) if p]

    def sample_audio(self, product: str) -> list[str]:
        """The demo track(s) from the Audio Books for a1 or a2 (5 Nov 2026), sent after the sample pages."""
        return [str(p) for p in ((self.raw.get("sample_audio") or {}).get(product, []) or []) if p]

    # ---- prompt pieces -----------------------------------------------
    def playbook_text(self) -> str:
        return fill(self.playbook, self.values())

    def facts_block(self) -> str:
        facts = "\n".join(f"- {f}" for f in self.raw.get("facts", []))
        units = "\n".join(f"- الوحدة {k}: {v}" for k, v in self.raw.get("units", {}).items())
        v = self.values()
        methods = " أو ".join(m.name for m in self.methods) or v["method_1"]
        sessions = (f"SESSIONS: {v['session_slot']}، {v['session_length']}، مجموعة {v['group_max']} بحد أقصى.\n"
                    if v["session_length"] else "")
        offline = (f"OFFLINE CENTRE: {v['offline_place']}، الحصة {v['offline_length']} بـ{v['offline_price']} جنيه، "
                   f"شاملة {v['offline_includes']}. المواعيد بيبعتها حد من الفريق.\n" if v["offline_place"] else "")
        a2_includes = self.raw["products"]["a2"].get("includes") or v["a1_includes"]
        per_session = []
        for key, label in (("conv", "CONVERSATION A1/A2 (product=conv)"),
                           ("conv_b1", "CONVERSATION B1 (product=conv_b1)"),
                           ("concentrix", "CONCENTRIX INTERVIEW (product=concentrix)"),
                           ("italy", "LIVING IN ITALY, NO BASICS (product=italy)")):
            pkg = self.package(key)
            if not pkg:
                continue
            price = self.session_price(key)
            said = f"{price} جنيه للحصة" if price else "السعر بيقوله حد من الفريق (مش متحدد هنا، متقولش رقم)"
            per_session.append(f"{label}: {pkg.get('about') or ''} {said}. {pkg.get('where') or ''}".strip())
        per_session_block = ("PER-SESSION OFFERS (no book; sessions booked one by one; the team sets the times):\n"
                             + "\n".join(per_session) + "\n") if per_session else ""
        return (
            f"PRODUCT A1 (للمبتدئين، ودي بداية معظم الناس): {self.raw['products']['a1']['name']}. "
            f"السعر {v['a1_price']} جنيه للمستوى كله، بيتدفع مرة واحدة. بيشمل: {v['a1_includes']}.\n"
            f"PRODUCT A2 (للي خلص A1): {self.raw['products']['a2']['name']}. السعر {v['a2_price']} جنيه للمستوى كله. "
            f"بيشمل: {a2_includes}. الكتاب والـ Audio Books على واتساب بعد الدفع، خلال {v['a2_delivery']}.\n"
            f"BUNDLE (product=bundle): الكتابين A1 وA2 مع 8 حصص بـ{v['bundle_price']} جنيه.\n"
            f"{per_session_block}"
            f"{sessions}{offline}"
            f"PAYMENT METHODS: {methods} (التفاصيل بيبعتها الكود، مش إنت).\n"
            f"FACTS (you may only use these):\n{facts}\n"
            f"UNITS:\n{units}"
        )

    def pick_examples(self, cell: str | None, latest: str, limit: int = 2) -> list[Example]:
        chosen: list[Example] = []
        text = normalize_text(latest)
        for ex in self.examples:  # keyword match on the latest message first
            if any(normalize_text(t) in text for t in ex.triggers) and ex not in chosen:
                chosen.append(ex)
                break
        if cell:
            for ex in self.examples:
                if cell in ex.cells and ex not in chosen:
                    chosen.append(ex)
                    break
        for fallback_id in ("rp1_finished_a1_stuck", "rp7_pay_later"):
            if len(chosen) >= limit:
                break
            ex = next((e for e in self.examples if e.id == fallback_id), None)
            if ex and ex not in chosen:
                chosen.append(ex)
        return chosen[:limit]

    # ---- readiness ----------------------------------------------------
    def problems(self) -> list[str]:
        """Blanks that stop LIVE_MODE: the bot would otherwise send a placeholder to a customer."""
        out = []
        if not self.a2_price:
            out.append("products.a2.price is empty")
        if not self.raw["products"]["a2"].get("delivery"):
            out.append("products.a2.delivery is empty")
        if not self.a1_price:
            out.append("products.a1.price is empty (beginners can't be offered A1)")
        if not self.methods:
            out.append("payment.methods is empty")
        for i, m in enumerate(self.methods, 1):
            if not m.details:
                out.append(f"payment.methods[{i}] ({m.name}) has no details")
        return out

    def warnings(self) -> list[str]:
        """Gaps the bot can live with, at a cost."""
        out = []
        if not self.sample_pages("a2"):
            out.append("sample_pages.a2 is empty: every 'send pages' tap becomes a hand-over to a person")
        if not self.sample_pages("a1"):
            out.append("sample_pages.a1 is empty: beginners who ask for A1 pages are handed to a person")
        if not self.raw["products"]["a1"].get("includes"):
            out.append("products.a1.includes is empty: the AI can't say what A1 contains")
        if not self.placement_test_url:
            out.append("links.placement_test_url is empty: 'درست شوية' and 'اختبار' go to a person")
        if len(self.placement_test_button) > 20:
            out.append(f"links.placement_test_button has {len(self.placement_test_button)} characters: Meta shows "
                       f"only 20, so customers see '{self.placement_test_button[:20]}'")
        if not self.bundle_price:
            out.append("extra_prices.bundle is empty: 'الكتابين' can't be quoted")
        for product in ("a1", "a2"):
            for page in self.sample_pages(product):
                if not page.startswith("http") and not Path(page).exists():
                    out.append(f"sample page not found: {page} (check the exact file name)")
            if not self.sample_audio(product):
                out.append(f"sample_audio.{product} is empty: the {product.upper()} demo goes out without the audio")
            for track in self.sample_audio(product):
                if not track.startswith("http") and not Path(track).exists():
                    out.append(f"sample audio not found: {track} (check the exact file name)")
        return out


def load_business(knowledge_dir: str | Path) -> Business:
    base = Path(knowledge_dir)
    raw = yaml.safe_load((base / "business.yaml").read_text(encoding="utf-8"))
    playbook = (base / "playbook.md").read_text(encoding="utf-8")
    examples_raw = yaml.safe_load((base / "examples.yaml").read_text(encoding="utf-8")) or {}
    examples = [
        Example(
            id=e["id"],
            cells=list(e.get("cells") or []),
            triggers=list(e.get("triggers") or []),
            turns=list(e.get("turns") or []),
        )
        for e in examples_raw.get("examples", [])
    ]
    return Business(raw=raw, playbook=playbook, examples=examples)
