"""Shared test fixtures: a bot wired to the offline mock model, an in-memory store and a recording messenger."""
from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

import httpx
import pytest
import yaml

from app.config import ProviderConfig, Settings
from app.main import build_bot
from app.messenger import DryRunMessenger
from app.store import Store

ROOT = Path(__file__).resolve().parent.parent
TEST_PRICE = 999  # obviously fake; tests only


@pytest.fixture()
def knowledge_dir(tmp_path: Path) -> Path:
    dest = tmp_path / "knowledge"
    shutil.copytree(ROOT / "knowledge", dest)
    data = yaml.safe_load((dest / "business.yaml").read_text(encoding="utf-8"))
    data["products"]["a2"]["price"] = TEST_PRICE
    data["products"]["a2"]["delivery"] = "ساعة"
    data["products"]["a1"]["price"] = 111
    data["products"]["a1"]["includes"] = "PDF وتسجيلات صوتية"
    data["payment"]["methods"] = [
        {"name": "إنستاباي", "details": "حساب الاختبار 1"},
        {"name": "محفظة", "details": "حساب الاختبار 2"},
    ]
    data["sample_pages"] = {"a2": ["https://example.test/a2-1.png", "https://example.test/a2-2.png"],
                            "a1": ["https://example.test/a1-1.png"]}
    data["sample_audio"] = {"a2": ["https://example.test/a2.mp3"], "a1": ["https://example.test/a1.mp3"]}
    data["hours"] = {"timezone": "Africa/Cairo", "start": "00:00", "end": "23:59"}
    # The tests written before 5 Nov 2026 describe the payment details right after the method; the name and WhatsApp
    # number first (the default) is tested in tests/test_contact_and_callback_2026_11_05.py.
    data["payment"]["ask_contact_first"] = False
    (dest / "business.yaml").write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return dest


@pytest.fixture()
def settings(knowledge_dir: Path) -> Settings:
    return Settings(
        knowledge_dir=str(knowledge_dir),
        db_path=":memory:",
        app_id="111",
        page_id="999000",
        providers=[ProviderConfig("mock", "", "mock", "mock", 1000, 10**6)],
        # The tests written before 24 Oct 2026 describe the price-card opener, which stays available as
        # OPENER_STYLE=price. The default rapport-first flow is tested in tests/test_discovery_2026_10_24.py.
        opener_style="price",
    )


@pytest.fixture()
def bot(settings: Settings):
    client = httpx.AsyncClient()
    messenger = DryRunMessenger(echo=False)
    b = build_bot(settings, client, store=Store(":memory:"), messenger=messenger)
    yield b
    asyncio.run(client.aclose())


def run(coro):
    return asyncio.run(coro)


def edit_business(knowledge_dir: Path, change) -> None:
    """Apply change(data) to the test copy of business.yaml."""
    path = knowledge_dir / "business.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")


def make_bot(settings: Settings):
    """A bot for tests that need non-default settings. Close it with close_bot()."""
    client = httpx.AsyncClient()
    return build_bot(settings, client, store=Store(":memory:"), messenger=DryRunMessenger(echo=False)), client


def close_bot(client: httpx.AsyncClient) -> None:
    asyncio.run(client.aclose())


def texts(bot) -> list[str]:
    return [m.text for m in bot.messenger.sent if m.kind == "text"]
