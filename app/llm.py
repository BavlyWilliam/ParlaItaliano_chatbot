"""Model access: one OpenAI-compatible client for every provider, with rate limits and fallback.

Gemini, Groq, OpenRouter, DeepSeek and a local Ollama all speak the OpenAI chat-completions
format, so one class covers them. The router tries providers in order and skips any that is
rate-limited, cooling down after an error, or out of its daily budget.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections import deque
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

from .config import ProviderConfig

log = logging.getLogger("parla.llm")


class LLMError(Exception):
    pass


class RateLimited(LLMError):
    def __init__(self, retry_after: float = 60.0):
        super().__init__(f"rate limited, retry after {retry_after:.0f}s")
        self.retry_after = retry_after


class MinuteWindow:
    """At most `rpm` calls in any rolling 60 seconds."""

    def __init__(self, rpm: int):
        self.rpm = max(1, rpm)
        self.calls: deque[float] = deque()

    def try_take(self) -> bool:
        now = time.monotonic()
        while self.calls and now - self.calls[0] > 60:
            self.calls.popleft()
        if len(self.calls) >= self.rpm:
            return False
        self.calls.append(now)
        return True

    def wait_seconds(self) -> float:
        """How long until a call fits in the window again (0 = now)."""
        now = time.monotonic()
        while self.calls and now - self.calls[0] > 60:
            self.calls.popleft()
        return 0.0 if len(self.calls) < self.rpm else max(0.0, 60 - (now - self.calls[0]))


class DailyBudget:
    """Counts calls per Cairo calendar day, so a free tier's daily cap is never hit by surprise.

    With a store (anything with kv_get/kv_set), the count lives in the database: it survives restarts and is
    shared by the live bot and the playground, which use the same API key and so the same daily quota."""

    def __init__(self, rpd: int, tz: str = "Africa/Cairo", store=None, name: str = ""):
        self.rpd = max(1, rpd)
        self.tz = ZoneInfo(tz)
        self.store = store
        self.key = f"llm_calls:{name}"
        self.day = ""
        self.count = 0

    def _today(self) -> str:
        return datetime.now(self.tz).strftime("%Y-%m-%d")

    def used(self) -> int:
        today = self._today()
        if self.store is not None:
            day, _, n = (self.store.kv_get(self.key) or "").partition("|")
            return int(n) if day == today and n.isdigit() else 0
        return self.count if self.day == today else 0

    def try_take(self) -> bool:
        today, count = self._today(), self.used()
        if count >= self.rpd:
            return False
        if self.store is not None:
            self.store.kv_set(self.key, f"{today}|{count + 1}")
        else:
            self.day, self.count = today, count + 1
        return True


class OpenAICompatProvider:
    def __init__(self, cfg: ProviderConfig, client: httpx.AsyncClient):
        self.cfg = cfg
        self.client = client
        self.window = MinuteWindow(cfg.rpm)
        self.budget = DailyBudget(cfg.rpd)
        self.cooling_until = 0.0

    @property
    def name(self) -> str:
        return self.cfg.name

    def available(self) -> bool:
        return time.monotonic() >= self.cooling_until

    async def complete(self, messages: list[dict], temperature: float, max_tokens: int) -> str:
        url = self.cfg.base_url.rstrip("/") + "/chat/completions"
        payload: dict = {
            "model": self.cfg.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        optional: dict = {}
        if self.cfg.json_mode:
            optional["response_format"] = {"type": "json_object"}
        if self.cfg.reasoning_effort:
            optional["reasoning_effort"] = self.cfg.reasoning_effort
        r = await self._post(url, payload | optional)
        if r.status_code == 400 and optional:
            # Not every provider or model accepts JSON mode or reasoning_effort. Retry once without them and,
            # if that works, stop sending them. The prompt still asks for JSON, and the parser tolerates chatter.
            plain = await self._post(url, payload)
            if plain.status_code < 400:
                log.warning("%s rejected %s; continuing without them: %s", self.name, sorted(optional), r.text[:200])
                self.cfg.json_mode, self.cfg.reasoning_effort = False, None
            r = plain
        if r.status_code == 429:
            retry = r.headers.get("retry-after")
            raise RateLimited(float(retry) if retry and retry.replace(".", "", 1).isdigit() else 60.0)
        if r.status_code >= 400:
            raise LLMError(f"{self.name}: HTTP {r.status_code} {r.text[:300]}")
        try:
            data = r.json()
            return data["choices"][0]["message"].get("content") or ""
        except (ValueError, KeyError, IndexError) as exc:
            raise LLMError(f"{self.name}: unexpected response {r.text[:300]}") from exc

    async def _post(self, url: str, payload: dict) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self.cfg.api_key}", "Content-Type": "application/json"}
        try:
            return await self.client.post(url, json=payload, headers=headers, timeout=self.cfg.timeout)
        except httpx.HTTPError as exc:
            raise LLMError(f"{self.name}: network error {exc!r}") from exc


MOCK_QUESTIONS = (
    "إيه أكتر حاجة حابب تتأكد منها قبل ما تبدأ؟",
    "فيه حاجة تانية حابب تعرفها عن الحصص؟",
    "تحب أوضحلك نقطة معينة في الكتاب؟",
    "إيه اللي ممكن يخليك تبدأ الأسبوع ده؟",
)


class MockProvider:
    """Offline stand-in for tests and dry runs. Answers with a short, rule-following reply."""

    def __init__(self, cfg: ProviderConfig | None = None):
        self.cfg = cfg or ProviderConfig(name="mock", base_url="", api_key="mock", model="mock", rpm=1000, rpd=10**6)
        self.window = MinuteWindow(self.cfg.rpm)
        self.budget = DailyBudget(self.cfg.rpd)
        self.cooling_until = 0.0
        self.calls: list[list[dict]] = []

    @property
    def name(self) -> str:
        return "mock"

    def available(self) -> bool:
        return True

    async def complete(self, messages: list[dict], temperature: float, max_tokens: int) -> str:
        self.calls.append(messages)
        last = messages[-1]["content"] if messages else ""
        # Different questions turn by turn, like a real model: the bot refuses to ask one question twice a day.
        question = MOCK_QUESTIONS[(len(self.calls) - 1) % len(MOCK_QUESTIONS)]
        reply = {"reply": f"تمام. {question}", "stage": "matching", "action": "none"}
        if any(w in last for w in ("غالي", "خصم")):
            reply = {"reply": "غالي؟", "stage": "closing", "action": "none"}
        elif any(w in last for w in ("إنسان", "حد من الفريق", "عايز أكلم حد")):
            reply = {"reply": "حاضر.", "stage": "human", "action": "handoff_human"}
        elif any(w in last for w in ("ادفع", "أدفع", "هدفع", "موافق")):
            reply = {"reply": "تمام.", "stage": "awaiting_payment", "action": "send_payment_steps"}
        return json.dumps(reply, ensure_ascii=False)


class LLMRouter:
    def __init__(self, providers: list):
        if not providers:
            raise ValueError("at least one provider is required")
        self.providers = providers

    def usage(self) -> dict[str, dict[str, int]]:
        """Today's AI calls per provider against its daily budget."""
        return {p.name: {"used": p.budget.used(), "limit": p.budget.rpd} for p in self.providers}

    def seconds_until_available(self) -> float | None:
        """The shortest wait before some provider can take a call: its minute window or its cool-down after an
        error. None when every provider has used its daily budget (waiting won't help until midnight)."""
        now = time.monotonic()
        waits = [max(p.window.wait_seconds(), p.cooling_until - now, 0.0)
                 for p in self.providers if p.budget.used() < p.budget.rpd]
        return min(waits) if waits else None

    def share_used(self) -> float:
        used = sum(p.budget.used() for p in self.providers)
        return used / max(1, sum(p.budget.rpd for p in self.providers))

    async def complete(self, messages: list[dict], temperature: float = 0.4, max_tokens: int = 600) -> tuple[str, str]:
        errors: list[str] = []
        for p in self.providers:
            if not p.available():
                errors.append(f"{p.name}: cooling down")
                continue
            if not p.window.try_take():
                errors.append(f"{p.name}: minute limit reached")
                continue
            if not p.budget.try_take():
                errors.append(f"{p.name}: daily budget used")
                continue
            try:
                text = await p.complete(messages, temperature, max_tokens)
                return text, p.name
            except RateLimited as exc:
                p.cooling_until = time.monotonic() + exc.retry_after
                errors.append(f"{p.name}: {exc}")
            except LLMError as exc:
                p.cooling_until = time.monotonic() + 30
                errors.append(str(exc))
            except asyncio.TimeoutError:
                p.cooling_until = time.monotonic() + 30
                errors.append(f"{p.name}: timeout")
        raise LLMError("; ".join(errors) or "no provider available")


def build_router(provider_configs: list[ProviderConfig], client: httpx.AsyncClient,
                 counter_store=None) -> LLMRouter:
    """counter_store: keep the daily call counts in the database (see DailyBudget)."""
    providers = []
    for cfg in provider_configs:
        p = MockProvider(cfg) if cfg.name == "mock" else OpenAICompatProvider(cfg, client)
        if counter_store is not None:
            p.budget = DailyBudget(cfg.rpd, store=counter_store, name=cfg.name)
        providers.append(p)
    return LLMRouter(providers)


THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_DECODER = json.JSONDecoder()


def parse_json_reply(text: str) -> dict:
    """Pull the reply object out of a model answer; tolerate code fences, thinking blocks and chatter."""
    text = THINK_RE.sub("", text or "").strip()
    if text.startswith("```"):
        text = text.strip("`").strip()
        if text.lower().startswith("json"):
            text = text[4:]
    first: dict | None = None
    for i, ch in enumerate(text):
        if ch != "{":
            continue
        try:
            obj, _ = _DECODER.raw_decode(text[i:])
        except ValueError:
            continue
        if isinstance(obj, dict):
            if "reply" in obj or "action" in obj:
                return obj
            first = first or obj
    if first is not None:
        return first
    return {"reply": text, "action": "none"} if text and "{" not in text else {}
