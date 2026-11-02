"""FastAPI app: the webhook Meta calls, a health check, and a small admin page for the team."""
from __future__ import annotations

import asyncio
import csv
import dataclasses
import html
import io
import json
import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import httpx
from fastapi import FastAPI, Form, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse
from pydantic import BaseModel

from .bot import Bot
from .brain import Brain
from .config import Settings, config_problems, load_settings
from .knowledge import load_business
from .llm import build_router
from .messenger import DryRunMessenger, Messenger, verify_signature
from .notifier import Notifier
from .store import Store, hash_id

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
for noisy in ("httpx", "httpcore"):  # they log full request URLs, and Meta's URLs carry the Page token
    logging.getLogger(noisy).setLevel(logging.WARNING)
log = logging.getLogger("parla")
PRIVACY_PATH = Path(__file__).resolve().parent.parent / "docs" / "privacy.html"

COOKIE = "parla_admin"


def keep_awake() -> bool:
    """While the bot runs on a Windows PC, ask Windows not to sleep (the screen may still turn off).
    A sleeping PC means no replies and, after about an hour of failed calls, a disabled Meta webhook."""
    try:
        import ctypes

        es_continuous, es_system_required = 0x80000000, 0x00000001
        return bool(ctypes.windll.kernel32.SetThreadExecutionState(es_continuous | es_system_required))
    except Exception:  # not Windows (a server never sleeps anyway)
        return False


class TryMessage(BaseModel):
    chat: str
    text: str = ""
    payload: str | None = None
    attachment: str | None = None  # "image" or "audio"
OUTCOMES = {
    "paid": "Paid",
    "not_qualified": "Not qualified",
    "closed": "Closed",
    "resume": "Bot back on",
}


def build_bot(settings: Settings, client: httpx.AsyncClient, store: Store | None = None, messenger=None,
              counter_store: Store | None = None) -> Bot:
    """counter_store: where the daily AI call counts live (default: this bot's own database)."""
    business = load_business(settings.knowledge_dir)
    store = store or Store(settings.db_path)
    if messenger is None:
        messenger = (
            Messenger(settings.page_id, settings.page_access_token, settings.graph_version, client)
            if settings.live_mode
            else DryRunMessenger(echo=True)
        )
        if isinstance(messenger, Messenger):
            messenger.ig_account_id = settings.ig_account_id
    brain = Brain(business, build_router(settings.providers, client, counter_store or store), settings.temperature,
                  settings.max_output_tokens, settings.max_reply_chars, business.hours.get("timezone", "Africa/Cairo"),
                  settings.ai_max_wait_seconds)
    notifier = Notifier(settings.telegram_bot_token, settings.telegram_chat_id, client)
    return Bot(settings, business, store, messenger, brain, notifier)


async def _background(bot: Bot, settings: Settings) -> None:
    last_purge = last_catchup = 0.0
    while True:
        # First the catch-up (also right after a start): chats the bot never heard about get their answer
        # before follow-ups and unanswered-chat alerts look at them.
        if settings.catchup_enabled and time.time() - last_catchup >= settings.catchup_every_minutes * 60:
            last_catchup = time.time()
            try:
                status = await bot.catch_up()
                answered = sum(c.get("answered", 0) for c in status.get("channels", {}).values())
                if answered:
                    log.info("catch-up answered %s chat(s) the bot had missed", answered)
            except Exception:
                log.exception("background job catch_up failed")
        for job in (bot.retry_ai, bot.run_followups, bot.check_unanswered, bot.step_in):  # one failing job must not stop the others
            try:
                await job()
            except Exception:
                log.exception("background job %s failed", job.__name__)
        try:
            if time.time() - last_purge > 86400:
                removed = bot.store.purge(settings.retention_days)
                last_purge = time.time()
                log.info("retention purge removed %s old messages", removed)
        except Exception:
            log.exception("retention purge failed")
        await asyncio.sleep(60)


def resume_chat(bot: Bot, psid: str) -> None:
    """Hand a chat back to the bot: lift the pause, allow follow-ups again, leave any silent stage."""
    conv = bot.store.get(psid) or {}
    fields: dict = {"paused_until": 0, "person_owns": 0}
    if conv.get("stage") in {"payment_claimed", "human"}:
        fields["stage"] = "awaiting_payment" if conv.get("payment_sent_at") else (
            "closing" if conv.get("samples_sent") else "matching" if conv.get("qualified") else "qualifying_level")
    bot.store.update(psid, **fields)
    # 1 Nov 2026: a person's chat is theirs for good; "Bot back on" is the one way to give it back. The person's next
    # message from the inbox takes it again.
    bot.store.kv_delete(f"person_wrote:{psid}")
    bot.store.kv_set(f"bot_back:{psid}", f"{time.time()}")


async def _answer_waiting(bot: Bot, psid: str) -> bool:
    """After giving a chat back to the bot: answer the customer's unanswered last message. Never fails the click."""
    try:
        return await bot.answer_waiting(psid)
    except Exception:
        log.exception("could not answer the waiting message of lead %s", hash_id(psid))
        return False


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if keep_awake():
            log.info("Windows will stay awake while the bot runs")
        problems = config_problems(settings)
        client = httpx.AsyncClient()
        bot = build_bot(settings, client)
        if settings.live_mode:
            problems += bot.biz.problems()
        if problems and settings.live_mode:
            await client.aclose()
            raise RuntimeError("Not ready for LIVE_MODE:\n- " + "\n- ".join(problems))
        notes = problems + ([] if settings.live_mode else bot.biz.problems()) + bot.biz.warnings()
        for note in notes:
            log.warning("setup: %s", note)
        app.state.bot = bot
        app.state.client = client
        app.state.playground = None
        app.state.tasks = set()
        task = asyncio.create_task(_background(bot, settings))
        log.info("Parla sales bot started (live=%s, providers=%s)", settings.live_mode,
                 [p.name for p in settings.providers])
        try:
            yield
        finally:
            task.cancel()
            await client.aclose()

    app = FastAPI(title="Parla Italiano sales bot", lifespan=lifespan)

    def _token(request: Request, token: str = "") -> str:
        return token or request.headers.get("x-admin-token", "") or request.cookies.get(COOKIE, "")

    def _admin(request: Request, token: str = "") -> None:
        if not settings.admin_token or _token(request, token) != settings.admin_token:
            raise HTTPException(status_code=403, detail="bad admin token")

    # ------------------------------------------------------------------ Meta webhook
    @app.get("/webhook")
    async def verify(mode: str = Query("", alias="hub.mode"), token: str = Query("", alias="hub.verify_token"),
                     challenge: str = Query("", alias="hub.challenge")):
        if mode == "subscribe" and settings.verify_token and token == settings.verify_token:
            return PlainTextResponse(challenge)
        raise HTTPException(status_code=403, detail="verification failed")

    @app.post("/webhook")
    async def receive(request: Request):
        body = await request.body()
        if not verify_signature(settings.app_secret, body, request.headers.get("x-hub-signature-256")):
            raise HTTPException(status_code=403, detail="bad signature")
        try:
            payload = json.loads(body or b"{}")
        except ValueError:
            raise HTTPException(status_code=400, detail="bad json")
        task = asyncio.create_task(app.state.bot.handle_webhook(payload))  # answer Meta fast, work in background
        app.state.tasks.add(task)
        task.add_done_callback(app.state.tasks.discard)
        return {"ok": True}

    @app.get("/health")
    async def health():
        bot: Bot = app.state.bot
        return {
            "ok": True,
            "live": settings.live_mode,
            "paused": bot.store.kv_get("paused") == "1",
            "providers": [p.name for p in settings.providers],
            # Today's AI replies per provider against the free daily allowance the bot keeps to.
            "ai_today": bot.brain.router.usage(),
            "instagram": settings.instagram_enabled,
            # The last inbox catch-up: chats checked and answered per channel (fb, ig), or why it couldn't read.
            "catch_up": bot.catchup_status if settings.catchup_enabled else "off (CATCHUP_ENABLED=false)",
            # Which Meta settings are filled in .env (true/false only, never the values).
            "meta_filled": {
                "META_VERIFY_TOKEN": bool(settings.verify_token),
                "META_APP_ID": bool(settings.app_id),
                "META_APP_SECRET": bool(settings.app_secret),
                "META_PAGE_ID": bool(settings.page_id),
                "META_PAGE_ACCESS_TOKEN": bool(settings.page_access_token),
                "ADMIN_TOKEN": bool(settings.admin_token),
            },
            "setup_problems": config_problems(settings) + bot.biz.problems(),
            "setup_warnings": bot.biz.warnings(),
        }

    # ------------------------------------------------------------------ public pages Meta asks for
    # App settings → Basic needs a Privacy policy URL and a Data deletion instructions URL. Any public page works;
    # these serve docs/privacy.html from the bot itself, so no domain or website is needed.
    @app.get("/privacy", response_class=HTMLResponse)
    async def privacy():
        return HTMLResponse(PRIVACY_PATH.read_text(encoding="utf-8"))

    @app.get("/data-deletion")
    async def data_deletion():
        return RedirectResponse("/privacy#delete", status_code=302)

    # ------------------------------------------------------------------ admin API
    @app.get("/admin/stats")
    async def stats(request: Request, token: str = ""):
        _admin(request, token)
        return app.state.bot.store.stats()

    @app.get("/admin/export.csv")
    async def export(request: Request, token: str = ""):
        _admin(request, token)
        rows = app.state.bot.store.export_rows()
        buf = io.StringIO()
        if rows:
            writer = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)
        return Response(buf.getvalue().encode("utf-8-sig"), media_type="text/csv",
                        headers={"Content-Disposition": "attachment; filename=chats.csv"})

    @app.post("/admin/pause")
    async def pause_all(request: Request, token: str = ""):
        _admin(request, token)
        app.state.bot.store.kv_set("paused", "1")
        return {"paused": True}

    @app.post("/admin/resume")
    async def resume(request: Request, token: str = "", lead: str = ""):
        """No lead: switch the whole bot back on. With lead (the 12-character id in alerts): one chat."""
        _admin(request, token)
        store = app.state.bot.store
        if lead:
            psid = store.find_by_lead(lead)
            if not psid:
                raise HTTPException(status_code=404, detail="unknown lead")
            resume_chat(app.state.bot, psid)
            answered = await _answer_waiting(app.state.bot, psid)
            return {"resumed": lead, "answered": answered}
        store.kv_set("paused", "0")
        return {"paused": False}

    async def _mark(lead: str, outcome: str) -> str:
        bot: Bot = app.state.bot
        psid = bot.store.find_by_lead(lead)
        if not psid:
            raise HTTPException(status_code=404, detail="unknown lead")
        if outcome == "paid":
            bot.store.update(psid, stage="paid", paid_at=time.time())
            await bot._label(psid, "Paid")
        elif outcome == "not_qualified":
            bot.store.update(psid, stage="not_qualified", qualified=0)
            await bot._label(psid, "Not qualified")
        elif outcome == "closed":
            bot.store.update(psid, stage="closed")
        elif outcome == "resume":
            # 2 Nov 2026: the button lifted the pause but the customer's waiting message stayed unanswered (the
            # webhook had already seen it, so catch-up skipped it too). Answer it now.
            resume_chat(bot, psid)
            bot.store.event(psid, "marked", {"outcome": outcome})
            await _answer_waiting(bot, psid)
            return psid
        elif outcome == "bot_owns":
            # 2 Nov 2026: the bot answers this chat for good (test chats, chats nobody wants), even if a person
            # writes in it. The customer's unanswered last message is answered now.
            resume_chat(bot, psid)
            bot.set_bot_owns(psid, True)
            bot.store.event(psid, "marked", {"outcome": outcome})
            await _answer_waiting(bot, psid)
            return psid
        elif outcome == "bot_normal":
            bot.set_bot_owns(psid, False)
        else:
            raise HTTPException(status_code=400, detail="unknown outcome")
        bot.store.event(psid, "marked", {"outcome": outcome})
        return psid

    @app.post("/admin/mark")
    async def mark(request: Request, lead: str = Form(...), outcome: str = Form(...), token: str = Form("")):
        _admin(request, token)
        await _mark(lead, outcome)
        if request.headers.get("accept", "").startswith("application/json"):
            return {"lead": lead, "outcome": outcome}
        return RedirectResponse("/admin", status_code=303)

    @app.post("/admin/switch")
    async def switch(request: Request, on: str = Form(...), token: str = Form("")):
        _admin(request, token)
        app.state.bot.store.kv_set("paused", "0" if on == "1" else "1")
        return RedirectResponse("/admin", status_code=303)

    # ------------------------------------------------------------------ playground: chat as a customer
    def _playground_bot() -> Bot:
        """A separate bot with its own memory and no Meta connection. Uses the real AI models from .env."""
        if app.state.playground is None:
            # Same API keys as the live bot, so the same daily AI counter; no waiting for a second message.
            pb = build_bot(dataclasses.replace(settings, ai_wait_seconds=0), app.state.client,
                           store=Store(":memory:"), messenger=DryRunMessenger(), counter_store=app.state.bot.store)
            pb.notifier = Notifier("", "", None)  # practice chats never alert the team
            for product in ("a2", "a1"):
                if not pb.biz.sample_pages(product):
                    pb.biz.raw.setdefault("sample_pages", {})[product] = ["(sample page 1)", "(sample page 2)"]
            pb.biz.raw["hours"] = {**pb.biz.hours, "start": "00:00", "end": "23:59"}
            app.state.playground = pb
        return app.state.playground

    @app.get("/playground", response_class=HTMLResponse)
    async def playground(request: Request):
        _admin(request)
        return HTMLResponse(PLAYGROUND_HTML)

    @app.post("/playground/send")
    async def playground_send(request: Request, msg: TryMessage):
        _admin(request)
        pb = _playground_bot()
        sent_before, alerts_before = len(pb.messenger.sent), len(pb.notifier.sent)
        ai_before = len(pb.store.events_of("ai_reply"))
        attachments = [{"type": msg.attachment, "payload": {"url": "playground"}}] if msg.attachment else []
        await pb.on_customer_message(msg.chat, msg.text, msg.payload, attachments)
        ai = pb.store.events_of("ai_reply")[ai_before:]
        conv = pb.store.get(msg.chat) or {}
        return {
            "messages": [{"kind": m.kind, "text": m.text,
                          "image_url": (m.text if m.text.startswith(("http://", "https://"))
                                        else "/playground/image?source=" + quote(m.text)) if m.kind == "image" else None,
                          "buttons": [{"title": t, "payload": p} for t, p in m.quick_replies],
                          "link": {"title": m.title, "url": m.url} if m.kind == "link" else None}
                         for m in pb.messenger.sent[sent_before:]],
            "ai": [{"provider": a.get("provider"), "action": a.get("action"), "blocked": a.get("blocked"),
                    "fixes": a.get("fixes")} for a in ai],
            "alerts": pb.notifier.sent[alerts_before:],
            "state": {k: conv.get(k) for k in ("stage", "cell", "level", "reason", "product", "qualified")},
            "person_owns_chat": (conv.get("paused_until") or 0) > time.time(),
        }

    @app.get("/playground/image")
    async def playground_image(request: Request, source: str = Query(...)):
        """Serve only configured local sample pages to the authenticated playground."""
        _admin(request)
        configured = [str(p) for product in ("a2", "a1") for p in _playground_bot().biz.sample_pages(product)]
        if source not in configured or source.startswith(("http://", "https://")):
            raise HTTPException(status_code=404, detail="Sample page not found")
        path = Path(source)
        if not path.is_absolute():
            path = Path(__file__).resolve().parent.parent / path
        path = path.resolve()
        if not path.is_file() or path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
            raise HTTPException(status_code=404, detail="Sample page not found")
        return FileResponse(path)

    @app.post("/playground/reload")
    async def playground_reload(request: Request):
        """Re-read the knowledge files (after you edit them) for both the playground and the live bot."""
        _admin(request)
        app.state.playground = None
        fresh = load_business(settings.knowledge_dir)
        if settings.live_mode and fresh.problems():
            raise HTTPException(status_code=400, detail="not reloaded: " + "; ".join(fresh.problems()))
        app.state.bot.reload(fresh)
        return {"reloaded": True, "problems": fresh.problems(), "warnings": fresh.warnings()}

    # ------------------------------------------------------------------ admin page
    def _logged_in(token: str) -> RedirectResponse:
        r = RedirectResponse("/admin", status_code=303)
        r.set_cookie(COOKIE, token, httponly=True, samesite="strict", max_age=30 * 86400)
        return r

    @app.get("/admin", response_class=HTMLResponse)
    async def admin_page(request: Request, token: str = ""):
        if token:  # old-style link with ?token=...: keep it in a cookie and drop it from the address bar
            _admin(request, token)
            return _logged_in(token)
        if not settings.admin_token or _token(request) != settings.admin_token:
            return HTMLResponse(LOGIN_HTML, status_code=401)
        bot: Bot = app.state.bot
        return HTMLResponse(_render_admin(bot, settings))

    @app.post("/admin/login")
    async def admin_login(token: str = Form(...)):
        if not settings.admin_token or token != settings.admin_token:
            return HTMLResponse(LOGIN_HTML.replace("<!--msg-->", "<p class=bad>Wrong token.</p>"), status_code=401)
        return _logged_in(token)

    return app


def _fmt(ts: float | None, bot: Bot) -> str:
    return datetime.fromtimestamp(ts, bot.tz).strftime("%a %d %b %H:%M") if ts else ""


def _render_admin(bot: Bot, settings: Settings) -> str:
    e = html.escape
    store = bot.store
    paused = store.kv_get("paused") == "1"
    stats = store.stats()
    problems = config_problems(settings) + bot.biz.problems()
    warnings = bot.biz.warnings()

    funnel_rows = "".join(
        f"<tr><td>{e(str(r['cell']))}</td><td>{r['chats']}</td><td>{r['qualified'] or 0}</td>"
        f"<td>{r['samples_sent'] or 0}</td><td>{r['payment_details_sent'] or 0}</td>"
        f"<td>{r['screenshots'] or 0}</td><td>{r['paid'] or 0}</td></tr>"
        for r in stats["by_cell"]
    ) or "<tr><td colspan=7>No chats yet</td></tr>"

    now = time.time()
    chat_rows = []
    for c in store.recent(150):
        lead = hash_id(c["psid"])
        waiting = c.get("last_customer_at") and (not c.get("last_bot_at") or c["last_bot_at"] < c["last_customer_at"])
        bot_only = bot.bot_owns(c["psid"])
        paused_chat = bot.person_has(c["psid"], c, now)
        flags = []
        if bot_only:
            flags.append("<b>bot always</b>")
        if waiting:
            flags.append("<b class=warn>waiting</b>")
        if paused_chat:
            flags.append("person")
        buttons = "".join(
            f"<form method=post action=/admin/mark><input type=hidden name=lead value={lead}>"
            f"<input type=hidden name=outcome value={o}><button>{label}</button></form>"
            for o, label in (("paid", "Paid"), ("not_qualified", "Not qualified"), ("closed", "Close"))
            if c.get("stage") != o
        )
        if paused_chat:
            buttons += (f"<form method=post action=/admin/mark><input type=hidden name=lead value={lead}>"
                        f"<input type=hidden name=outcome value=resume><button title='The bot answers until a person "
                        f"writes in the chat again'>Bot back on</button></form>")
        mode, mode_label, mode_tip = (("bot_normal", "Normal (person can take over)",
                                       "A person writing in the chat takes it over again") if bot_only else
                                      ("bot_owns", "Bot always",
                                       "The bot handles this chat for good, even if someone writes from the inbox"))
        buttons += (f"<form method=post action=/admin/mark><input type=hidden name=lead value={lead}>"
                    f"<input type=hidden name=outcome value={mode}><button title='{mode_tip}'>{mode_label}</button>"
                    f"</form>")
        last_text = store.last_customer_text(c["psid"])
        chat_rows.append(
            f"<tr><td><code>{lead}</code></td><td>{e(c.get('cell') or '')}</td><td>{e(c.get('source') or '')}</td>"
            f"<td>{e(c.get('stage') or '')}</td><td>{'yes' if c.get('qualified') else ''}</td>"
            f"<td>{_fmt(c.get('payment_sent_at'), bot)}</td><td>{_fmt(c.get('last_customer_at'), bot)}</td>"
            f"<td dir=auto>{e(last_text[:80])}</td><td>{' '.join(flags)}</td><td class=act>{buttons}</td></tr>"
        )
    chats = "".join(chat_rows) or "<tr><td colspan=10>No chats yet</td></tr>"
    setup = "".join(f"<li class=bad>{e(p)}</li>" for p in problems) + "".join(f"<li>{e(w)}</li>" for w in warnings)
    switch = (f"<form method=post action=/admin/switch><input type=hidden name=on value={'1' if paused else '0'}>"
              f"<button class={'go' if paused else 'stop'}>{'Switch the bot back on' if paused else 'Pause the whole bot'}"
              f"</button></form>")
    echo_apps = ", ".join(f"{e(k)} ({v})" for k, v in stats["echo_app_ids"].items()) or "none yet"
    cu = bot.catchup_status or {}
    names = {"fb": "Messenger", "ig": "Instagram"}
    catchup = ("Catch-up is off." if not settings.catchup_enabled else
               "Catch-up hasn't run yet." if not cu else
               f"Catch-up {e(cu.get('at', ''))}: " + (e(cu["skipped"]) if cu.get("skipped") else "; ".join(
                   f"{names.get(ch, ch)} {i.get('chats_checked', 0)} chats checked, {i.get('answered', 0)} answered"
                   + (f" (Meta listed {i['meta_returned'].get('from_meta', 0)} chats)" if i.get("meta_returned") else "")
                   + (f", <b class=warn>{e(i['error'])}</b>" if i.get("error") else "")
                   for ch, i in cu.get("channels", {}).items())))
    return f"""<!doctype html><html><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Parla sales bot</title><meta http-equiv=refresh content=60>
<style>
body{{font:14px/1.4 system-ui,sans-serif;margin:16px;color:#1d1d1f;background:#fafafa}}
h1{{font-size:20px;margin:0 0 4px}} h2{{font-size:16px;margin:24px 0 8px}}
table{{border-collapse:collapse;width:100%;background:#fff}} td,th{{border:1px solid #ddd;padding:6px;text-align:left;vertical-align:top}}
th{{background:#f0f0f0}} .warn{{color:#b00020}} .bad{{color:#b00020}} .act form{{display:inline}}
button{{margin:1px;padding:3px 8px;cursor:pointer}} button.stop{{background:#b00020;color:#fff;border:0;padding:8px 14px}}
button.go{{background:#0a7d32;color:#fff;border:0;padding:8px 14px}} .muted{{color:#666}} .wrap{{overflow-x:auto}}
</style></head><body>
<h1>Parla sales bot</h1>
<p><a href=/playground>Try a conversation</a> · <a href=/admin/export.csv>Download chats (CSV)</a></p>
<p class=muted>{'LIVE: replies go to customers' if settings.live_mode else 'DRY RUN: nothing is sent to Meta'} ·
{'<b class=warn>PAUSED</b>' if paused else 'running'} · models: {e(', '.join(p.name for p in settings.providers))} ·
refreshes every minute</p>
<p class=muted>{catchup} Every {settings.catchup_every_minutes:g} minutes the bot reads the inbox and answers chats
where the customer wrote last (within 24 hours) with a message the bot never received.</p>
{switch}
{'<h2>Setup</h2><ul>' + setup + '</ul>' if setup else ''}
<h2>Funnel by ad cell</h2>
<div class=wrap><table><tr><th>Cell</th><th>Chats</th><th>Qualified</th><th>Pages sent</th><th>Payment details sent</th>
<th>Screenshots</th><th>Marked paid</th></tr>{funnel_rows}</table></div>
<p class=muted>"Marked paid" only counts chats someone marked Paid below, after checking the transfer.</p>
<h2>Chats</h2>
<p class=muted>Find a chat in the Business Suite inbox by its cell label and the time of the last message.
"waiting" means the customer wrote last and nobody has answered. "person" means the bot is quiet because someone took over.</p>
<div class=wrap><table><tr><th>Lead</th><th>Cell</th><th>From</th><th>Stage</th><th>Qualified</th><th>Payment details sent</th>
<th>Last message</th><th>Last customer text</th><th></th><th></th></tr>{chats}</table></div>
<p class=muted>Page echo app ids seen: {echo_apps}. If chats get paused right after an ad greeting, put that id in ECHO_IGNORE_APP_IDS.</p>
</body></html>"""


LOGIN_HTML = """<!doctype html><html><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Parla sales bot</title><style>body{font:15px system-ui,sans-serif;margin:40px 16px;color:#1d1d1f}
input{padding:8px;font-size:15px;width:260px;max-width:100%}button{padding:8px 14px}.bad{color:#b00020}</style></head>
<body><h1>Parla sales bot</h1><!--msg--><form method=post action=/admin/login>
<p><label>Admin token<br><input type=password name=token autofocus></label></p><button>Open</button></form></body></html>"""


PLAYGROUND_HTML = """<!doctype html><html><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Bot playground</title><style>
body{font:15px/1.5 system-ui,sans-serif;margin:0;background:#f2f2f5;color:#1d1d1f}
header{padding:10px 16px;background:#fff;border-bottom:1px solid #ddd;display:flex;gap:8px;flex-wrap:wrap;align-items:center}
#log{max-width:720px;margin:0 auto;padding:16px;display:flex;flex-direction:column;gap:8px;padding-bottom:120px}
.msg{max-width:80%;padding:8px 12px;border-radius:14px;white-space:pre-wrap;unicode-bidi:plaintext}
.me{align-self:flex-start;background:#0b84ff;color:#fff}.bot{align-self:flex-end;background:#fff;border:1px solid #ddd}
.img{align-self:flex-end;background:#e8f0ff;border:1px dashed #7aa7ff;color:#335}
.img img{display:block;max-width:min(320px,75vw);max-height:520px;object-fit:contain;border-radius:8px;margin-top:6px}
.note{align-self:center;font-size:12px;color:#666;text-align:center}.alert{color:#b00020}
.chips{align-self:flex-end;display:flex;gap:6px;flex-wrap:wrap;justify-content:flex-end}
.chips button{border:1px solid #0b84ff;color:#0b84ff;background:#fff;border-radius:16px;padding:4px 12px;cursor:pointer}
.linkbtn{display:inline-block;margin-top:8px;padding:6px 14px;border:1px solid #0b84ff;border-radius:8px;color:#0b84ff;
  background:#fff;text-decoration:none;font-weight:600}
.tag{font-size:11px;color:#888;align-self:flex-end;margin-top:-6px}
footer{position:fixed;bottom:0;left:0;right:0;background:#fff;border-top:1px solid #ddd;padding:10px;display:flex;gap:6px;
box-sizing:border-box}
footer input{flex:1;min-width:0;padding:10px;font-size:16px;border:1px solid #ccc;border-radius:20px}
footer button{flex:none;padding:6px 10px}
button{cursor:pointer}select,header button{padding:6px}
</style></head><body>
<header><b>Playground</b>
<select id=first>
<option>عايز أعرف سعر كتاب A2 – C1</option><option>عايز أعرف سعر كتاب A2 – C2</option>
<option>عايز أعرف سعر كتاب A2 – C3</option><option>عايز أعرف سعر كتاب A2 – C4</option>
<option>عايز أعرف سعر كتاب A2 – C5</option><option>بكام</option><option value="">(write my own first message)</option>
</select><button onclick=newChat()>New customer</button>
<button onclick=reload()>Reload knowledge files</button><a href=/admin>Admin</a></header>
<div id=log></div>
<footer><button title="Send a payment screenshot" onclick="send('', null, 'image')">Screenshot</button>
<button title="Send a voice note" onclick="send('', null, 'audio')">Voice</button>
<input id=box dir=auto placeholder="اكتب كعميل..." onkeydown="if(event.key==='Enter')send(this.value)">
<button onclick="send(box.value)">Send</button></footer>
<script>
let chat='', log=document.getElementById('log'), box=document.getElementById('box');
function add(cls, text){const d=document.createElement('div');d.className=cls;d.textContent=text;log.appendChild(d);
  window.scrollTo(0,document.body.scrollHeight);return d}
function newChat(){chat='try-'+Math.random().toString(36).slice(2,8);log.innerHTML='';
  add('note','New customer. Nothing here reaches Meta or the team. The AI replies use your real model settings.');
  const f=document.getElementById('first').value; if(f) send(f)}
async function reload(){const r=await fetch('/playground/reload',{method:'POST'});const j=await r.json();
  add('note','Knowledge files reloaded.'+(j.problems.length?' Blanks: '+j.problems.join('; '):''))}
async function send(text, payload=null, attachment=null){
  if(!text && !attachment) return; box.value='';
  document.querySelectorAll('.chips').forEach(c=>c.remove());
  add('msg me', attachment==='image'?'[payment screenshot]':attachment==='audio'?'[voice note]':text);
  const r=await fetch('/playground/send',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({chat,text,payload,attachment})});
  if(!r.ok){add('note alert','Error '+r.status);return}
  const j=await r.json();
  for(const m of j.messages){
    if(m.kind==='image'){const d=add('msg img','[sample page]');const img=document.createElement('img');
      img.alt='Sample book page';img.src=m.image_url;img.onerror=()=>{img.remove();d.append(' (image unavailable)')};d.appendChild(img);continue}
    const bubble=add('msg bot',m.text);
    if(m.link){const a=document.createElement('a');a.href=m.link.url;a.target='_blank';a.rel='noopener';
      a.className='linkbtn';a.textContent=m.link.title;bubble.appendChild(document.createElement('br'));bubble.appendChild(a)}
    if(m.buttons.length){const c=document.createElement('div');c.className='chips';
      for(const b of m.buttons){const btn=document.createElement('button');btn.textContent=b.title;
        btn.onclick=()=>send(b.title,b.payload);c.appendChild(btn)}log.appendChild(c)}}
  for(const a of j.ai){add('tag','written by AI ('+a.provider+(a.action!=='none'?', action '+a.action:'')+
    (a.blocked&&a.blocked.length?', BLOCKED '+a.blocked.join(','):'')+(a.fixes&&a.fixes.length?', fixed: '+a.fixes.join(','):'')+')')}
  for(const a of j.alerts) add('note alert','Alert to the team: '+a);
  if(!j.messages.length) add('note', j.person_owns_chat?'(bot is silent: a person owns this chat now)':'(no reply)');
  const s=j.state; add('note','stage '+s.stage+' · cell '+(s.cell||'-')+' · level '+(s.level||'-')+' · reason '+(s.reason||'-')+
    ' · product '+(s.product||'-')+(s.qualified?' · qualified':''));
}
newChat();
</script></body></html>"""


app = create_app()
