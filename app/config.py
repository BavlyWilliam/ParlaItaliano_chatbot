"""Settings, read from environment variables (and a .env file when present)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:  # optional: load .env when python-dotenv is installed
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover
    pass

ROOT = Path(__file__).resolve().parent.parent

# Sensible defaults per provider name. Every value can be overridden with <NAME>_<FIELD>.
PROVIDER_DEFAULTS: dict[str, dict] = {
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "model": "gemini-3.1-flash-lite",
        # AI Studio → Rate limit (24 Oct 2026, free tier, Gemini 3.1 Flash Lite): 15 RPM, 250K TPM, 500 RPD.
        # The bot stops a little before Google does and moves on to the next provider (Groq).
        "rpm": 12,
        "rpd": 450,     # resets at midnight Pacific (10-11 AM Cairo)
    },
    "groq": {  # free plan: 30 RPM but only 8K tokens/min and 200K tokens/day; one reply here costs ~4K tokens
        "base_url": "https://api.groq.com/openai/v1",
        "model": "openai/gpt-oss-120b",
        "rpm": 2,
        "rpd": 45,
        "reasoning_effort": "low",
    },
    "openrouter": {  # ":free" models: 20 RPM; 50/day, or 1000/day once 10 credits were ever bought
        "base_url": "https://openrouter.ai/api/v1",
        "model": "",
        "rpm": 18,
        "rpd": 45,
    },
    "deepseek": {
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "rpm": 60,
        "rpd": 100000,
    },
    "ollama": {
        "base_url": "http://localhost:11434/v1",
        "model": "qwen3:8b",
        "rpm": 30,
        "rpd": 100000,
        "api_key": "ollama",
    },
    "mock": {"base_url": "", "model": "mock", "rpm": 1000, "rpd": 1000000, "api_key": "mock"},
}


def _env(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    return value if value not in (None, "") else default


def _bool(name: str, default: bool = False) -> bool:
    value = _env(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    value = _env(name)
    return int(value) if value is not None else default


def _float(name: str, default: float) -> float:
    value = _env(name)
    return float(value) if value is not None else default


def _list(name: str) -> list[str]:
    return [v.strip() for v in (_env(name, "") or "").split(",") if v.strip()]


def _path(name: str, default: Path) -> str:
    """Relative paths are taken from the project folder, wherever the bot is started from."""
    value = _env(name)
    if value is None or value == ":memory:":
        return value or str(default)
    path = Path(value)
    return str(path if path.is_absolute() else ROOT / path)


@dataclass
class ProviderConfig:
    name: str
    base_url: str
    api_key: str
    model: str
    rpm: int
    rpd: int
    timeout: float = 25.0
    reasoning_effort: str | None = None
    json_mode: bool = True


@dataclass
class Settings:
    # Meta
    verify_token: str = ""
    app_secret: str = ""
    app_id: str = ""
    page_id: str = ""
    page_access_token: str = ""
    graph_version: str = "v26.0"
    # Echoes from these apps never pause the bot (e.g. an ad greeting). /admin/stats lists the app ids it has seen.
    echo_ignore_app_ids: list[str] = field(default_factory=list)
    automation_echo_seconds: float = 15.0  # a Page message this soon after the customer's is an automation
    ad_cells: dict[str, str] = field(default_factory=dict)  # ad id -> C1..C5, from AD_CELLS="1202...:C1,..."
    # Instagram Direct through the same Page and app (webhook object "instagram"). Off until the Meta side is
    # set up and Business Suite's own Instagram auto-reply is turned off, so customers never get two greetings.
    instagram_enabled: bool = False
    ig_account_id: str = ""  # the Instagram professional account id (optional; its own events are ignored)

    # Behaviour
    live_mode: bool = False          # False = print messages instead of sending them to Meta
    # How the first reply sells (24 Oct 2026). "discovery": rapport first, then level and goal (one tap each),
    # then the offer with Prof. Marco, the sessions and the price; a customer who asks the price a second time
    # gets it at once. "price": the 17 Oct price card in the first reply.
    opener_style: str = "discovery"
    human_pause_hours: float = 12.0  # bot stays quiet in a chat after a person replies
    followups_enabled: bool = True
    followup_1_minutes: int = 120
    followup_2_minutes: int = 1200
    comments_enabled: bool = False
    comment_public_reply: bool = True
    comment_post_ids: list[str] = field(default_factory=list)  # empty = every post
    unanswered_alert_minutes: float = 15.0  # alert a person when a customer has waited this long for any reply
    # Catch-up (24 Oct 2026): every few minutes the bot reads the Messenger and Instagram inbox and answers any
    # chat where the customer wrote last, within Meta's 24 hours, with a message the bot never received (the PC
    # was off, the internet or ngrok dropped, or Meta didn't deliver the webhook).
    catchup_enabled: bool = True
    catchup_every_minutes: float = 2.0
    # A person took over a chat by replying from the inbox, the customer wrote again, and nobody answered for this
    # many minutes: the bot answers and takes the chat back until the person replies again (0 = never).
    person_reply_grace_minutes: float = 20.0
    # A chat with one of these Business Suite labels belongs to a person: the bot doesn't answer, follow up or step
    # in there until the label is removed. Meta doesn't tell apps who a chat is assigned to; a label it does tell.
    human_labels: list[str] = field(default_factory=lambda: ["Admin"])
    inbox_labels: bool = False              # mirror C1..C5 / Qualified / Price sent into Business Suite labels
    max_reply_chars: int = 500
    # Saving the free AI quota: wait this long after a message so a burst of 2-3 messages gets one AI reply,
    # and hand a chat to a person after this many AI replies in one day (0 = no cap).
    ai_wait_seconds: float = 0.0
    ai_per_chat_per_day: int = 10
    ai_max_wait_seconds: float = 45.0  # wait this long for a free AI slot before handing a chat to a person
    history_messages: int = 12
    temperature: float = 0.4
    max_output_tokens: int = 1000  # headroom for models that think before answering; replies stay short

    # Storage and admin
    db_path: str = str(ROOT / "data" / "bot.sqlite3")
    knowledge_dir: str = str(ROOT / "knowledge")
    admin_token: str = ""
    retention_days: int = 30

    # Alerts (optional)
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    providers: list[ProviderConfig] = field(default_factory=list)


def _provider_from_env(name: str) -> ProviderConfig:
    name = name.strip().lower()
    defaults = PROVIDER_DEFAULTS.get(name, {})
    prefix = name.upper()
    return ProviderConfig(
        name=name,
        base_url=_env(f"{prefix}_BASE_URL", defaults.get("base_url", "")) or "",
        api_key=_env(f"{prefix}_API_KEY", defaults.get("api_key", "")) or "",
        model=_env(f"{prefix}_MODEL", defaults.get("model", "")) or "",
        rpm=_int(f"{prefix}_RPM", defaults.get("rpm", 10)),
        rpd=_int(f"{prefix}_RPD", defaults.get("rpd", 200)),
        timeout=_float(f"{prefix}_TIMEOUT", 25.0),
        reasoning_effort=_env(f"{prefix}_REASONING_EFFORT", defaults.get("reasoning_effort")),
        json_mode=_bool(f"{prefix}_JSON_MODE", True),
    )


def load_settings() -> Settings:
    names = [n for n in (_env("LLM_PROVIDERS", "gemini") or "").split(",") if n.strip()]
    post_ids = _list("COMMENT_POST_IDS")
    return Settings(
        verify_token=_env("META_VERIFY_TOKEN", "") or "",
        app_secret=_env("META_APP_SECRET", "") or "",
        app_id=_env("META_APP_ID", "") or "",
        page_id=_env("META_PAGE_ID", "") or "",
        page_access_token=_env("META_PAGE_ACCESS_TOKEN", "") or "",
        graph_version=_env("META_GRAPH_VERSION", "v26.0") or "v26.0",
        echo_ignore_app_ids=_list("ECHO_IGNORE_APP_IDS"),
        automation_echo_seconds=_float("AUTOMATION_ECHO_SECONDS", 15.0),
        ad_cells=dict(pair.split(":", 1) for pair in _list("AD_CELLS") if ":" in pair),
        instagram_enabled=_bool("INSTAGRAM_ENABLED", False),
        ig_account_id=_env("META_IG_ACCOUNT_ID", "") or "",
        live_mode=_bool("LIVE_MODE", False),
        opener_style=(_env("OPENER_STYLE", "discovery") or "discovery").strip().lower(),
        human_pause_hours=_float("HUMAN_PAUSE_HOURS", 12.0),
        followups_enabled=_bool("FOLLOWUPS_ENABLED", True),
        followup_1_minutes=_int("FOLLOWUP_1_MINUTES", 120),
        followup_2_minutes=_int("FOLLOWUP_2_MINUTES", 1200),
        comments_enabled=_bool("COMMENTS_ENABLED", False),
        comment_public_reply=_bool("COMMENT_PUBLIC_REPLY", True),
        comment_post_ids=post_ids,
        unanswered_alert_minutes=_float("UNANSWERED_ALERT_MINUTES", 15.0),
        catchup_enabled=_bool("CATCHUP_ENABLED", True),
        catchup_every_minutes=_float("CATCHUP_EVERY_MINUTES", 2.0),
        person_reply_grace_minutes=_float("PERSON_REPLY_GRACE_MINUTES", 20.0),
        human_labels=_list("HUMAN_LABELS") if _env("HUMAN_LABELS") is not None else ["Admin"],
        inbox_labels=_bool("INBOX_LABELS", False),
        max_reply_chars=_int("MAX_REPLY_CHARS", 500),
        ai_wait_seconds=_float("AI_WAIT_SECONDS", 5.0),
        ai_per_chat_per_day=_int("AI_PER_CHAT_PER_DAY", 10),
        ai_max_wait_seconds=_float("AI_MAX_WAIT_SECONDS", 45.0),
        history_messages=_int("HISTORY_MESSAGES", 12),
        temperature=_float("LLM_TEMPERATURE", 0.4),
        max_output_tokens=_int("LLM_MAX_OUTPUT_TOKENS", 1000),
        db_path=_path("DB_PATH", ROOT / "data" / "bot.sqlite3"),
        knowledge_dir=_path("KNOWLEDGE_DIR", ROOT / "knowledge"),
        admin_token=_env("ADMIN_TOKEN", "") or "",
        retention_days=_int("RETENTION_DAYS", 30),
        telegram_bot_token=_env("TELEGRAM_BOT_TOKEN", "") or "",
        telegram_chat_id=_env("TELEGRAM_CHAT_ID", "") or "",
        providers=[_provider_from_env(n) for n in names],
    )


def config_problems(settings: Settings) -> list[str]:
    """What is missing before the bot can talk to real customers."""
    problems: list[str] = []
    if settings.live_mode:
        for attr, label in [
            ("verify_token", "META_VERIFY_TOKEN"),
            ("app_secret", "META_APP_SECRET"),
            ("app_id", "META_APP_ID"),
            ("page_id", "META_PAGE_ID"),
            ("page_access_token", "META_PAGE_ACCESS_TOKEN"),
            ("admin_token", "ADMIN_TOKEN"),
        ]:
            if not getattr(settings, attr):
                problems.append(f"{label} is empty")
        if settings.admin_token and len(settings.admin_token) < 16:
            problems.append("ADMIN_TOKEN is too short: use at least 16 random characters")
    if not settings.providers:
        problems.append("LLM_PROVIDERS is empty")
    for p in settings.providers:
        if p.name != "mock" and not p.api_key:
            problems.append(f"{p.name.upper()}_API_KEY is empty")
        if p.name != "mock" and not p.model:
            problems.append(f"{p.name.upper()}_MODEL is empty")
    return problems
