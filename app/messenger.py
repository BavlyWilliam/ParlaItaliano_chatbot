"""Talking to Meta: the Send API, private replies to comments, and webhook signature checks."""
from __future__ import annotations

import hashlib
import hmac
import logging
from dataclasses import dataclass, field
from pathlib import Path

import httpx

log = logging.getLogger("parla.messenger")

# Sent as message metadata; Meta returns it in the echo, so the bot can tell its own messages from a person's.
BOT_TAG = "parla-bot"


class GraphError(Exception):
    """A failed Graph API call. The message never contains the access token."""


def verify_signature(app_secret: str, body: bytes, header: str | None) -> bool:
    """Meta signs every webhook POST with HMAC-SHA256 of the raw body, using the app secret."""
    if not app_secret:
        return True  # signature checks disabled (local testing only)
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.split("=", 1)[1])


@dataclass
class Sent:
    psid: str
    kind: str
    text: str = ""
    quick_replies: list[tuple[str, str]] = field(default_factory=list)
    messaging_type: str = "RESPONSE"
    url: str = ""    # kind "link": where the button opens
    title: str = ""  # kind "link": the button's label (Meta allows 20 characters)


class Messenger:
    """Live client for the Messenger Send API."""

    def __init__(self, page_id: str, token: str, graph_version: str, client: httpx.AsyncClient):
        self.page_id = page_id or "me"
        self.token = token
        self.base = f"https://graph.facebook.com/{graph_version}"
        self.client = client
        self._attachment_ids: dict[str, str] = {}
        self._labels: dict[str, str] = {}

    async def _post(self, path: str, payload: dict) -> dict:
        r = await self.client.post(
            f"{self.base}/{path}", params={"access_token": self.token}, json=payload, timeout=20
        )
        if r.status_code >= 400:
            # Never let the request URL (it carries the token) reach the logs or an exception message.
            raise GraphError(f"Graph API {path.split('/')[-1]} failed: {r.status_code} {r.text[:300]}")
        return r.json()

    async def send_text(self, psid: str, text: str, quick_replies: list[tuple[str, str]] | None = None,
                        messaging_type: str = "RESPONSE") -> None:
        """messaging_type: RESPONSE when answering the customer, UPDATE for a follow-up the bot starts."""
        message: dict = {"text": text, "metadata": BOT_TAG}
        if quick_replies:
            message["quick_replies"] = [
                {"content_type": "text", "title": title[:20], "payload": payload} for title, payload in quick_replies
            ]
        await self._post(
            f"{self.page_id}/messages",
            {"recipient": {"id": psid}, "messaging_type": messaging_type, "message": message},
        )

    async def send_link(self, psid: str, text: str, title: str, url: str,
                        messaging_type: str = "RESPONSE") -> None:
        """A message with one named button that opens a web page, so the customer never sees a long URL."""
        message = {
            "attachment": {"type": "template", "payload": {
                "template_type": "button", "text": text[:640],
                "buttons": [{"type": "web_url", "url": url, "title": title[:20]}],
            }},
            "metadata": BOT_TAG,
        }
        await self._post(
            f"{self.page_id}/messages",
            {"recipient": {"id": psid}, "messaging_type": messaging_type, "message": message},
        )

    async def send_image(self, psid: str, source: str) -> None:
        if source.startswith("http"):
            attachment = {"type": "image", "payload": {"url": source, "is_reusable": True}}
        else:
            attachment = {"type": "image", "payload": {"attachment_id": await self._upload(source)}}
        await self._post(
            f"{self.page_id}/messages",
            {"recipient": {"id": psid}, "messaging_type": "RESPONSE",
             "message": {"attachment": attachment, "metadata": BOT_TAG}},
        )

    async def _upload(self, path: str) -> str:
        if path in self._attachment_ids:
            return self._attachment_ids[path]
        data = Path(path).read_bytes()
        r = await self.client.post(
            f"{self.base}/me/message_attachments",
            params={"access_token": self.token},
            data={"message": '{"attachment":{"type":"image","payload":{"is_reusable":true}}}'},
            files={"filedata": (Path(path).name, data, "image/png" if path.endswith(".png") else "image/jpeg")},
            timeout=60,
        )
        if r.status_code >= 400:
            raise GraphError(f"Graph API image upload failed: {r.status_code} {r.text[:300]}")
        attachment_id = r.json()["attachment_id"]
        self._attachment_ids[path] = attachment_id
        return attachment_id

    async def typing(self, psid: str) -> None:
        try:
            await self._post(f"{self.page_id}/messages", {"recipient": {"id": psid}, "sender_action": "typing_on"})
        except Exception:  # typing indicators are cosmetic
            pass

    async def private_reply(self, comment_id: str, text: str) -> dict:
        """One message to a commenter (within 7 days of the comment). Returns Meta's answer, incl. recipient_id."""
        return await self._post(
            f"{self.page_id}/messages",
            {"recipient": {"comment_id": comment_id}, "message": {"text": text, "metadata": BOT_TAG}},
        )

    async def add_label(self, psid: str, name: str) -> None:
        """Puts a Page label (e.g. C3, Qualified, Price sent) on this person. Creates the label once if needed."""
        if name not in self._labels:
            r = await self.client.get(
                f"{self.base}/{self.page_id}/custom_labels",
                params={"fields": "page_label_name", "limit": 100, "access_token": self.token}, timeout=20,
            )
            if r.status_code >= 400:
                raise GraphError(f"Graph API custom_labels failed: {r.status_code} {r.text[:300]}")
            for item in r.json().get("data", []):
                self._labels[item.get("page_label_name", "")] = item["id"]
            if name not in self._labels:
                created = await self._post(f"{self.page_id}/custom_labels", {"page_label_name": name})
                self._labels[name] = created["id"]
        await self._post(f"{self._labels[name]}/label", {"user": psid})

    async def comment_reply(self, comment_id: str, text: str) -> None:
        r = await self.client.post(
            f"{self.base}/{comment_id}/comments", params={"access_token": self.token}, data={"message": text}, timeout=20
        )
        if r.status_code >= 400:
            log.error("Public comment reply failed: %s %s", r.status_code, r.text[:300])


class DryRunMessenger:
    """Records what would be sent. Used for local chats, tests and evaluations."""

    def __init__(self, echo: bool = False):
        self.sent: list[Sent] = []
        self.labels: list[tuple[str, str]] = []
        self.echo = echo

    def _show(self, item: Sent) -> None:
        self.sent.append(item)
        if self.echo:
            if item.kind == "image":
                print(f"  [صورة: {item.text}]")
            elif item.kind == "link":
                print(f"\nBOT: {item.text}\n     [زرار: {item.title}] -> {item.url}")
            else:
                print(f"\nBOT: {item.text}")
                for i, (title, _) in enumerate(item.quick_replies, 1):
                    print(f"     ({i}) {title}")

    async def send_text(self, psid: str, text: str, quick_replies: list[tuple[str, str]] | None = None,
                        messaging_type: str = "RESPONSE") -> None:
        self._show(Sent(psid, "text", text, list(quick_replies or []), messaging_type))

    async def send_link(self, psid: str, text: str, title: str, url: str,
                        messaging_type: str = "RESPONSE") -> None:
        self._show(Sent(psid, "link", text, [], messaging_type, url=url, title=title[:20]))

    async def send_image(self, psid: str, source: str) -> None:
        self._show(Sent(psid, "image", source))

    async def typing(self, psid: str) -> None:
        return None

    async def private_reply(self, comment_id: str, text: str) -> dict:
        self._show(Sent(comment_id, "private_reply", text))
        return {"recipient_id": f"commenter-{comment_id}"}

    async def comment_reply(self, comment_id: str, text: str) -> None:
        self._show(Sent(comment_id, "comment_reply", text))

    async def add_label(self, psid: str, name: str) -> None:
        self.labels.append((psid, name))
