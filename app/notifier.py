"""Tells a person when a chat needs them. Telegram is optional; everything is also logged."""
from __future__ import annotations

import logging

import httpx

log = logging.getLogger("parla.notifier")


class Notifier:
    def __init__(self, bot_token: str, chat_id: str, client: httpx.AsyncClient | None):
        self.bot_token = bot_token
        self.chat_id = chat_id
        self.client = client
        self.sent: list[str] = []

    async def alert(self, text: str) -> None:
        self.sent.append(text)
        log.warning("ALERT: %s", text)
        if not (self.bot_token and self.chat_id and self.client):
            return
        try:
            await self.client.post(
                f"https://api.telegram.org/bot{self.bot_token}/sendMessage",
                json={"chat_id": self.chat_id, "text": text},
                timeout=10,
            )
        except httpx.HTTPError as exc:  # an alert failure must never break a sale
            log.error("Telegram alert failed: %s", type(exc).__name__)  # the URL holds the bot token
