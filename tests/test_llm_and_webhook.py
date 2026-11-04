import hashlib
import hmac
import json
import time

import httpx
from fastapi.testclient import TestClient

from app.config import ProviderConfig, Settings
from app.llm import LLMRouter, OpenAICompatProvider, parse_json_reply
from app.main import create_app
from app.messenger import verify_signature
from app.store import hash_id
from tests.conftest import run


def test_router_falls_back_when_first_provider_is_rate_limited():
    def handler(request: httpx.Request) -> httpx.Response:
        if "first" in str(request.url):
            return httpx.Response(429, headers={"retry-after": "30"}, json={"error": "slow down"})
        body = {"choices": [{"message": {"content": '{"reply": "تمام؟", "action": "none"}'}}]}
        return httpx.Response(200, json=body)

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            a = OpenAICompatProvider(ProviderConfig("a", "https://first.example/v1", "k", "m", 10, 100), client)
            b = OpenAICompatProvider(ProviderConfig("b", "https://second.example/v1", "k", "m", 10, 100), client)
            router = LLMRouter([a, b])
            text, name = await router.complete([{"role": "user", "content": "hi"}])
            assert name == "b" and "تمام" in text
            assert not a.available()  # cooling down after the 429

    run(scenario())


def test_minute_limit_is_respected():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            p = OpenAICompatProvider(ProviderConfig("a", "https://x/v1", "k", "m", rpm=2, rpd=100), client)
            router = LLMRouter([p])
            await router.complete([{"role": "user", "content": "1"}])
            await router.complete([{"role": "user", "content": "2"}])
            try:
                await router.complete([{"role": "user", "content": "3"}])
                raise AssertionError("third call should be refused")
            except Exception as exc:
                assert "minute limit" in str(exc)
        assert calls["n"] == 2

    run(scenario())


def test_parse_json_reply_tolerates_fences_and_chatter():
    assert parse_json_reply('```json\n{"reply": "أهلاً؟"}\n```')["reply"] == "أهلاً؟"
    assert parse_json_reply('Sure! {"reply": "تمام؟", "action": "none"} hope that helps {x}')["action"] == "none"
    assert parse_json_reply('<think>maybe {"reply": "no"}</think>{"reply": "أيوه؟"}')["reply"] == "أيوه؟"
    assert parse_json_reply("مجرد نص")["reply"] == "مجرد نص"


def test_provider_drops_options_it_does_not_support():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(sorted(k for k in ("response_format", "reasoning_effort") if k in body))
        if "response_format" in body:
            return httpx.Response(400, json={"error": "response_format not supported"})
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"reply": "تمام؟"}'}}]})

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            cfg = ProviderConfig("g", "https://g.example/v1", "k", "m", 10, 100, reasoning_effort="low")
            p = OpenAICompatProvider(cfg, client)
            assert "تمام" in await p.complete([{"role": "user", "content": "x"}], 0.4, 100)
            assert "تمام" in await p.complete([{"role": "user", "content": "y"}], 0.4, 100)
        # first call: rejected with options, retried without; second call: options no longer sent
        assert seen == [["reasoning_effort", "response_format"], [], []]

    run(scenario())


def test_signature_check():
    body = b'{"object":"page"}'
    good = "sha256=" + hmac.new(b"secret", body, hashlib.sha256).hexdigest()
    assert verify_signature("secret", body, good)
    assert not verify_signature("secret", body, "sha256=bad")
    assert not verify_signature("secret", body, None)


def test_webhook_verify_and_signed_post(knowledge_dir):
    settings = Settings(knowledge_dir=str(knowledge_dir), db_path=":memory:", verify_token="vt", app_secret="secret",
                        admin_token="adm", providers=[ProviderConfig("mock", "", "mock", "mock", 1000, 10**6)])
    app = create_app(settings)
    with TestClient(app) as client:
        r = client.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "vt", "hub.challenge": "42"})
        assert r.status_code == 200 and r.text == "42"
        assert client.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "no",
                                               "hub.challenge": "1"}).status_code == 403
        body = json.dumps({"object": "page", "entry": []}).encode()
        sig = "sha256=" + hmac.new(b"secret", body, hashlib.sha256).hexdigest()
        assert client.post("/webhook", content=body, headers={"x-hub-signature-256": sig}).status_code == 200
        assert client.post("/webhook", content=body, headers={"x-hub-signature-256": "sha256=x"}).status_code == 403
        assert client.get("/admin/stats", params={"token": "nope"}).status_code == 403
        assert client.get("/admin/stats", params={"token": "adm"}).status_code == 200
        assert client.get("/health").json()["ok"] is True


def test_admin_page_marks_a_lead_paid(knowledge_dir):
    settings = Settings(knowledge_dir=str(knowledge_dir), db_path=":memory:", admin_token="adm",
                        providers=[ProviderConfig("mock", "", "mock", "mock", 1000, 10**6)])
    app = create_app(settings)
    with TestClient(app) as client:
        login = client.get("/admin")
        assert login.status_code == 401 and "Admin token" in login.text
        assert client.post("/admin/login", data={"token": "nope"}).status_code == 401
        store = app.state.bot.store
        store.get_or_create("p-admin")
        store.update("p-admin", cell="C2", stage="awaiting_payment", last_customer_at=time.time())
        r = client.post("/admin/login", data={"token": "adm"}, follow_redirects=False)
        assert r.status_code == 303 and "parla_admin" in r.headers["set-cookie"]
        client.cookies.set("parla_admin", "adm")
        page = client.get("/admin")
        lead = hash_id("p-admin")
        assert page.status_code == 200 and "Funnel by ad cell" in page.text and lead in page.text
        r = client.post("/admin/mark", data={"lead": lead, "outcome": "paid"}, follow_redirects=False)
        assert r.status_code == 303
        assert store.get("p-admin")["stage"] == "paid"
        assert client.get("/admin/stats").json()["by_cell"][0]["paid"] == 1
        r = client.post("/admin/switch", data={"on": "0"}, follow_redirects=False)
        assert r.status_code == 303 and store.kv_get("paused") == "1"


def test_playground_chats_without_touching_the_live_bot(knowledge_dir):
    settings = Settings(knowledge_dir=str(knowledge_dir), db_path=":memory:", admin_token="adm",
                        providers=[ProviderConfig("mock", "", "mock", "mock", 1000, 10**6)])
    app = create_app(settings)
    with TestClient(app) as client:
        client.cookies.set("parla_admin", "adm")
        assert client.get("/playground").status_code == 200
        r = client.post("/playground/send", json={"chat": "t1", "text": "عايز أعرف سعر كتاب A2 – C2"}).json()
        assert r["messages"][0]["buttons"][0]["payload"] == "REASON_WORK"  # 5 Nov 2026: the motive first
        assert r["state"]["cell"] == "C2"
        r = client.post("/playground/send", json={"chat": "t1", "text": "غالي"}).json()
        assert r["ai"][0]["provider"] == "mock" and r["messages"][0]["text"] == "غالي؟"
        assert app.state.bot.store.get("t1") is None  # the live bot's memory is untouched
        assert client.post("/playground/reload").json()["reloaded"] is True
