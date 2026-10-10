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


class DailyBudget:
    """Counts calls per Cairo calendar day, so a free tier's daily cap is never hit by surprise."""

    def __init__(self, rpd: int, tz: str = "Africa/Cairo"):
        self.rpd = max(1, rpd)
        self.tz = ZoneInfo(tz)
        self.day = ""
        self.count = 0

    def try_take(self) -> bool:
        today = datetime.now(self.tz).strftime("%Y-%m-%d")
        if today != self.day:
            self.day, self.count = today, 0
        if self.count >= self.rpd:
            return False
        self.count += 1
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
        reply = {"reply": "تمام. إيه أكتر حاجة حابب تتأكد منها قبل ما تبدأ؟", "stage": "matching", "action": "none"}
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


def build_router(provider_configs: list[ProviderConfig], client: httpx.AsyncClient) -> LLMRouter:
    providers = []
    for cfg in provider_configs:
        providers.append(MockProvider(cfg) if cfg.name == "mock" else OpenAICompatProvider(cfg, client))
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
