"""Ocozan backend configuration.

Everything is read from environment variables (optionally via a `.env` file in the
project root). No secret has a hard-coded default: a missing SECRET_KEY becomes a
random per-process key (with a loud warning) and a missing AI_API_KEY simply keeps the
AI Concierge honestly disabled.
"""
import logging
import os
import re
import secrets
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

logger = logging.getLogger("ocozan.config")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

DEFAULT_MODELS = {"openai": "gpt-4o-mini", "gemini": "gemini-2.0-flash"}
SUPPORTED_AI_PROVIDERS = tuple(DEFAULT_MODELS)
_MODEL_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")


def _text(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _flag(name: str, default: bool = False) -> bool:
    raw = _text(name)
    return default if not raw else raw.lower() in {"1", "true", "yes", "on"}


def _number(name: str, default, cast=float, minimum=None):
    raw = _text(name)
    if not raw:
        return default
    try:
        value = cast(raw)
    except ValueError:
        logger.warning("Ignoring invalid %s=%r; using %s.", name, raw, default)
        return default
    if minimum is not None and value < minimum:
        logger.warning("Ignoring %s=%r (minimum %s); using %s.", name, raw, minimum, default)
        return default
    return value


def _origins() -> tuple[str, ...]:
    raw = _text("CORS_ORIGINS", "http://localhost:8000,http://127.0.0.1:8000")
    cleaned = []
    for item in raw.split(","):
        item = item.strip().rstrip("/")
        if not item:
            continue
        if item == "*":
            logger.warning("CORS_ORIGINS contains '*'; ignored because credentials are enabled.")
            continue
        cleaned.append(item)
    return tuple(cleaned)


@dataclass(frozen=True)
class Settings:
    app_env: str
    project_root: Path
    home_html: Path
    admin_html: Path
    database_path: str
    secret_key: str
    secret_key_ephemeral: bool
    session_ttl_hours: int
    cookie_secure: bool
    cors_origins: tuple[str, ...]
    trust_proxy: bool
    currency: str
    ai_provider: str
    ai_api_key: str
    ai_model: str
    ai_base_url: str
    ai_timeout_seconds: float
    ai_budget_default_usd: float
    ai_price_in_per_m: float
    ai_price_out_per_m: float
    ai_default_rate_per_min: int
    rate_login_per_min: int
    rate_signup_per_min: int
    rate_inquiry_per_min: int
    max_body_bytes: int

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def ai_configured(self) -> bool:
        return bool(self.ai_api_key) and bool(self.ai_model) and self.ai_provider in SUPPORTED_AI_PROVIDERS


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    secret = _text("SECRET_KEY")
    ephemeral = not secret
    if ephemeral:
        secret = secrets.token_urlsafe(48)

    provider = _text("AI_PROVIDER", "openai").lower()
    model = _text("AI_MODEL") or DEFAULT_MODELS.get(provider, "")
    if model and not _MODEL_RE.match(model):
        logger.warning("AI_MODEL contains unsupported characters; AI disabled until fixed.")
        model = ""

    db_path = _text("DATABASE_PATH", "ocozan.db")
    if not os.path.isabs(db_path):
        db_path = str(PROJECT_ROOT / db_path)

    return Settings(
        app_env=_text("APP_ENV", "development").lower(),
        project_root=PROJECT_ROOT,
        home_html=PROJECT_ROOT / "home.html",
        admin_html=PROJECT_ROOT / "admin.html",
        database_path=db_path,
        secret_key=secret,
        secret_key_ephemeral=ephemeral,
        session_ttl_hours=_number("SESSION_TTL_HOURS", 168, int, 1),
        cookie_secure=_flag("COOKIE_SECURE", False),
        cors_origins=_origins(),
        trust_proxy=_flag("TRUST_PROXY", False),
        currency=(_text("CURRENCY", "USD").upper()[:3] or "USD"),
        ai_provider=provider,
        ai_api_key=_text("AI_API_KEY"),
        ai_model=model,
        ai_base_url=(_text("AI_BASE_URL") or "https://api.openai.com/v1").rstrip("/"),
        ai_timeout_seconds=_number("AI_TIMEOUT_SECONDS", 30.0, float, 3),
        ai_budget_default_usd=_number("MAX_MONTHLY_AI_BUDGET_USD", 20.0, float, 0),
        ai_price_in_per_m=_number("AI_PRICE_INPUT_PER_M", 0.15, float, 0),
        ai_price_out_per_m=_number("AI_PRICE_OUTPUT_PER_M", 0.60, float, 0),
        ai_default_rate_per_min=20,
        rate_login_per_min=_number("RATE_LOGIN_PER_MIN", 5, int, 1),
        rate_signup_per_min=_number("RATE_SIGNUP_PER_MIN", 5, int, 1),
        rate_inquiry_per_min=_number("RATE_INQUIRY_PER_MIN", 5, int, 1),
        max_body_bytes=262_144,
    )


def startup_warnings(settings: Settings) -> list[str]:
    """Human-readable configuration problems, shown clearly at startup."""
    notes = []
    if settings.secret_key_ephemeral:
        notes.append(
            "SECRET_KEY is not set. A temporary key was generated, so all logins are lost on every restart. "
            "Add SECRET_KEY to .env (see .env.example)."
        )
    elif len(settings.secret_key) < 32:
        notes.append("SECRET_KEY is shorter than 32 characters. Use a longer random value.")
    if not settings.ai_api_key:
        notes.append(
            "AI_API_KEY is not set. The AI Concierge will answer HTTP 503 until you add AI_API_KEY to .env."
        )
    elif settings.ai_provider not in SUPPORTED_AI_PROVIDERS:
        notes.append(f"AI_PROVIDER '{settings.ai_provider}' is not supported. Use 'openai' or 'gemini'.")
    elif not settings.ai_model:
        notes.append("AI_MODEL is invalid. The AI Concierge is disabled until it is fixed.")
    if settings.is_production and not settings.cookie_secure:
        notes.append("APP_ENV=production but COOKIE_SECURE is false. Serve over HTTPS and set COOKIE_SECURE=true.")
    return notes
