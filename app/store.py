"""SQLite storage: one row per conversation, a short message history, and an event log.

Privacy: no names are fetched or stored. The PSID (Meta's page-scoped id) is pseudonymous;
exports hash it. Phone numbers are masked before anything is written to the event log.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

PHONE_RE = re.compile(r"(?:\+?20|0)?1[0125][\s-]?\d{3,4}[\s-]?\d{4}")

STAGES = (
    "new",
    "qualifying_level",
    "qualifying_reason",
    "qualifying_need",   # 1 Nov 2026: what they need most (speaking, grammar, both) before the offer
    "matching",
    "scheduling",        # a per-session offer: waiting for the time that suits them, then a person confirms
    "closing",
    "awaiting_details",  # 5 Nov 2026: said yes and picked a method; their name and WhatsApp come before the transfer
    "callback",          # 5 Nov 2026: asked to talk to Prof. Marco; waiting for their WhatsApp number and best time
    "awaiting_payment",
    "payment_claimed",
    "paid",
    "not_qualified",
    "offline_lead",      # asked for classes at the centre; waiting for the student's name, age and WhatsApp
    "human",
    "closed",
)

CONV_COLUMNS = {
    "psid": "TEXT PRIMARY KEY",
    "source": "TEXT",            # ad | comment | page | instagram | ig_ad
    "cell": "TEXT",              # C1..C5 from the ad's pre-filled question
    "stage": "TEXT",
    "level": "TEXT",
    "reason": "TEXT",
    "product": "TEXT",           # a2 | a1 | bundle | print | conv | conv_b1 | concentrix | italy
    "need": "TEXT",              # speaking | grammar | both: the probing question before the offer (1 Nov 2026)
    "qualified": "INTEGER DEFAULT 0",
    "samples_sent": "INTEGER DEFAULT 0",
    "payment_sent_at": "REAL",
    "pay_method": "TEXT",        # 1 | 2: the payment button they picked
    "screenshot_at": "REAL",
    "paid_at": "REAL",
    "paused_until": "REAL DEFAULT 0",
    "person_owns": "INTEGER DEFAULT 0",  # 1 once a person took over: no automatic follow-ups until "Bot back on"
    "last_buttons": "TEXT",              # JSON [[title, payload], ...] shown with the bot's latest message
    "last_customer_at": "REAL",
    "last_bot_at": "REAL",
    "followups_sent": "INTEGER DEFAULT 0",
    "promise_at": "REAL",                # the time the customer said they'd pay; the bot reminds them then
    "promise_said": "TEXT",              # their words for it, e.g. "بكرة الصبح"
    "remind_at": "REAL",                 # they asked «فكرني بعد ساعة»: the bot reminds them then
    "remind_note": "TEXT",               # what to remind about: test | payment | general
    "checkin": "TEXT",                   # their answer to «لسه مهتم؟»: yes | later | no
    "lost_reason": "TEXT",               # why they said no: price | time | other_course | no_need | their words
    "contact_at": "REAL",                # 5 Nov 2026: when they sent their name and WhatsApp number (the number
                                         # stays in their message text only)
    "time_pref": "TEXT",                 # 5 Nov 2026: the Session or call time that suits them: الصبح | بالليل | أي وقت
    "note": "TEXT",
    "created_at": "REAL",
    "updated_at": "REAL",
}


ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def mask_phones(text: str) -> str:
    return PHONE_RE.sub("[رقم]", (text or "").translate(ARABIC_DIGITS))


def hash_id(psid: str) -> str:
    return hashlib.sha256(psid.encode()).hexdigest()[:12]


class Store:
    def __init__(self, path: str):
        self.path = path
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self._init()

    def _init(self) -> None:
        cols = ", ".join(f"{k} {v}" for k, v in CONV_COLUMNS.items())
        with self._lock, self._db:
            self._db.execute(f"CREATE TABLE IF NOT EXISTS conversations ({cols})")
            existing = {r["name"] for r in self._db.execute("PRAGMA table_info(conversations)")}
            for name, kind in CONV_COLUMNS.items():  # columns added in later versions
                if name not in existing:
                    self._db.execute(f"ALTER TABLE conversations ADD COLUMN {name} {kind.replace(' PRIMARY KEY', '')}")
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY AUTOINCREMENT, psid TEXT, "
                "role TEXT, text TEXT, ts REAL)"
            )
            self._db.execute("CREATE INDEX IF NOT EXISTS idx_messages_psid ON messages(psid, ts)")
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, psid TEXT, "
                "type TEXT, data TEXT, ts REAL)"
            )
            self._db.execute("CREATE TABLE IF NOT EXISTS seen_mids (mid TEXT PRIMARY KEY, ts REAL)")
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT)"
            )

    # ---- conversations ------------------------------------------------
    def get(self, psid: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM conversations WHERE psid=?", (psid,)).fetchone()
        return dict(row) if row else None

    def get_or_create(self, psid: str, source: str = "page") -> dict[str, Any]:
        conv = self.get(psid)
        if conv:
            return conv
        now = time.time()
        with self._lock, self._db:
            self._db.execute(
                "INSERT OR IGNORE INTO conversations (psid, source, stage, created_at, updated_at) "
                "VALUES (?, ?, 'new', ?, ?)",
                (psid, source, now, now),
            )
        return self.get(psid) or {}

    def update(self, psid: str, **fields: Any) -> None:
        if not fields:
            return
        unknown = set(fields) - set(CONV_COLUMNS)
        if unknown:
            raise ValueError(f"unknown conversation fields: {unknown}")
        fields["updated_at"] = time.time()
        sets = ", ".join(f"{k}=?" for k in fields)
        with self._lock, self._db:
            self._db.execute(f"UPDATE conversations SET {sets} WHERE psid=?", (*fields.values(), psid))

    def forget(self, psid: str) -> None:
        """Deletes everything stored about one person (their "delete my data" request)."""
        lead = hash_id(psid)
        with self._lock, self._db:
            self._db.execute("DELETE FROM messages WHERE psid=?", (psid,))
            self._db.execute("DELETE FROM conversations WHERE psid=?", (psid,))
            self._db.execute("DELETE FROM events WHERE psid=?", (lead,))
            for key in self._db.execute("SELECT key FROM kv").fetchall():
                if key["key"].endswith(":" + psid):
                    self._db.execute("DELETE FROM kv WHERE key=?", (key["key"],))

    def find_by_lead(self, lead: str) -> str | None:
        with self._lock:
            rows = self._db.execute("SELECT psid FROM conversations").fetchall()
        return next((r["psid"] for r in rows if hash_id(r["psid"]) == lead), None)

    def all_active(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM conversations WHERE stage NOT IN ('paid','closed','not_qualified','lost')"
            ).fetchall()
        return [dict(r) for r in rows]

    def awaiting_reply(self, older_than: float, newer_than: float) -> list[dict[str, Any]]:
        """Chats whose last message is the customer's, sent between newer_than and older_than."""
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM conversations WHERE last_customer_at IS NOT NULL "
                "AND (last_bot_at IS NULL OR last_bot_at < last_customer_at) "
                "AND last_customer_at < ? AND last_customer_at > ? AND stage != 'closed'",
                (older_than, newer_than),
            ).fetchall()
        return [dict(r) for r in rows]

    def recent(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM conversations ORDER BY COALESCE(last_customer_at, created_at) DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def last_customer_text(self, psid: str) -> str:
        with self._lock:
            row = self._db.execute(
                "SELECT text FROM messages WHERE psid=? AND role='customer' ORDER BY id DESC LIMIT 1", (psid,)
            ).fetchone()
        return mask_phones(row["text"]) if row else ""

    # ---- messages -----------------------------------------------------
    def add_message(self, psid: str, role: str, text: str) -> None:
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO messages (psid, role, text, ts) VALUES (?, ?, ?, ?)",
                (psid, role, text or "", time.time()),
            )

    def history(self, psid: str, limit: int = 12) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT role, text, ts FROM messages WHERE psid=? ORDER BY id DESC LIMIT ?", (psid, limit)
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    # ---- events and dedupe -------------------------------------------
    def event(self, psid: str, type_: str, data: dict[str, Any] | None = None) -> None:
        payload = json.dumps(data or {}, ensure_ascii=False)
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO events (psid, type, data, ts) VALUES (?, ?, ?, ?)",
                (hash_id(psid) if psid else "", type_, mask_phones(payload), time.time()),
            )

    def events_of(self, type_: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute("SELECT data, ts FROM events WHERE type=? ORDER BY id", (type_,)).fetchall()
        return [json.loads(r["data"]) for r in rows]

    def seen(self, mid: str | None) -> bool:
        """True if this message id was already processed (Meta can deliver twice)."""
        if not mid:
            return False
        with self._lock, self._db:
            cur = self._db.execute("INSERT OR IGNORE INTO seen_mids (mid, ts) VALUES (?, ?)", (mid, time.time()))
            return cur.rowcount == 0

    def was_seen(self, mid: str | None) -> bool:
        """Like seen(), but only looks: the message id stays unclaimed."""
        if not mid:
            return False
        with self._lock:
            return self._db.execute("SELECT 1 FROM seen_mids WHERE mid=?", (mid,)).fetchone() is not None

    def unsee(self, mid: str) -> None:
        """Release a claimed message id, so a failed catch-up can try it again."""
        with self._lock, self._db:
            self._db.execute("DELETE FROM seen_mids WHERE mid=?", (mid,))

    def kv_get(self, key: str) -> str | None:
        with self._lock:
            row = self._db.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None

    def kv_set(self, key: str, value: str) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT OR REPLACE INTO kv (key, value) VALUES (?, ?)", (key, value))

    def kv_delete(self, key: str) -> None:
        with self._lock, self._db:
            self._db.execute("DELETE FROM kv WHERE key=?", (key,))

    # ---- reporting and retention ---------------------------------------
    def export_rows(self) -> list[dict[str, Any]]:
        keep = [
            "source", "cell", "stage", "level", "reason", "product", "qualified", "samples_sent",
            "payment_sent_at", "pay_method", "screenshot_at", "paid_at", "followups_sent", "promise_at",
            "checkin", "lost_reason", "contact_at", "time_pref",
            "created_at", "updated_at",
        ]
        with self._lock:
            rows = self._db.execute("SELECT * FROM conversations ORDER BY created_at").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            item = {"lead": hash_id(d["psid"])}
            for k in keep:
                v = d.get(k)
                if k.endswith("_at") and v:
                    v = time.strftime("%Y-%m-%d %H:%M", time.localtime(v))
                item[k] = v
            out.append(item)
        return out

    def stats(self) -> dict[str, Any]:
        with self._lock:
            rows = self._db.execute(
                "SELECT COALESCE(cell,'none') AS cell, COUNT(*) AS chats, "
                "SUM(CASE WHEN qualified=1 THEN 1 ELSE 0 END) AS qualified, "
                "SUM(CASE WHEN samples_sent=1 THEN 1 ELSE 0 END) AS samples_sent, "
                "SUM(CASE WHEN payment_sent_at IS NOT NULL THEN 1 ELSE 0 END) AS payment_details_sent, "
                "SUM(CASE WHEN screenshot_at IS NOT NULL THEN 1 ELSE 0 END) AS screenshots, "
                "SUM(CASE WHEN stage='paid' THEN 1 ELSE 0 END) AS paid "
                "FROM conversations GROUP BY COALESCE(cell,'none') ORDER BY cell"
            ).fetchall()
            echo_rows = self._db.execute("SELECT data FROM events WHERE type='echo'").fetchall()
        echo_apps: dict[str, int] = {}
        for r in echo_rows:
            app = json.loads(r["data"]).get("app_id") or "(none)"
            echo_apps[app] = echo_apps.get(app, 0) + 1
        return {"by_cell": [dict(r) for r in rows], "echo_app_ids": echo_apps,
                "note": "paid counts only chats marked paid on the admin page"}

    def purge(self, retention_days: int) -> int:
        cutoff = time.time() - retention_days * 86400
        with self._lock, self._db:
            cur = self._db.execute("DELETE FROM messages WHERE ts < ?", (cutoff,))
            self._db.execute("DELETE FROM seen_mids WHERE ts < ?", (cutoff,))
        return cur.rowcount
