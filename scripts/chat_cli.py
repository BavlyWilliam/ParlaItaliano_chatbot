"""Chat with the bot in your terminal, without Meta. Uses the model settings from your .env.

    python -m scripts.chat_cli                 # uses LLM_PROVIDERS from .env
    python -m scripts.chat_cli --mock          # no API key needed; canned AI replies

Type a message, or the number of a button the bot showed. Commands:
    /image   pretend you sent a payment screenshot
    /voice   pretend you sent a voice note
    /later 3 jump 3 hours ahead and run the follow-ups
    /state   show what the bot has recorded about this chat
    /reset   start a new customer
    /quit
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402

from app.config import ProviderConfig, load_settings  # noqa: E402
from app.main import build_bot  # noqa: E402
from app.messenger import DryRunMessenger  # noqa: E402
from app.store import Store  # noqa: E402


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mock", action="store_true", help="use the offline mock model")
    parser.add_argument("--first", default="عايز أعرف سعر كتاب A2 – C1", help="the customer's first message")
    parser.add_argument("--real-hours", action="store_true",
                        help="use the team hours from business.yaml (default: always open, so you can test at night)")
    args = parser.parse_args()

    settings = load_settings()
    settings.live_mode = False
    if args.mock:
        settings.providers = [ProviderConfig("mock", "", "mock", "mock", 1000, 10**6)]
    messenger = DryRunMessenger(echo=True)
    async with httpx.AsyncClient() as client:
        bot = build_bot(settings, client, store=Store(":memory:"), messenger=messenger)
        problems = bot.biz.problems()
        if problems:
            print("Note: blanks in business.yaml show as [brackets]:", "; ".join(problems))
        for product in ("a2", "a1"):
            if not bot.biz.sample_pages(product):
                bot.biz.raw.setdefault("sample_pages", {})[product] = ["(sample page 1)", "(sample page 2)"]
                print(f"Note: no {product.upper()} sample pages yet; the chat shows stand-ins.")
        if not args.real_hours:
            bot.biz.raw["hours"] = {**bot.biz.hours, "start": "00:00", "end": "23:59"}
        psid = f"cli-{uuid.uuid4().hex[:6]}"
        clock = time.time()
        print(f"\nYOU: {args.first}")
        await bot.on_customer_message(psid, args.first, None, [])
        while True:
            try:
                line = input("\nYOU: ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not line:
                continue
            if line == "/quit":
                break
            if line == "/reset":
                psid = f"cli-{uuid.uuid4().hex[:6]}"
                print("(new customer)")
                continue
            if line == "/state":
                print(bot.store.get(psid))
                continue
            if line == "/image":
                await bot.on_customer_message(psid, "", None, [{"type": "image", "payload": {"url": "x"}}])
                continue
            if line == "/voice":
                await bot.on_customer_message(psid, "", None, [{"type": "audio", "payload": {"url": "x"}}])
                continue
            if line.startswith("/later"):
                hours = float(line.split()[1]) if len(line.split()) > 1 else 3
                clock += hours * 3600
                sent = await bot.run_followups(now=clock)
                print(f"(+{hours:g}h, follow-ups sent: {sent})")
                continue
            payload = None
            last_buttons = next((m.quick_replies for m in reversed(messenger.sent) if m.kind == "text"), [])
            if line.isdigit() and 1 <= int(line) <= len(last_buttons):
                title, payload = last_buttons[int(line) - 1]
                print(f"(tapped: {title})")
                line = title
            await bot.on_customer_message(psid, line, payload, [])


if __name__ == "__main__":
    asyncio.run(main())
