"""Talking to Meta: the Send API, private replies to comments, and webhook signature checks."""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

import httpx

log = logging.getLogger("parla.messenger")

# Sent as message metadata; Meta returns it in the echo, so the bot can tell its own messages from a person's.
BOT_TAG = "parla-bot"

# Send errors that won't go away by trying again: outside Meta's 24-hour window (10 / 2018278), the person isn't
# available or blocked the Page (551, 1545041), no such user (2018001).
PERMANENT_CODES = {10, 551}
PERMANENT_SUBCODES = {2018278, 2018001, 1545041, 2534022}


class GraphError(Exception):
    """A failed Graph API call. The message never contains the access token."""

    def __init__(self, message: str, status: int = 0, code: int | None = None, subcode: int | None = None):
        super().__init__(message)
        self.status, self.code, self.subcode = status, code, subcode

    @classmethod
    def from_response(cls, what: str, r: httpx.Response) -> GraphError:
        code = subcode = None
        try:
            err = (r.json() or {}).get("error") or {}
            code, subcode = err.get("code"), err.get("error_subcode")
        except (ValueError, AttributeError):
            pass
        return cls(f"Graph API {what} failed: {r.status_code} {r.text[:300]}", r.status_code, code, subcode)


PERMANENT_TEXT = re.compile(r"\(#(?:10|551)\)|\b(?:2018278|2018001|1545041|2534022)\b")


def is_permanent(exc: BaseException) -> bool:
    """True when sending to this person can't work later either. Network drops and Meta hiccups are temporary."""
    if isinstance(exc, GraphError) and (exc.code in PERMANENT_CODES or exc.subcode in PERMANENT_SUBCODES):
        return True
    return bool(PERMANENT_TEXT.search(str(exc)))  # Meta's own wording, e.g. "(#551) This person isn't available"


@dataclass
class ThreadMessage:
    """One message of an inbox conversation, read back from the Conversations API."""
    mid: str
    ts: float
    from_page: bool
    text: str = ""
    kinds: list[str] = field(default_factory=list)  # attachment kinds when there is no text: image, audio, video, file


@dataclass
class Thread:
    psid: str
    channel: str  # fb | ig
    messages: list[ThreadMessage]  # oldest first


def graph_time(value: str | None) -> float:
    """Meta's "2026-10-24T04:13:52+0000" as a Unix time (0 if missing)."""
    try:
        return datetime.strptime(value or "", "%Y-%m-%dT%H:%M:%S%z").timestamp()
    except ValueError:
        return 0.0


def _kind(mime: str) -> str:
    head = (mime or "").split("/", 1)[0]
    return head if head in {"image", "audio", "video"} else "file"


MIME_BY_SUFFIX = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
                  ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".ogg": "audio/ogg",
                  ".wav": "audio/wav"}


def _mime(path: str) -> str:
    """The content type Meta's upload needs, from the file's extension."""
    return MIME_BY_SUFFIX.get(Path(path).suffix.lower(), "application/octet-stream")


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
    channel: str = "fb"  # fb (Messenger) or ig (Instagram Direct)


class ChannelMixin:
    """Instagram Direct messages arrive through the same Page and the same Send API as Messenger, with a few
    differences: no button template, no Page labels, no uploaded attachment ids, and (to be safe) no metadata.
    The bot tells the client which channel a person is on; everything else stays the same."""

    channel_of: Callable[[str], str] = staticmethod(lambda psid: "fb")

    def _init_channels(self) -> None:
        self._own_mids: deque[str] = deque(maxlen=1000)

    def is_ig(self, psid: str) -> bool:
        return self.channel_of(psid) == "ig"

    def is_own(self, mid: str | None) -> bool:
        """True for a message id this bot sent (Instagram echoes may not carry our app id or metadata)."""
        return bool(mid) and mid in self._own_mids

    def _remember(self, result: dict | None) -> None:
        mid = (result or {}).get("message_id")
        if mid:
            self._own_mids.append(mid)


class Messenger(ChannelMixin):
    """Live client for the Messenger Send API (Messenger and Instagram Direct)."""

    def __init__(self, page_id: str, token: str, graph_version: str, client: httpx.AsyncClient):
        self.page_id = page_id or "me"
        self.token = token
        self.base = f"https://graph.facebook.com/{graph_version}"
        self.client = client
        self._attachment_ids: dict[str, str] = {}
        self._labels: dict[str, str] = {}
        self.ig_account_id = ""  # META_IG_ACCOUNT_ID, or learned from the Page the first time Instagram is read
        self.ig_username = ""
        self.last_read: dict[str, dict] = {}  # channel -> what the last inbox read got from Meta (for /health)
        self._init_channels()

    async def _post(self, path: str, payload: dict) -> dict:
        r = await self.client.post(
            f"{self.base}/{path}", params={"access_token": self.token}, json=payload, timeout=20
        )
        if r.status_code >= 400:
            # Never let the request URL (it carries the token) reach the logs or an exception message.
            raise GraphError.from_response(path.split("/")[-1], r)
        return r.json()

    async def _get(self, url: str, params: dict | None, what: str) -> dict:
        r = await self.client.get(url, params=params, timeout=30)
        if r.status_code >= 400:
            raise GraphError.from_response(what, r)
        return r.json()

    async def _ig_identity(self) -> tuple[str, str]:
        """The Instagram account's id and username, so its own messages are never taken for a customer's."""
        if not self.ig_username:
            try:
                data = await self._get(f"{self.base}/{self.page_id}", {
                    "fields": "instagram_business_account{id,username}", "access_token": self.token}, "page")
                account = data.get("instagram_business_account") or {}
                self.ig_account_id = self.ig_account_id or str(account.get("id") or "")
                self.ig_username = str(account.get("username") or "")
            except GraphError:
                if not self.ig_account_id:
                    raise
        if not self.ig_account_id:
            raise GraphError("no Instagram account is connected to this Page (set META_IG_ACCOUNT_ID)")
        return self.ig_account_id, self.ig_username

    async def recent_threads(self, channel: str, since: float, max_pages: int = 4) -> list[Thread]:
        """Inbox conversations updated after `since`, newest first, each with its last 10 messages (oldest first).
        Read from the Conversations API, so it also sees messages whose webhook never reached the bot."""
        own, own_name = {self.page_id}, ""
        if channel == "ig":
            ig_id, own_name = await self._ig_identity()
            own.add(ig_id)
        fields = "id,created_time,from,message" + (",attachments{mime_type}" if channel == "fb" else "")
        url = f"{self.base}/{self.page_id}/conversations"
        params: dict | None = {
            "platform": "instagram" if channel == "ig" else "messenger",
            "fields": f"updated_time,messages.limit(10){{{fields}}}",
            "limit": 25, "access_token": self.token,
        }
        threads: list[Thread] = []
        # What Meta returned, for /health: a 0 here means Meta shows the bot no chats at all on this channel.
        stats = {"from_meta": 0, "last_24h": 0, "with_customer": 0}
        self.last_read[channel] = stats
        for _ in range(max_pages):
            data = await self._get(url, params, "conversations")
            page = data.get("data") or []
            stats["from_meta"] += len(page)
            old_on_page = 0
            for conv in page:
                if graph_time(conv.get("updated_time")) < since:
                    old_on_page += 1
                    continue  # older than Meta's 24 hours (read the whole page: the order isn't guaranteed)
                stats["last_24h"] += 1
                messages, psid = [], ""
                for m in (conv.get("messages") or {}).get("data") or []:
                    if "from" not in m and m.get("id"):
                        m = await self._message(str(m["id"]), fields)  # the list gave only the id and time
                    sender = str((m.get("from") or {}).get("id") or "")
                    name = str((m.get("from") or {}).get("username") or "")
                    from_page = sender in own or bool(own_name and name == own_name)
                    if not from_page and sender:
                        psid = sender
                    text = (m.get("message") or "").strip()
                    kinds = [] if text else [_kind(a.get("mime_type", ""))
                                             for a in (m.get("attachments") or {}).get("data") or []]
                    messages.append(ThreadMessage(str(m.get("id") or ""), graph_time(m.get("created_time")),
                                                  from_page, text, kinds))
                if psid:
                    stats["with_customer"] += 1
                    threads.append(Thread(psid, channel, sorted(messages, key=lambda x: x.ts)))
            url, params = (data.get("paging") or {}).get("next"), None  # the next link carries its own query
            if old_on_page or not url:
                break  # newest first: once a page reaches chats older than 24 hours, the next pages are older
        return threads

    async def _message(self, mid: str, fields: str) -> dict:
        """One message's sender and text, when the conversation list returned only its id."""
        try:
            return await self._get(f"{self.base}/{mid}", {"fields": fields, "access_token": self.token}, "message")
        except GraphError as exc:
            log.warning("could not read one message: %s", exc)
            return {"id": mid}

    async def _send(self, psid: str, message: dict, messaging_type: str = "RESPONSE") -> dict:
        if self.is_ig(psid):
            message = {k: v for k, v in message.items() if k != "metadata"}
        result = await self._post(
            f"{self.page_id}/messages",
            {"recipient": {"id": psid}, "messaging_type": messaging_type, "message": message},
        )
        self._remember(result)
        return result

    async def send_text(self, psid: str, text: str, quick_replies: list[tuple[str, str]] | None = None,
                        messaging_type: str = "RESPONSE") -> None:
        """messaging_type: RESPONSE when answering the customer, UPDATE for a follow-up the bot starts."""
        message: dict = {"text": text, "metadata": BOT_TAG}
        if quick_replies:
            message["quick_replies"] = [
                {"content_type": "text", "title": title[:20], "payload": payload} for title, payload in quick_replies
            ]
        await self._send(psid, message, messaging_type)

    async def send_link(self, psid: str, text: str, title: str, url: str,
                        messaging_type: str = "RESPONSE") -> None:
        """A message with one named button that opens a web page, so the customer never sees a long URL.
        Instagram has no button template here, so it gets the text with the link under it."""
        if self.is_ig(psid):
            await self.send_text(psid, f"{text}\n{url}", messaging_type=messaging_type)
            return
        message = {
            "attachment": {"type": "template", "payload": {
                "template_type": "button", "text": text[:640],
                "buttons": [{"type": "web_url", "url": url, "title": title[:20]}],
            }},
            "metadata": BOT_TAG,
        }
        await self._send(psid, message, messaging_type)

    async def send_image(self, psid: str, source: str) -> None:
        if self.is_ig(psid):
            if not source.startswith("http"):
                # Uploaded attachment ids are a Messenger feature; Instagram needs a public https image.
                raise GraphError("Instagram needs a public https image URL for sample pages")
            attachment = {"type": "image", "payload": {"url": source}}
        elif source.startswith("http"):
            attachment = {"type": "image", "payload": {"url": source, "is_reusable": True}}
        else:
            attachment = {"type": "image", "payload": {"attachment_id": await self._upload(source)}}
        await self._send(psid, {"attachment": attachment, "metadata": BOT_TAG})

    async def send_audio(self, psid: str, source: str) -> None:
        """A voice/audio file (the demo track from the Audio Books, 5 Nov 2026). Messenger plays it in the chat.
        Local files are uploaded once and reused; Instagram needs a public https URL."""
        if self.is_ig(psid):
            if not source.startswith("http"):
                raise GraphError("Instagram needs a public https audio URL for the demo")
            attachment = {"type": "audio", "payload": {"url": source}}
        elif source.startswith("http"):
            attachment = {"type": "audio", "payload": {"url": source, "is_reusable": True}}
        else:
            attachment = {"type": "audio", "payload": {"attachment_id": await self._upload(source, "audio")}}
        await self._send(psid, {"attachment": attachment, "metadata": BOT_TAG})

    async def _upload(self, path: str, kind: str = "image") -> str:
        if path in self._attachment_ids:
            return self._attachment_ids[path]
        data = Path(path).read_bytes()
        r = await self.client.post(
            f"{self.base}/me/message_attachments",
            params={"access_token": self.token},
            data={"message": '{"attachment":{"type":"%s","payload":{"is_reusable":true}}}' % kind},
            files={"filedata": (Path(path).name, data, _mime(path))},
            timeout=120,
        )
        if r.status_code >= 400:
            raise GraphError.from_response(f"{kind} upload", r)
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
        """Puts a Page label (e.g. C3, Qualified, Price sent) on this person. Creates the label once if needed.
        Page labels exist only for Messenger chats."""
        if self.is_ig(psid):
            return
        if name not in self._labels:
            r = await self.client.get(
                f"{self.base}/{self.page_id}/custom_labels",
                params={"fields": "page_label_name", "limit": 100, "access_token": self.token}, timeout=20,
            )
            if r.status_code >= 400:
                raise GraphError.from_response("custom_labels", r)
            for item in r.json().get("data", []):
                self._labels[item.get("page_label_name", "")] = item["id"]
            if name not in self._labels:
                created = await self._post(f"{self.page_id}/custom_labels", {"page_label_name": name})
                self._labels[name] = created["id"]
        await self._post(f"{self._labels[name]}/label", {"user": psid})

    async def labels_of(self, psid: str) -> list[str]:
        """The Page labels on this person: the labels the team sees and sets in the Business Suite inbox.
        Messenger only (Meta has no label API for Instagram chats)."""
        if self.is_ig(psid):
            return []
        r = await self.client.get(
            f"{self.base}/{psid}/custom_labels",
            params={"fields": "page_label_name", "limit": 100, "access_token": self.token}, timeout=10,
        )
        if r.status_code >= 400:
            raise GraphError.from_response("custom_labels", r)
        return [str(item.get("page_label_name") or "") for item in r.json().get("data", [])]

    async def comment_reply(self, comment_id: str, text: str) -> None:
        r = await self.client.post(
            f"{self.base}/{comment_id}/comments", params={"access_token": self.token}, data={"message": text}, timeout=20
        )
        if r.status_code >= 400:
            log.error("Public comment reply failed: %s %s", r.status_code, r.text[:300])


class DryRunMessenger(ChannelMixin):
    """Records what would be sent. Used for local chats, tests and evaluations.
    Mirrors the live client's channel rules, so Instagram tests see what Instagram would get."""

    def __init__(self, echo: bool = False):
        self.sent: list[Sent] = []
        self.labels: list[tuple[str, str]] = []
        self.person_labels: dict[str, list[str]] = {}  # tests set what a person put on a chat in Business Suite
        self.echo = echo
        self._init_channels()
        self._n = 0
        # Tests put inbox conversations here (channel -> threads, or an exception to raise) for the catch-up.
        self.threads: dict[str, list[Thread] | Exception] = {}
        self.fail_next: Exception | None = None  # tests: the next send raises this

    async def recent_threads(self, channel: str, since: float, max_pages: int = 4) -> list[Thread]:
        found = self.threads.get(channel, [])
        if isinstance(found, Exception):
            raise found
        return [t for t in found if t.messages and t.messages[-1].ts >= since]

    def _show(self, item: Sent) -> None:
        if self.fail_next is not None:
            exc, self.fail_next = self.fail_next, None
            raise exc
        item.channel = "ig" if self.is_ig(item.psid) else "fb"
        self._n += 1
        self._remember({"message_id": f"m_dry_{self._n}"})
        self.sent.append(item)
        if self.echo:
            if item.kind == "image":
                print(f"  [صورة: {item.text}]")
            elif item.kind == "audio":
                print(f"  [صوت: {item.text}]")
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
        if self.is_ig(psid):
            await self.send_text(psid, f"{text}\n{url}", messaging_type=messaging_type)
            return
        self._show(Sent(psid, "link", text, [], messaging_type, url=url, title=title[:20]))

    async def send_image(self, psid: str, source: str) -> None:
        if self.is_ig(psid) and not source.startswith("http"):
            raise GraphError("Instagram needs a public https image URL for sample pages")
        self._show(Sent(psid, "image", source))

    async def send_audio(self, psid: str, source: str) -> None:
        if self.is_ig(psid) and not source.startswith("http"):
            raise GraphError("Instagram needs a public https audio URL for the demo")
        self._show(Sent(psid, "audio", source))

    @property
    def last_mid(self) -> str:
        return f"m_dry_{self._n}"

    async def typing(self, psid: str) -> None:
        return None

    async def private_reply(self, comment_id: str, text: str) -> dict:
        self._show(Sent(comment_id, "private_reply", text))
        return {"recipient_id": f"commenter-{comment_id}"}

    async def comment_reply(self, comment_id: str, text: str) -> None:
        self._show(Sent(comment_id, "comment_reply", text))

    async def add_label(self, psid: str, name: str) -> None:
        if self.is_ig(psid):
            return
        self.labels.append((psid, name))
        self.person_labels.setdefault(psid, []).append(name)

    async def labels_of(self, psid: str) -> list[str]:
        if self.is_ig(psid):
            return []
        return list(self.person_labels.get(psid, []))
