from pathlib import Path

ROOT = Path(__file__).resolve().parent

FILES = {
    "requirements.txt": r'''fastapi>=0.115
uvicorn>=0.32
pydantic>=2.12
python-dotenv>=1.0
httpx>=0.27
pg8000>=1.31
''',

    "backend/config.py": r'''"""Ocozan backend configuration (SQLite locally, PostgreSQL when DATABASE_URL is set)."""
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

DEFAULT_MODELS = {"openai": "gpt-4o-mini", "gemini": "gemini-2.5-flash"}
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
    database_url: str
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
    def uses_postgres(self) -> bool:
        return self.database_url.startswith(("postgres://", "postgresql://"))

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
        database_url=_text("DATABASE_URL"),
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
        max_body_bytes=5_242_880,  # 5 MB to allow compressed photo uploads
    )


def startup_warnings(settings: Settings) -> list[str]:
    notes = []
    if settings.secret_key_ephemeral:
        notes.append(
            "SECRET_KEY is not set. A temporary key was generated, so all logins are lost on every restart."
        )
    elif len(settings.secret_key) < 32:
        notes.append("SECRET_KEY is shorter than 32 characters. Use a longer random value.")
    if settings.is_production and not settings.uses_postgres:
        notes.append(
            "DATABASE_URL is not set in production. Using local SQLite (ephemeral on Render Free restarts)."
        )
    if not settings.ai_api_key:
        notes.append(
            "AI_API_KEY is not set. The AI Concierge will answer HTTP 503 until you add AI_API_KEY."
        )
    elif settings.ai_provider not in SUPPORTED_AI_PROVIDERS:
        notes.append(f"AI_PROVIDER '{settings.ai_provider}' is not supported. Use 'openai' or 'gemini'.")
    elif not settings.ai_model:
        notes.append("AI_MODEL is invalid. The AI Concierge is disabled until it is fixed.")
    if settings.is_production and not settings.cookie_secure:
        notes.append("APP_ENV=production but COOKIE_SECURE is false. Serve over HTTPS and set COOKIE_SECURE=true.")
    return notes
''',

    "backend/database/connection.py": r'''"""Dual SQLite / PostgreSQL (pg8000) connection manager."""
import re
import sqlite3
import ssl
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Annotated, Any, Iterator
from urllib.parse import parse_qs, unquote, urlparse

import pg8000.dbapi
from fastapi import Depends

from ..config import get_settings

_INSERT_TARGET_RE = re.compile(r"^\s*INSERT\s+INTO\s+([a-zA-Z0-9_]+)", re.IGNORECASE)
_RETURNING_TABLES = {
    "users",
    "sessions",
    "properties",
    "inquiries",
    "ai_conversations",
    "audit_logs",
    "uploaded_media",
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def to_iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def now_iso() -> str:
    return to_iso(utcnow())


class DualRow:
    """Supports both integer indexing (row[0]) and column name access (row['id'])."""

    def __init__(self, values: tuple[Any, ...], columns: list[str]):
        self._values = values
        self._map = {col: val for col, val in zip(columns, values)}

    def __getitem__(self, key: int | str) -> Any:
        if isinstance(key, int):
            return self._values[key]
        return self._map[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self._map.get(key, default)


class PgCursorWrapper:
    def __init__(self, raw_cursor, lastrowid: int | None = None):
        self._cur = raw_cursor
        self.lastrowid = lastrowid
        self.rowcount = raw_cursor.rowcount
        self._cols = [d[0] for d in (raw_cursor.description or [])]

    def fetchone(self) -> DualRow | None:
        row = self._cur.fetchone()
        return DualRow(tuple(row), self._cols) if row is not None else None

    def fetchall(self) -> list[DualRow]:
        return [DualRow(tuple(r), self._cols) for r in self._cur.fetchall()]


def _translate_sql(sql: str) -> tuple[str, bool]:
    translated = sql.replace("?", "%s")
    translated = re.sub(r"\bLIKE\s+%s\s+ESCAPE\s+'\\\\'", r"ILIKE %s ESCAPE '\\'", translated)
    m = _INSERT_TARGET_RE.match(translated)
    wants_returning = False
    if m and m.group(1).lower() in _RETURNING_TABLES:
        up = translated.upper()
        if "ON CONFLICT" not in up and "RETURNING" not in up:
            translated = translated.rstrip().rstrip(";") + " RETURNING id"
            wants_returning = True
    return translated, wants_returning


class PgConnectionWrapper:
    is_postgres = True

    def __init__(self, raw_conn):
        self._conn = raw_conn
        self._conn.autocommit = True

    def execute(self, sql: str, params: tuple | list = ()) -> PgCursorWrapper:
        translated, wants_returning = _translate_sql(sql)
        cur = self._conn.cursor()
        cur.execute(translated, tuple(params))
        last_id = None
        if wants_returning:
            row = cur.fetchone()
            if row:
                last_id = row[0]
            return PgCursorWrapper(cur, lastrowid=last_id)
        return PgCursorWrapper(cur)

    def executescript(self, script: str) -> None:
        for stmt in script.split(";"):
            cleaned = stmt.strip()
            if cleaned:
                cur = self._conn.cursor()
                cur.execute(cleaned)

    def close(self) -> None:
        self._conn.close()


def _open_pg_connection(database_url: str) -> PgConnectionWrapper:
    parsed = urlparse(database_url)
    query = parse_qs(parsed.query)
    sslmode = (query.get("sslmode", ["require"])[0] or "require").lower()
    ssl_ctx = None if sslmode == "disable" else ssl.create_default_context()

    raw = pg8000.dbapi.connect(
        user=unquote(parsed.username or ""),
        password=unquote(parsed.password or ""),
        host=parsed.hostname or "localhost",
        port=parsed.port or 5432,
        database=(parsed.path or "").lstrip("/") or "postgres",
        ssl_context=ssl_ctx,
        timeout=15,
    )
    return PgConnectionWrapper(raw)


def connect(path: str | None = None):
    settings = get_settings()
    if path is None and settings.uses_postgres:
        return _open_pg_connection(settings.database_url)

    conn = sqlite3.connect(
        path or settings.database_path,
        timeout=5.0,
        isolation_level=None,
        check_same_thread=False,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


@contextmanager
def transaction(conn) -> Iterator[Any]:
    begin_sql = "BEGIN" if getattr(conn, "is_postgres", False) else "BEGIN IMMEDIATE"
    conn.execute(begin_sql)
    try:
        yield conn
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    else:
        conn.execute("COMMIT")


def get_db() -> Iterator[Any]:
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


DbConn = Annotated[Any, Depends(get_db)]
''',

    "backend/database/schema.py": r'''"""Normalized schema + indexes for both SQLite (local) and PostgreSQL (Neon/cloud)."""
from ..config import get_settings
from .connection import now_iso

DEFAULT_SYSTEM_PROMPT = (
    "You are the Ocozan AI Concierge, a calm and concise assistant for Ocozan, a luxury residential and "
    "apartment brand. Answer only from the Ocozan inventory and site information provided to you. If the "
    "answer is not in that information, say you do not have it and suggest the contact form. Never invent "
    "prices, availability, addresses, amenities or policies. Keep answers under 120 words."
)

SQLITE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name     TEXT NOT NULL,
    email         TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    password_salt TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'staff', 'admin')),
    is_active     INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash  TEXT NOT NULL UNIQUE,
    expires_at  TEXT NOT NULL,
    revoked_at  TEXT,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS properties (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    title          TEXT NOT NULL,
    slug           TEXT NOT NULL UNIQUE,
    city           TEXT NOT NULL,
    neighborhood   TEXT NOT NULL DEFAULT '',
    property_type  TEXT NOT NULL DEFAULT 'apartment',
    price          REAL NOT NULL CHECK (price > 0),
    bedrooms       INTEGER NOT NULL CHECK (bedrooms >= 0),
    bathrooms      REAL NOT NULL CHECK (bathrooms >= 0),
    sqft           REAL NOT NULL CHECK (sqft > 0),
    status         TEXT NOT NULL DEFAULT 'available' CHECK (status IN ('available', 'reserved', 'sold')),
    description    TEXT NOT NULL DEFAULT '',
    amenities_json TEXT NOT NULL DEFAULT '[]',
    images_json    TEXT NOT NULL DEFAULT '[]',
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS uploaded_media (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    filename     TEXT NOT NULL,
    content_type TEXT NOT NULL,
    data_b64     TEXT NOT NULL,
    size_bytes   INTEGER NOT NULL CHECK (size_bytes > 0),
    uploaded_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS inquiries (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    property_id  INTEGER REFERENCES properties(id) ON DELETE SET NULL,
    user_id      INTEGER REFERENCES users(id) ON DELETE SET NULL,
    full_name    TEXT NOT NULL,
    email        TEXT NOT NULL,
    phone        TEXT,
    inquiry_type TEXT NOT NULL DEFAULT 'general',
    message      TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'contacted', 'scheduled', 'closed')),
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ai_conversations (
    id                           INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id                   TEXT NOT NULL,
    user_id                      INTEGER REFERENCES users(id) ON DELETE SET NULL,
    user_message                 TEXT NOT NULL,
    ai_reply                     TEXT,
    referenced_property_ids_json TEXT NOT NULL DEFAULT '[]',
    latency_ms                   INTEGER NOT NULL DEFAULT 0,
    estimated_cost_usd           REAL NOT NULL DEFAULT 0,
    status_code                  INTEGER NOT NULL DEFAULT 200,
    created_at                   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ai_settings (
    id                     INTEGER PRIMARY KEY CHECK (id = 1),
    system_prompt          TEXT NOT NULL,
    monthly_budget_cap_usd REAL NOT NULL CHECK (monthly_budget_cap_usd >= 0),
    rate_limit_per_min     INTEGER NOT NULL CHECK (rate_limit_per_min >= 1),
    updated_at             TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    action        TEXT NOT NULL,
    target_type   TEXT,
    target_id     TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
CREATE INDEX IF NOT EXISTS idx_users_role ON users(role);
CREATE INDEX IF NOT EXISTS idx_sessions_token_hash ON sessions(token_hash);
CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_expires_at ON sessions(expires_at);
CREATE INDEX IF NOT EXISTS idx_properties_status_city_price ON properties(status, city, price);
CREATE INDEX IF NOT EXISTS idx_properties_bedrooms ON properties(bedrooms);
CREATE INDEX IF NOT EXISTS idx_properties_created_at ON properties(created_at);
CREATE INDEX IF NOT EXISTS idx_inquiries_status_created ON inquiries(status, created_at);
CREATE INDEX IF NOT EXISTS idx_inquiries_property_id ON inquiries(property_id);
CREATE INDEX IF NOT EXISTS idx_ai_conv_session_created ON ai_conversations(session_id, created_at);
CREATE INDEX IF NOT EXISTS idx_ai_conv_created_at ON ai_conversations(created_at);
CREATE INDEX IF NOT EXISTS idx_audit_created_at ON audit_logs(created_at);
"""

PG_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id            SERIAL PRIMARY KEY,
    full_name     TEXT NOT NULL,
    email         TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    password_salt TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'staff', 'admin')),
    is_active     INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    id          SERIAL PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash  TEXT NOT NULL UNIQUE,
    expires_at  TEXT NOT NULL,
    revoked_at  TEXT,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS properties (
    id             SERIAL PRIMARY KEY,
    title          TEXT NOT NULL,
    slug           TEXT NOT NULL UNIQUE,
    city           TEXT NOT NULL,
    neighborhood   TEXT NOT NULL DEFAULT '',
    property_type  TEXT NOT NULL DEFAULT 'apartment',
    price          DOUBLE PRECISION NOT NULL CHECK (price > 0),
    bedrooms       INTEGER NOT NULL CHECK (bedrooms >= 0),
    bathrooms      DOUBLE PRECISION NOT NULL CHECK (bathrooms >= 0),
    sqft           DOUBLE PRECISION NOT NULL CHECK (sqft > 0),
    status         TEXT NOT NULL DEFAULT 'available' CHECK (status IN ('available', 'reserved', 'sold')),
    description    TEXT NOT NULL DEFAULT '',
    amenities_json TEXT NOT NULL DEFAULT '[]',
    images_json    TEXT NOT NULL DEFAULT '[]',
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS uploaded_media (
    id           SERIAL PRIMARY KEY,
    filename     TEXT NOT NULL,
    content_type TEXT NOT NULL,
    data_b64     TEXT NOT NULL,
    size_bytes   INTEGER NOT NULL CHECK (size_bytes > 0),
    uploaded_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS inquiries (
    id           SERIAL PRIMARY KEY,
    property_id  INTEGER REFERENCES properties(id) ON DELETE SET NULL,
    user_id      INTEGER REFERENCES users(id) ON DELETE SET NULL,
    full_name    TEXT NOT NULL,
    email        TEXT NOT NULL,
    phone        TEXT,
    inquiry_type TEXT NOT NULL DEFAULT 'general',
    message      TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'contacted', 'scheduled', 'closed')),
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ai_conversations (
    id                           SERIAL PRIMARY KEY,
    session_id                   TEXT NOT NULL,
    user_id                      INTEGER REFERENCES users(id) ON DELETE SET NULL,
    user_message                 TEXT NOT NULL,
    ai_reply                     TEXT,
    referenced_property_ids_json TEXT NOT NULL DEFAULT '[]',
    latency_ms                   INTEGER NOT NULL DEFAULT 0,
    estimated_cost_usd           DOUBLE PRECISION NOT NULL DEFAULT 0,
    status_code                  INTEGER NOT NULL DEFAULT 200,
    created_at                   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ai_settings (
    id                     INTEGER PRIMARY KEY CHECK (id = 1),
    system_prompt          TEXT NOT NULL,
    monthly_budget_cap_usd DOUBLE PRECISION NOT NULL CHECK (monthly_budget_cap_usd >= 0),
    rate_limit_per_min     INTEGER NOT NULL CHECK (rate_limit_per_min >= 1),
    updated_at             TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id            SERIAL PRIMARY KEY,
    actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    action        TEXT NOT NULL,
    target_type   TEXT,
    target_id     TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
CREATE INDEX IF NOT EXISTS idx_users_role ON users(role);
CREATE INDEX IF NOT EXISTS idx_sessions_token_hash ON sessions(token_hash);
CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_expires_at ON sessions(expires_at);
CREATE INDEX IF NOT EXISTS idx_properties_status_city_price ON properties(status, city, price);
CREATE INDEX IF NOT EXISTS idx_properties_bedrooms ON properties(bedrooms);
CREATE INDEX IF NOT EXISTS idx_properties_created_at ON properties(created_at);
CREATE INDEX IF NOT EXISTS idx_inquiries_status_created ON inquiries(status, created_at);
CREATE INDEX IF NOT EXISTS idx_inquiries_property_id ON inquiries(property_id);
CREATE INDEX IF NOT EXISTS idx_ai_conv_session_created ON ai_conversations(session_id, created_at);
CREATE INDEX IF NOT EXISTS idx_ai_conv_created_at ON ai_conversations(created_at);
CREATE INDEX IF NOT EXISTS idx_audit_created_at ON audit_logs(created_at);
"""


def _migrate_sqlite_users_for_staff(conn) -> None:
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='users'").fetchone()
    if row and "'staff'" not in (row[0] or ""):
        conn.execute("PRAGMA foreign_keys = OFF;")
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute("""
                CREATE TABLE users_new (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    full_name     TEXT NOT NULL,
                    email         TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    password_hash TEXT NOT NULL,
                    password_salt TEXT NOT NULL,
                    role          TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'staff', 'admin')),
                    is_active     INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
                    created_at    TEXT NOT NULL,
                    updated_at    TEXT NOT NULL
                )
            """)
            conn.execute(
                "INSERT INTO users_new (id, full_name, email, password_hash, password_salt, role, is_active, created_at, updated_at) "
                "SELECT id, full_name, email, password_hash, password_salt, role, is_active, created_at, updated_at FROM users"
            )
            conn.execute("DROP TABLE users")
            conn.execute("ALTER TABLE users_new RENAME TO users")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_users_email ON users(email)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_users_role ON users(role)")
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.execute("PRAGMA foreign_keys = ON;")


def init_db(conn) -> None:
    settings = get_settings()
    if getattr(conn, "is_postgres", False):
        conn.executescript(PG_SCHEMA_SQL)
        conn.execute(
            "INSERT INTO ai_settings (id, system_prompt, monthly_budget_cap_usd, rate_limit_per_min, updated_at) "
            "VALUES (1, ?, ?, ?, ?) ON CONFLICT (id) DO NOTHING",
            (DEFAULT_SYSTEM_PROMPT, settings.ai_budget_default_usd, settings.ai_default_rate_per_min, now_iso()),
        )
        return

    conn.executescript(SQLITE_SCHEMA_SQL)
    _migrate_sqlite_users_for_staff(conn)
    conn.execute(
        "INSERT OR IGNORE INTO ai_settings "
        "(id, system_prompt, monthly_budget_cap_usd, rate_limit_per_min, updated_at) VALUES (1, ?, ?, ?, ?)",
        (DEFAULT_SYSTEM_PROMPT, settings.ai_budget_default_usd, settings.ai_default_rate_per_min, now_iso()),
    )
    conn.execute("PRAGMA user_version = 2")
''',

    "backend/database/repositories.py": r'''"""Data access layer: parameterized queries compatible with both SQLite and PostgreSQL."""
import json
import re
from datetime import timedelta

from ..config import get_settings
from .connection import now_iso, to_iso, utcnow

_FORBIDDEN_AUDIT_KEYS = ("password", "hash", "salt", "token", "secret", "api_key", "authorization")


def escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def page_window(page: int, page_size: int, max_size: int = 200) -> tuple[int, int, int]:
    page = max(1, int(page))
    page_size = max(1, min(int(page_size), max_size))
    return page, page_size, (page - 1) * page_size


def _loads_list(text: str | None) -> list:
    try:
        data = json.loads(text or "[]")
    except ValueError:
        return []
    return data if isinstance(data, list) else []


def month_start_iso() -> str:
    return to_iso(utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0))


def reference_id(inquiry_id: int) -> str:
    return f"OCZ-{inquiry_id:06d}"


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:80] or "residence"


# ---------------------------------------------------------------- users
def _user(row) -> dict:
    return {
        "id": row["id"],
        "name": row["full_name"],
        "email": row["email"],
        "role": row["role"],
        "is_active": bool(row["is_active"]),
        "created_at": row["created_at"],
    }


_USER_COLUMNS = "id, full_name, email, role, is_active, created_at"


def get_user_auth_row(conn, email: str):
    return conn.execute(
        "SELECT id, full_name, email, role, is_active, created_at, password_hash, password_salt "
        "FROM users WHERE email = ?",
        (email,),
    ).fetchone()


def get_user(conn, user_id: int) -> dict | None:
    row = conn.execute("SELECT " + _USER_COLUMNS + " FROM users WHERE id = ?", (user_id,)).fetchone()
    return _user(row) if row else None


def create_user(conn, full_name: str, email: str, password_hash: str, password_salt: str, role: str = "user") -> dict:
    ts = now_iso()
    cur = conn.execute(
        "INSERT INTO users (full_name, email, password_hash, password_salt, role, is_active, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
        (full_name, email, password_hash, password_salt, role, ts, ts),
    )
    return get_user(conn, cur.lastrowid)


def list_users(conn, page: int, page_size: int) -> tuple[list[dict], int]:
    page, page_size, offset = page_window(page, page_size)
    total = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    rows = conn.execute(
        "SELECT " + _USER_COLUMNS + " FROM users ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
        (page_size, offset),
    ).fetchall()
    return [_user(r) for r in rows], total


def set_user_active(conn, user_id: int, active: bool) -> None:
    conn.execute("UPDATE users SET is_active = ?, updated_at = ? WHERE id = ?", (1 if active else 0, now_iso(), user_id))


def set_user_role(conn, user_id: int, role: str) -> None:
    conn.execute("UPDATE users SET role = ?, updated_at = ? WHERE id = ?", (role, now_iso(), user_id))


# ---------------------------------------------------------------- sessions
def insert_session(conn, user_id: int, token_hash: str, expires_at: str) -> None:
    conn.execute(
        "INSERT INTO sessions (user_id, token_hash, expires_at, created_at) VALUES (?, ?, ?, ?)",
        (user_id, token_hash, expires_at, now_iso()),
    )


def find_user_by_token_hash(conn, token_hash: str) -> dict | None:
    row = conn.execute(
        "SELECT u.id, u.full_name, u.email, u.role, u.is_active, u.created_at "
        "FROM sessions s JOIN users u ON u.id = s.user_id "
        "WHERE s.token_hash = ? AND s.revoked_at IS NULL AND s.expires_at > ? AND u.is_active = 1",
        (token_hash, now_iso()),
    ).fetchone()
    return _user(row) if row else None


def revoke_session(conn, token_hash: str) -> None:
    conn.execute(
        "UPDATE sessions SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL", (now_iso(), token_hash)
    )


def revoke_user_sessions(conn, user_id: int) -> int:
    cur = conn.execute(
        "UPDATE sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL", (now_iso(), user_id)
    )
    return cur.rowcount


def purge_old_sessions(conn) -> None:
    cutoff = to_iso(utcnow() - timedelta(days=1))
    conn.execute("DELETE FROM sessions WHERE expires_at < ? OR (revoked_at IS NOT NULL AND revoked_at < ?)", (cutoff, cutoff))


# ---------------------------------------------------------------- media uploads
def create_media(conn, *, filename: str, content_type: str, data_b64: str, size_bytes: int, uploaded_by: int | None) -> int:
    cur = conn.execute(
        "INSERT INTO uploaded_media (filename, content_type, data_b64, size_bytes, uploaded_by, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (filename, content_type, data_b64, size_bytes, uploaded_by, now_iso()),
    )
    return cur.lastrowid


def get_media(conn, media_id: int) -> dict | None:
    row = conn.execute(
        "SELECT id, filename, content_type, data_b64, size_bytes, created_at FROM uploaded_media WHERE id = ?",
        (media_id,),
    ).fetchone()
    if not row:
        return None
    return {
        "id": row["id"],
        "filename": row["filename"],
        "content_type": row["content_type"],
        "data_b64": row["data_b64"],
        "size_bytes": row["size_bytes"],
        "created_at": row["created_at"],
    }


# ---------------------------------------------------------------- properties
_PROPERTY_COLUMNS = {
    "title": "title",
    "neighborhood": "neighborhood",
    "city": "city",
    "property_type": "property_type",
    "price": "price",
    "bedrooms": "bedrooms",
    "bathrooms": "bathrooms",
    "area_sqft": "sqft",
    "status": "status",
    "description": "description",
}
_SORTS = {
    "newest": " ORDER BY created_at DESC, id DESC",
    "price_asc": " ORDER BY price ASC, id ASC",
    "price_desc": " ORDER BY price DESC, id DESC",
}


def _property(row) -> dict:
    return {
        "id": row["id"],
        "title": row["title"],
        "slug": row["slug"],
        "city": row["city"],
        "neighborhood": row["neighborhood"] or "",
        "property_type": row["property_type"],
        "price": float(row["price"]),
        "currency": get_settings().currency,
        "bedrooms": int(row["bedrooms"]),
        "bathrooms": float(row["bathrooms"]),
        "area_sqft": float(row["sqft"]),
        "status": row["status"],
        "description": row["description"] or "",
        "amenities": _loads_list(row["amenities_json"]),
        "images": _loads_list(row["images_json"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _bedroom_clause(bedrooms: int) -> str:
    return "bedrooms >= ?" if bedrooms >= 4 else "bedrooms = ?"


def list_properties(
    conn,
    *,
    city: str | None = None,
    bedrooms: int | None = None,
    max_price: float | None = None,
    property_type: str | None = None,
    q: str | None = None,
    sort: str = "newest",
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[dict], int]:
    clauses: list[str] = []
    params: list = []
    if city:
        like = "%" + escape_like(city) + "%"
        clauses.append("(city LIKE ? ESCAPE '\\' OR neighborhood LIKE ? ESCAPE '\\')")
        params += [like, like]
    if q:
        like = "%" + escape_like(q) + "%"
        clauses.append("(title LIKE ? ESCAPE '\\' OR city LIKE ? ESCAPE '\\' OR neighborhood LIKE ? ESCAPE '\\')")
        params += [like, like, like]
    if bedrooms is not None:
        clauses.append(_bedroom_clause(bedrooms))
        params.append(bedrooms)
    if max_price is not None:
        clauses.append("price <= ?")
        params.append(max_price)
    if property_type:
        clauses.append("property_type = ?")
        params.append(property_type.lower())
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    page, page_size, offset = page_window(page, page_size)
    total = conn.execute("SELECT COUNT(*) FROM properties" + where, params).fetchone()[0]
    rows = conn.execute(
        "SELECT * FROM properties" + where + _SORTS.get(sort, _SORTS["newest"]) + " LIMIT ? OFFSET ?",
        [*params, page_size, offset],
    ).fetchall()
    return [_property(r) for r in rows], total


def get_property(conn, property_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM properties WHERE id = ?", (property_id,)).fetchone()
    return _property(row) if row else None


def unique_slug(conn, title: str, exclude_id: int | None = None) -> str:
    base = slugify(title)
    candidate, n = base, 2
    while True:
        row = conn.execute("SELECT id FROM properties WHERE slug = ?", (candidate,)).fetchone()
        if row is None or (exclude_id is not None and row["id"] == exclude_id):
            return candidate
        candidate = f"{base}-{n}"
        n += 1


def create_property(conn, data: dict) -> dict:
    ts = now_iso()
    cur = conn.execute(
        "INSERT INTO properties (title, slug, city, neighborhood, property_type, price, bedrooms, bathrooms, sqft, "
        "status, description, amenities_json, images_json, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            data["title"], unique_slug(conn, data["title"]), data["city"], data.get("neighborhood", ""),
            data.get("property_type", "apartment"), data["price"], data["bedrooms"], data["bathrooms"],
            data["area_sqft"], data.get("status", "available"), data.get("description", ""),
            json.dumps(data.get("amenities", [])), json.dumps(data.get("images", [])), ts, ts,
        ),
    )
    return get_property(conn, cur.lastrowid)


def update_property(conn, property_id: int, changes: dict) -> dict | None:
    sets: list[str] = []
    params: list = []
    for key, value in changes.items():
        if key in _PROPERTY_COLUMNS:
            sets.append(_PROPERTY_COLUMNS[key] + " = ?")
            params.append(value)
        elif key == "images":
            sets.append("images_json = ?")
            params.append(json.dumps(value))
        elif key == "amenities":
            sets.append("amenities_json = ?")
            params.append(json.dumps(value))
    if sets:
        sets.append("updated_at = ?")
        params += [now_iso(), property_id]
        conn.execute("UPDATE properties SET " + ", ".join(sets) + " WHERE id = ?", params)
    return get_property(conn, property_id)


def delete_property(conn, property_id: int) -> bool:
    return conn.execute("DELETE FROM properties WHERE id = ?", (property_id,)).rowcount > 0


def ai_candidates(
    conn, *, bedrooms: int | None, property_type: str | None, max_price: float | None, tokens: list[str], limit: int = 6
) -> list[dict]:
    clauses = ["status != 'sold'"]
    params: list = []
    if bedrooms is not None:
        clauses.append(_bedroom_clause(bedrooms))
        params.append(bedrooms)
    if property_type:
        clauses.append("property_type = ?")
        params.append(property_type)
    if max_price is not None:
        clauses.append("price <= ?")
        params.append(max_price)
    if tokens:
        groups = []
        for token in tokens[:6]:
            like = "%" + escape_like(token) + "%"
            groups.append(
                "(title LIKE ? ESCAPE '\\' OR city LIKE ? ESCAPE '\\' OR neighborhood LIKE ? ESCAPE '\\' "
                "OR description LIKE ? ESCAPE '\\')"
            )
            params += [like, like, like, like]
        clauses.append("(" + " OR ".join(groups) + ")")
    rows = conn.execute(
        "SELECT * FROM properties WHERE " + " AND ".join(clauses) + " ORDER BY created_at DESC, id DESC LIMIT ?",
        [*params, limit],
    ).fetchall()
    return [_property(r) for r in rows]


# ---------------------------------------------------------------- inquiries
def _inquiry(row) -> dict:
    return {
        "id": row["id"],
        "reference_id": reference_id(row["id"]),
        "name": row["full_name"],
        "email": row["email"],
        "phone": row["phone"],
        "inquiry_type": row["inquiry_type"],
        "message": row["message"],
        "status": row["status"],
        "property_id": row["property_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def create_inquiry(conn, *, full_name, email, phone, inquiry_type, message, property_id, user_id) -> dict:
    ts = now_iso()
    cur = conn.execute(
        "INSERT INTO inquiries (property_id, user_id, full_name, email, phone, inquiry_type, message, status, "
        "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'new', ?, ?)",
        (property_id, user_id, full_name, email, phone, inquiry_type, message, ts, ts),
    )
    return get_inquiry(conn, cur.lastrowid)


def get_inquiry(conn, inquiry_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM inquiries WHERE id = ?", (inquiry_id,)).fetchone()
    return _inquiry(row) if row else None


def list_inquiries(conn, status: str | None, page: int, page_size: int) -> tuple[list[dict], int]:
    page, page_size, offset = page_window(page, page_size)
    where, params = ("", [])
    if status:
        where, params = " WHERE status = ?", [status]
    total = conn.execute("SELECT COUNT(*) FROM inquiries" + where, params).fetchone()[0]
    rows = conn.execute(
        "SELECT * FROM inquiries" + where + " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
        [*params, page_size, offset],
    ).fetchall()
    return [_inquiry(r) for r in rows], total


def update_inquiry_status(conn, inquiry_id: int, status: str) -> dict | None:
    conn.execute("UPDATE inquiries SET status = ?, updated_at = ? WHERE id = ?", (status, now_iso(), inquiry_id))
    return get_inquiry(conn, inquiry_id)


# ---------------------------------------------------------------- AI
def get_ai_settings(conn) -> dict:
    row = conn.execute(
        "SELECT system_prompt, monthly_budget_cap_usd, rate_limit_per_min, updated_at FROM ai_settings WHERE id = 1"
    ).fetchone()
    return {
        "system_prompt": row["system_prompt"],
        "monthly_budget_usd": float(row["monthly_budget_cap_usd"]),
        "rate_limit_per_minute": int(row["rate_limit_per_min"]),
        "updated_at": row["updated_at"],
    }


_AI_SETTING_COLUMNS = {
    "system_prompt": "system_prompt",
    "monthly_budget_usd": "monthly_budget_cap_usd",
    "rate_limit_per_minute": "rate_limit_per_min",
}


def update_ai_settings(conn, changes: dict) -> dict:
    sets, params = [], []
    for key, value in changes.items():
        if key in _AI_SETTING_COLUMNS:
            sets.append(_AI_SETTING_COLUMNS[key] + " = ?")
            params.append(value)
    if sets:
        sets.append("updated_at = ?")
        params.append(now_iso())
        conn.execute("UPDATE ai_settings SET " + ", ".join(sets) + " WHERE id = 1", params)
    return get_ai_settings(conn)


def insert_ai_conversation(
    conn, *, session_id, user_id, user_message, ai_reply, property_ids, latency_ms, cost_usd, status_code
) -> None:
    conn.execute(
        "INSERT INTO ai_conversations (session_id, user_id, user_message, ai_reply, referenced_property_ids_json, "
        "latency_ms, estimated_cost_usd, status_code, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (session_id, user_id, user_message, ai_reply, json.dumps(property_ids), latency_ms, cost_usd, status_code, now_iso()),
    )


def recent_turns(conn, session_id: str, limit: int = 3) -> list[tuple[str, str]]:
    rows = conn.execute(
        "SELECT user_message, ai_reply FROM ai_conversations "
        "WHERE session_id = ? AND status_code = 200 AND ai_reply IS NOT NULL ORDER BY id DESC LIMIT ?",
        (session_id, limit),
    ).fetchall()
    return [(r["user_message"], r["ai_reply"]) for r in reversed(rows)]


def month_ai_spend(conn) -> float:
    return float(
        conn.execute(
            "SELECT COALESCE(SUM(estimated_cost_usd), 0) FROM ai_conversations WHERE created_at >= ?", (month_start_iso(),)
        ).fetchone()[0]
    )


_AI_STATUS = {200: "ok", 429: "rate limited", 503: "unavailable"}


def list_ai_logs(conn, page: int, page_size: int) -> tuple[list[dict], int]:
    page, page_size, offset = page_window(page, page_size)
    total = conn.execute("SELECT COUNT(*) FROM ai_conversations").fetchone()[0]
    rows = conn.execute(
        "SELECT id, session_id, user_message, latency_ms, estimated_cost_usd, status_code, created_at "
        "FROM ai_conversations ORDER BY id DESC LIMIT ? OFFSET ?",
        (page_size, offset),
    ).fetchall()
    items = [
        {
            "id": r["id"],
            "created_at": r["created_at"],
            "query": r["user_message"],
            "latency_ms": int(r["latency_ms"]),
            "cost_usd": float(r["estimated_cost_usd"]),
            "status_code": int(r["status_code"]),
            "status": _AI_STATUS.get(r["status_code"], "error"),
        }
        for r in rows
    ]
    return items, total


# ---------------------------------------------------------------- stats + audit
def admin_stats(conn) -> dict:
    scalar = lambda sql, params=(): conn.execute(sql, params).fetchone()[0]  # noqa: E731
    start = month_start_iso()
    avg_latency = scalar(
        "SELECT AVG(latency_ms) FROM ai_conversations WHERE created_at >= ? AND status_code = 200", (start,)
    )
    recent = conn.execute(
        "SELECT full_name, email, inquiry_type, status, created_at FROM inquiries ORDER BY created_at DESC, id DESC LIMIT 5"
    ).fetchall()
    return {
        "total_properties": int(scalar("SELECT COUNT(*) FROM properties")),
        "new_inquiries": int(scalar("SELECT COUNT(*) FROM inquiries WHERE status = 'new'")),
        "registered_users": int(scalar("SELECT COUNT(*) FROM users")),
        "ai_conversations": int(scalar("SELECT COUNT(*) FROM ai_conversations")),
        "ai_avg_latency_ms": round(float(avg_latency)) if avg_latency is not None else None,
        "ai_cost_usd_month": round(
            float(scalar("SELECT COALESCE(SUM(estimated_cost_usd), 0) FROM ai_conversations WHERE created_at >= ?", (start,))),
            6,
        ),
        "recent_inquiries": [
            {
                "name": r["full_name"], "email": r["email"], "inquiry_type": r["inquiry_type"],
                "status": r["status"], "created_at": r["created_at"],
            }
            for r in recent
        ],
    }


def write_audit(conn, actor_id: int | None, action: str, target_type: str | None = None,
                target_id=None, metadata: dict | None = None) -> None:
    safe = {k: v for k, v in (metadata or {}).items() if not any(f in k.lower() for f in _FORBIDDEN_AUDIT_KEYS)}
    conn.execute(
        "INSERT INTO audit_logs (actor_user_id, action, target_type, target_id, metadata_json, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (actor_id, action, target_type, None if target_id is None else str(target_id), json.dumps(safe)[:2000], now_iso()),
    )
''',

    "backend/auth/dependencies.py": r'''"""FastAPI dependencies enforcing strict RBAC (user vs staff vs admin)."""
from typing import Annotated

from fastapi import Depends, HTTPException, Request

from ..database.connection import DbConn
from . import sessions


def extract_token(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    scheme, _, value = header.partition(" ")
    if scheme.lower() == "bearer" and value.strip():
        return value.strip()
    return request.cookies.get(sessions.COOKIE_NAME)


def get_optional_user(request: Request, conn: DbConn) -> dict | None:
    return sessions.resolve_session(conn, extract_token(request))


def get_current_user(user: Annotated[dict | None, Depends(get_optional_user)]) -> dict:
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.", headers={"WWW-Authenticate": "Bearer"})
    return user


def require_staff_or_admin(user: Annotated[dict, Depends(get_current_user)]) -> dict:
    if user["role"] not in {"admin", "staff"}:
        raise HTTPException(status_code=403, detail="Staff or administrator access required.")
    return user


def require_admin(user: Annotated[dict, Depends(get_current_user)]) -> dict:
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Administrator access required.")
    return user


OptionalUser = Annotated[dict | None, Depends(get_optional_user)]
CurrentUser = Annotated[dict, Depends(get_current_user)]
StaffOrAdminUser = Annotated[dict, Depends(require_staff_or_admin)]
AdminUser = Annotated[dict, Depends(require_admin)]
''',

    "backend/schemas/models.py": r'''"""Strict Pydantic v2 request schemas."""
import re
from typing import Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator

from ..auth.security import is_valid_email, normalize_email

_SAFE_IMAGE_RE = re.compile(r"^(https?://|/api/media/\d+$)", re.IGNORECASE)


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True, str_strip_whitespace=True)


class SignupRequest(_StrictModel):
    full_name: str = Field(min_length=2, max_length=120, validation_alias=AliasChoices("full_name", "name"))
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)
    confirm_password: str | None = Field(default=None, max_length=256)

    @field_validator("email")
    @classmethod
    def check_email(cls, v: str) -> str:
        email = normalize_email(v)
        if not is_valid_email(email):
            raise ValueError("Please provide a valid email address.")
        return email


class LoginRequest(_StrictModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)

    @field_validator("email")
    @classmethod
    def clean_email(cls, v: str) -> str:
        return normalize_email(v)


def _validate_images(items: list[str]) -> list[str]:
    cleaned = []
    for url in items:
        u = (url or "").strip()
        if not u:
            continue
        if not _SAFE_IMAGE_RE.match(u):
            raise ValueError("Images must be http(s) URLs or uploaded Ocozan media paths.")
        cleaned.append(u)
    return cleaned


class PropertyCreate(_StrictModel):
    title: str = Field(min_length=2, max_length=180)
    city: str = Field(min_length=2, max_length=100)
    neighborhood: str = Field(default="", max_length=120)
    property_type: str = Field(default="apartment", max_length=50)
    price: float = Field(gt=0, le=1_000_000_000)
    bedrooms: int = Field(ge=0, le=50)
    bathrooms: float = Field(ge=0, le=50)
    area_sqft: float = Field(gt=0, le=5_000_000, validation_alias=AliasChoices("area_sqft", "sqft"))
    status: Literal["available", "reserved", "sold"] = "available"
    description: str = Field(default="", max_length=5000)
    amenities: list[str] = Field(default_factory=list, max_length=50)
    images: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("images")
    @classmethod
    def check_images(cls, items: list[str]) -> list[str]:
        return _validate_images(items)


class PropertyUpdate(_StrictModel):
    title: str | None = Field(default=None, min_length=2, max_length=180)
    city: str | None = Field(default=None, min_length=2, max_length=100)
    neighborhood: str | None = Field(default=None, max_length=120)
    property_type: str | None = Field(default=None, max_length=50)
    price: float | None = Field(default=None, gt=0, le=1_000_000_000)
    bedrooms: int | None = Field(default=None, ge=0, le=50)
    bathrooms: float | None = Field(default=None, ge=0, le=50)
    area_sqft: float | None = Field(default=None, gt=0, le=5_000_000, validation_alias=AliasChoices("area_sqft", "sqft"))
    status: Literal["available", "reserved", "sold"] | None = None
    description: str | None = Field(default=None, max_length=5000)
    amenities: list[str] | None = Field(default=None, max_length=50)
    images: list[str] | None = Field(default=None, max_length=20)

    @field_validator("images")
    @classmethod
    def check_images(cls, items: list[str] | None) -> list[str] | None:
        return None if items is None else _validate_images(items)


class MediaUploadRequest(_StrictModel):
    filename: str = Field(min_length=1, max_length=180)
    data_base64: str = Field(min_length=10, max_length=4_500_000)


class InquiryCreate(_StrictModel):
    full_name: str = Field(min_length=2, max_length=120, validation_alias=AliasChoices("full_name", "name"))
    email: str = Field(min_length=3, max_length=254)
    phone: str | None = Field(default=None, max_length=40)
    inquiry_type: str = Field(default="general", max_length=60)
    message: str = Field(min_length=3, max_length=3000)
    property_id: int | None = Field(default=None, ge=1)

    @field_validator("email")
    @classmethod
    def check_email(cls, v: str) -> str:
        email = normalize_email(v)
        if not is_valid_email(email):
            raise ValueError("Please provide a valid email address.")
        return email


class InquiryStatusUpdate(_StrictModel):
    status: Literal["new", "contacted", "scheduled", "closed"]


class UserUpdateRequest(_StrictModel):
    is_active: bool | None = None
    role: Literal["user", "staff"] | None = None


class AIChatRequest(_StrictModel):
    message: str = Field(min_length=1, max_length=1500)
    session_id: str = Field(default="default", min_length=1, max_length=120)


class AISettingsUpdate(_StrictModel):
    system_prompt: str | None = Field(default=None, min_length=10, max_length=4000)
    monthly_budget_usd: float | None = Field(default=None, ge=0, le=100_000)
    rate_limit_per_minute: int | None = Field(default=None, ge=1, le=600)
''',

    "backend/routes/public_routes.py": r'''"""Public API routes: health, properties, media serving, inquiries, AI Concierge."""
import base64

from fastapi import APIRouter, HTTPException, Query, Request, Response

from ..auth.dependencies import OptionalUser
from ..config import get_settings
from ..database import repositories as repo
from ..database.connection import DbConn, transaction
from ..schemas.models import AIChatRequest, InquiryCreate
from ..services import ai_service, cache
from ..services.rate_limiter import check_rate_limit, get_client_ip

router = APIRouter(prefix="/api", tags=["public"])


@router.get("/health")
def health(conn: DbConn):
    conn.execute("SELECT 1").fetchone()
    settings = get_settings()
    return {
        "status": "ok",
        "database": "postgresql" if settings.uses_postgres else "sqlite",
        "ai_configured": settings.ai_configured,
    }


@router.get("/media/{media_id}")
def serve_media(media_id: int, conn: DbConn):
    media = repo.get_media(conn, media_id)
    if not media:
        raise HTTPException(status_code=404, detail="Image not found.")
    raw = base64.b64decode(media["data_b64"])
    return Response(
        content=raw,
        media_type=media["content_type"],
        headers={
            "Cache-Control": "public, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/properties")
def get_properties(
    conn: DbConn,
    city: str | None = None,
    bedrooms: int | None = Query(default=None, ge=0),
    max_price: float | None = Query(default=None, gt=0),
    property_type: str | None = None,
    q: str | None = None,
    sort: str = "newest",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
):
    cache_key = f"props:{city}:{bedrooms}:{max_price}:{property_type}:{q}:{sort}:{page}:{page_size}"
    cached = cache.get(cache_key)
    if cached is not None:
        return {**cached, "cached": True}

    items, total = repo.list_properties(
        conn,
        city=city,
        bedrooms=bedrooms,
        max_price=max_price,
        property_type=property_type,
        q=q,
        sort=sort,
        page=page,
        page_size=page_size,
    )
    payload = {"items": items, "total": total, "page": page, "page_size": page_size}
    cache.set(cache_key, payload, ttl_seconds=30.0)
    return {**payload, "cached": False}


@router.get("/properties/{property_id}")
def get_property_detail(property_id: int, conn: DbConn):
    prop = repo.get_property(conn, property_id)
    if not prop:
        raise HTTPException(status_code=404, detail="Residence not found.")
    return prop


@router.post("/inquiries", status_code=201)
def submit_inquiry(payload: InquiryCreate, request: Request, conn: DbConn, user: OptionalUser):
    settings = get_settings()
    check_rate_limit("inquiry", get_client_ip(request), settings.rate_inquiry_per_min)

    if payload.property_id is not None and repo.get_property(conn, payload.property_id) is None:
        raise HTTPException(status_code=404, detail="Referenced residence not found.")

    with transaction(conn):
        inq = repo.create_inquiry(
            conn,
            full_name=payload.full_name,
            email=payload.email,
            phone=payload.phone,
            inquiry_type=payload.inquiry_type,
            message=payload.message,
            property_id=payload.property_id,
            user_id=user["id"] if user else None,
        )
        repo.write_audit(conn, user["id"] if user else None, "inquiry.created", "inquiry", inq["id"])

    cache.invalidate_prefix("admin:stats")
    return inq


@router.post("/ai/chat")
async def ai_chat(payload: AIChatRequest, request: Request, conn: DbConn, user: OptionalUser):
    ai_cfg = repo.get_ai_settings(conn)
    try:
        check_rate_limit("ai_chat", get_client_ip(request), ai_cfg["rate_limit_per_minute"])
    except HTTPException:
        with transaction(conn):
            repo.insert_ai_conversation(
                conn,
                session_id=payload.session_id,
                user_id=user["id"] if user else None,
                user_message=payload.message,
                ai_reply=None,
                property_ids=[],
                latency_ms=0,
                cost_usd=0.0,
                status_code=429,
            )
        raise

    return await ai_service.handle_chat(
        conn,
        message=payload.message,
        session_id=payload.session_id,
        user_id=user["id"] if user else None,
    )
''',

    "backend/routes/admin_routes.py": r'''"""Protected Staff & Administrator routes.

- StaffOrAdminUser: overview, add/edit residences, upload media, view/update inquiries.
- AdminUser ONLY: delete residences, manage users & Make Staff, AI logs & AI settings.
"""
import base64
import binascii

from fastapi import APIRouter, HTTPException, Query

from ..auth import sessions
from ..auth.dependencies import AdminUser, StaffOrAdminUser
from ..database import repositories as repo
from ..database.connection import DbConn, transaction
from ..schemas.models import (
    AISettingsUpdate,
    InquiryStatusUpdate,
    MediaUploadRequest,
    PropertyCreate,
    PropertyUpdate,
    UserUpdateRequest,
)
from ..services import cache

router = APIRouter(prefix="/api/admin", tags=["admin"])

_MAX_IMAGE_BYTES = 3 * 1024 * 1024  # 3 MB max


def _detect_image_mime(raw: bytes) -> str | None:
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return None


@router.get("/stats")
def get_stats(actor: StaffOrAdminUser, conn: DbConn):
    key = "admin:stats"
    cached = cache.get(key)
    if cached is None:
        cached = repo.admin_stats(conn)
        cache.set(key, cached, ttl_seconds=30.0)
    data = dict(cached)
    if actor["role"] != "admin":
        data.pop("ai_cost_usd_month", None)
    return {**data, "cached": True}


@router.post("/media", status_code=201)
def upload_media(payload: MediaUploadRequest, actor: StaffOrAdminUser, conn: DbConn):
    b64 = payload.data_base64.split(",", 1)[-1].strip()
    try:
        raw = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=422, detail="Invalid base64 image payload.")

    if len(raw) == 0 or len(raw) > _MAX_IMAGE_BYTES:
        raise HTTPException(status_code=422, detail="Image must be under 3 MB.")

    mime = _detect_image_mime(raw)
    if not mime:
        raise HTTPException(status_code=422, detail="Only JPEG, PNG, and WebP images are allowed.")

    clean_b64 = base64.b64encode(raw).decode("ascii")
    with transaction(conn):
        media_id = repo.create_media(
            conn,
            filename=payload.filename[:120],
            content_type=mime,
            data_b64=clean_b64,
            size_bytes=len(raw),
            uploaded_by=actor["id"],
        )
        repo.write_audit(conn, actor["id"], "media.uploaded", "media", media_id, {"size": len(raw)})

    return {"id": media_id, "url": f"/api/media/{media_id}", "content_type": mime, "size_bytes": len(raw)}


@router.get("/properties")
def admin_list_properties(
    actor: StaffOrAdminUser,
    conn: DbConn,
    q: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
):
    items, total = repo.list_properties(conn, q=q, page=page, page_size=page_size)
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.post("/properties", status_code=201)
def admin_create_property(payload: PropertyCreate, actor: StaffOrAdminUser, conn: DbConn):
    with transaction(conn):
        prop = repo.create_property(conn, payload.model_dump())
        repo.write_audit(conn, actor["id"], "property.created", "property", prop["id"], {"title": prop["title"]})
    cache.invalidate_prefix("props:")
    cache.invalidate_prefix("admin:stats")
    return prop


def _update_prop(property_id: int, payload: PropertyUpdate, actor: dict, conn) -> dict:
    changes = payload.model_dump(exclude_unset=True)
    if repo.get_property(conn, property_id) is None:
        raise HTTPException(status_code=404, detail="Residence not found.")
    with transaction(conn):
        updated = repo.update_property(conn, property_id, changes)
        repo.write_audit(conn, actor["id"], "property.updated", "property", property_id, {"fields": list(changes.keys())})
    cache.invalidate_prefix("props:")
    cache.invalidate_prefix("admin:stats")
    return updated


@router.put("/properties/{property_id}")
def admin_put_property(property_id: int, payload: PropertyUpdate, actor: StaffOrAdminUser, conn: DbConn):
    return _update_prop(property_id, payload, actor, conn)


@router.patch("/properties/{property_id}")
def admin_patch_property(property_id: int, payload: PropertyUpdate, actor: StaffOrAdminUser, conn: DbConn):
    return _update_prop(property_id, payload, actor, conn)


@router.delete("/properties/{property_id}")
def admin_delete_property(property_id: int, admin: AdminUser, conn: DbConn):
    with transaction(conn):
        deleted = repo.delete_property(conn, property_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Residence not found.")
        repo.write_audit(conn, admin["id"], "property.deleted", "property", property_id)
    cache.invalidate_prefix("props:")
    cache.invalidate_prefix("admin:stats")
    return {"ok": True, "id": property_id}


@router.get("/inquiries")
def admin_list_inquiries(
    actor: StaffOrAdminUser,
    conn: DbConn,
    status: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
):
    items, total = repo.list_inquiries(conn, status, page, page_size)
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.patch("/inquiries/{inquiry_id}")
def admin_update_inquiry(inquiry_id: int, payload: InquiryStatusUpdate, actor: StaffOrAdminUser, conn: DbConn):
    if repo.get_inquiry(conn, inquiry_id) is None:
        raise HTTPException(status_code=404, detail="Inquiry not found.")
    with transaction(conn):
        updated = repo.update_inquiry_status(conn, inquiry_id, payload.status)
        repo.write_audit(conn, actor["id"], "inquiry.status_updated", "inquiry", inquiry_id, {"status": payload.status})
    cache.invalidate_prefix("admin:stats")
    return updated


@router.get("/users")
def admin_list_users(
    admin: AdminUser,
    conn: DbConn,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
):
    items, total = repo.list_users(conn, page, page_size)
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.patch("/users/{user_id}")
def admin_update_user(user_id: int, payload: UserUpdateRequest, admin: AdminUser, conn: DbConn):
    target = repo.get_user(conn, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")

    if user_id == admin["id"]:
        raise HTTPException(status_code=400, detail="You cannot modify your own active admin account.")

    if payload.role is not None:
        if target["role"] == "admin":
            raise HTTPException(status_code=403, detail="Administrator role cannot be changed via API.")

    with transaction(conn):
        if payload.is_active is not None:
            repo.set_user_active(conn, user_id, payload.is_active)
            if not payload.is_active:
                sessions.revoke_all_user_sessions(conn, user_id)
            repo.write_audit(conn, admin["id"], "user.status_updated", "user", user_id, {"is_active": payload.is_active})

        if payload.role is not None:
            repo.set_user_role(conn, user_id, payload.role)
            if payload.role == "user":
                sessions.revoke_all_user_sessions(conn, user_id)
            repo.write_audit(conn, admin["id"], "user.role_updated", "user", user_id, {"role": payload.role})

    cache.invalidate_prefix("admin:stats")
    return repo.get_user(conn, user_id)


@router.get("/ai-logs")
def admin_ai_logs(
    admin: AdminUser,
    conn: DbConn,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
):
    items, total = repo.list_ai_logs(conn, page, page_size)
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/ai-settings")
def admin_get_ai_settings(admin: AdminUser, conn: DbConn):
    return repo.get_ai_settings(conn)


@router.patch("/ai-settings")
def admin_update_ai_settings(payload: AISettingsUpdate, admin: AdminUser, conn: DbConn):
    changes = payload.model_dump(exclude_unset=True)
    with transaction(conn):
        updated = repo.update_ai_settings(conn, changes)
        repo.write_audit(conn, admin["id"], "ai.settings_updated", "ai_settings", 1, {"fields": list(changes.keys())})
    return updated
''',

    "admin.html": r'''<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Ocozan Admin</title><meta name="robots" content="noindex">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Cormorant+Garamond:wght@500;600&family=Plus+Jakarta+Sans:wght@400;500;600&display=swap" rel="stylesheet">
<style>
:root{--a:#F7F6F3;--t:#141413;--m:#646059;--l:#E6E3DC;--b:#8E7047;--g:#1E352F;--r:#9b2c2c}
*{box-sizing:border-box;margin:0}body{font:14px/1.55 'Plus Jakarta Sans',system-ui,sans-serif;color:var(--t);background:#fff;overflow-x:hidden}
h1,h2,h3,.logo{font-family:'Cormorant Garamond',Georgia,serif;font-weight:600;line-height:1.1}h2{font-size:2rem;margin-bottom:18px}h3{font-size:1.3rem}
[hidden]{display:none!important}a{color:inherit}.muted{color:var(--m)}
.btn{font:500 13px 'Plus Jakarta Sans',sans-serif;border:1px solid var(--t);background:#fff;color:var(--t);padding:9px 16px;border-radius:3px;cursor:pointer}.btn:hover{background:var(--a)}.btn.dark{background:var(--t);color:#fff}.btn.sm{padding:4px 10px}.btn.danger{border-color:var(--r);color:var(--r)}.btn.staff{border-color:var(--b);color:var(--b)}.btn:disabled{opacity:.45}
.btn:focus-visible,input:focus-visible,select:focus-visible,textarea:focus-visible{outline:2px solid var(--b);outline-offset:2px}
input,select,textarea{font:inherit;width:100%;padding:9px 11px;border:1px solid var(--l);border-radius:3px;background:#fff}label{display:block;font-size:12px;color:var(--m);margin-bottom:3px}.fld{margin-bottom:12px}
.note{padding:10px 12px;border-radius:3px;margin-top:10px}.note.e{background:#fbf5f5;color:var(--r)}.note.s{background:#eff4f1;color:var(--g)}
#gate{min-height:100vh;display:flex;align-items:center;justify-content:center;background:var(--a);padding:20px}
.gbox{background:#fff;border:1px solid var(--l);border-radius:6px;padding:36px;width:100%;max-width:420px}.gbox .logo{font-size:2rem}
.shield{background:var(--a);border-left:3px solid var(--g);padding:10px 12px;margin:14px 0 22px;color:var(--m)}
#app{display:grid;grid-template-columns:230px 1fr;min-height:100vh}
aside{border-right:1px solid var(--l);padding:24px 14px;position:sticky;top:0;height:100vh;background:#fff}aside .logo{font-size:1.7rem;padding:0 10px 20px}
aside button{display:block;width:100%;text-align:left;border:0;background:none;padding:10px;border-radius:3px;font:inherit;cursor:pointer;color:var(--m)}aside button.on{background:var(--a);color:var(--t);font-weight:600}
.top{display:flex;justify-content:flex-end;align-items:center;gap:14px;padding:12px 28px;border-bottom:1px solid var(--l);flex-wrap:wrap}
main{padding:28px;min-width:0}.pill{font-size:12px;border:1px solid var(--l);padding:2px 10px;border-radius:20px}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:#b9b4a8}.dot.on{background:#3f7a5e}.dot.off{background:var(--r)}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:16px;margin-bottom:24px}.kpi{border:1px solid var(--l);border-radius:4px;padding:18px;min-height:112px}.kpi b{display:block;font:600 2.4rem 'Cormorant Garamond',serif;color:var(--b)}
.box{min-height:280px}.sk{min-height:260px;border-radius:4px;background:linear-gradient(90deg,var(--a) 25%,#fff 50%,var(--a) 75%);background-size:200% 100%;animation:sh 1.4s infinite}.kpi.sk{min-height:112px}
@keyframes sh{to{background-position:-200% 0}}@media(prefers-reduced-motion:reduce){.sk{animation:none}}
.panel{min-height:260px;border:1px dashed var(--l);background:var(--a);border-radius:4px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:10px;text-align:center;padding:24px}.panel.bad{border-style:solid;border-color:#e4c9c9;background:#fbf5f5}
.tw{overflow-x:auto;border:1px solid var(--l);border-radius:4px}table{width:100%;border-collapse:collapse;min-width:640px}th,td{text-align:left;padding:10px 12px;border-bottom:1px solid var(--l);vertical-align:middle}th{background:var(--a);font-weight:600;font-size:12px}
.tools{display:flex;gap:10px;margin-bottom:14px;flex-wrap:wrap}.tools input,.tools select{max-width:260px}
.badge{font-size:12px;background:var(--a);border:1px solid var(--l);padding:1px 8px;border-radius:2px}.badge.g{background:var(--g);color:#fff;border-color:var(--g)}.badge.b{background:#f4efe6;color:var(--b);border-color:var(--b)}
#so{position:fixed;inset:0;background:rgba(20,20,19,.45);z-index:50;display:flex;justify-content:flex-end}#so>div{background:#fff;width:min(480px,100%);padding:26px;overflow:auto}
.upbox{border:1px dashed var(--b);background:var(--a);padding:12px;border-radius:4px;margin-bottom:12px}
.thumbs{display:flex;gap:8px;flex-wrap:wrap;margin-top:8px}.thumb{position:relative;width:72px;height:54px;border:1px solid var(--l);border-radius:3px;overflow:hidden;background:#fff}
.thumb img{width:100%;height:100%;object-fit:cover;display:block}
.thumb button{position:absolute;top:2px;right:2px;width:18px;height:18px;border:0;border-radius:50%;background:rgba(20,20,19,.75);color:#fff;font-size:11px;line-height:1;cursor:pointer}
@media(max-width:820px){#app{grid-template-columns:1fr}aside{position:static;height:auto;display:flex;flex-wrap:wrap;gap:4px;border-right:0;border-bottom:1px solid var(--l)}aside .logo{width:100%;padding-bottom:6px}aside button{width:auto}main{padding:16px}}
</style></head><body>

<div id="gate" hidden><div class="gbox"><span class="logo">Ocozan Admin</span>
<p class="shield">Server-verified administrator or staff credentials required.</p>
<form id="gf" novalidate><div class="fld"><label for="ge">Email</label><input id="ge" name="email" type="email" autocomplete="username"></div>
<div class="fld"><label for="gp">Password</label><input id="gp" name="password" type="password" autocomplete="current-password"></div>
<div class="fld"><label for="go">2FA code (if enabled for your account)</label><input id="go" name="otp_code" inputmode="numeric" maxlength="8" autocomplete="one-time-code"></div>
<button class="btn dark" style="width:100%">Sign in</button><div id="gm" aria-live="polite"></div></form>
<p style="margin-top:18px"><a href="home.html" class="muted">Back to public site</a></p></div></div>
<div id="boot" style="min-height:100vh;display:flex;align-items:center;justify-content:center" class="muted">Verifying session…</div>

<div id="app" hidden><aside><div class="logo">Ocozan</div>
<button data-t="overview" class="on">Overview</button><button data-t="properties">Residences</button><button data-t="inquiries">Inquiries</button><button data-t="users">Users and security</button><button data-t="ai">AI concierge</button></aside>
<div><div class="top"><span class="pill"><span class="dot" id="ad"></span> API: <span id="at">Checking</span></span><span id="role-badge" class="badge"></span><span id="who" class="muted"></span><a class="btn" href="home.html">View public site</a><button class="btn dark" id="lo">Log Out</button></div>
<main><div id="view"></div></main></div></div>
<div id="so" hidden></div>

<script>
const API_CONFIG={baseUrl:window.OCOZAN_API_BASE||"/api",timeoutMs:10000};
const API_BASE_URL=API_CONFIG.baseUrl;
let authToken=null;try{authToken=sessionStorage.getItem("ocozan_token")}catch(e){}
class ApiError extends Error{constructor(s,m,d){super(m);this.status=s;this.data=d}}
const STATUS_MSG={400:"The request was not valid.",401:"Invalid credentials or expired session.",403:"This account is not permitted.",404:"Not found.",409:"Conflict with existing data.",422:"Please check the highlighted details.",429:"Too many requests. Wait a moment and retry.",500:"The server hit a problem. Retry shortly."};
async function apiRequest(endpoint,opt={}){
 const c=new AbortController(),t=setTimeout(()=>c.abort(),opt.timeoutMs||API_CONFIG.timeoutMs),h={"Content-Type":"application/json"};
 if(authToken)h.Authorization="Bearer "+authToken;
 try{const r=await fetch(API_BASE_URL+endpoint,{method:opt.method||"GET",headers:h,credentials:"include",signal:c.signal,body:opt.body?JSON.stringify(opt.body):undefined});
  let d=null;try{d=await r.json()}catch(e){}
  if(!r.ok)throw new ApiError(r.status,(d&&typeof d.detail==="string"&&d.detail)||(d&&d.message)||STATUS_MSG[r.status]||"Request failed.",d);
  return d}
 catch(e){if(e instanceof ApiError)throw e;throw new ApiError(0,e.name==="AbortError"?"The request timed out.":"The Ocozan service is unreachable.")}
 finally{clearTimeout(t)}}
const errText=e=>{const d=e.data&&e.data.detail;return e.status===422&&Array.isArray(d)?d.map(x=>(x.loc?x.loc.slice(-1)+": ":"")+(x.msg||x.message)).join(" · "):e.message};
const setToken=t=>{authToken=t;try{t?sessionStorage.setItem("ocozan_token",t):sessionStorage.removeItem("ocozan_token")}catch(e){}};

const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)];
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const money=(n,c="USD")=>{try{return new Intl.NumberFormat("en-US",{style:"currency",currency:c,maximumFractionDigits:c==="USD"&&n<100?4:0}).format(n)}catch(e){return c+" "+n}};
const note=(el,k,t)=>{el.innerHTML=`<div class="note ${k}" role="${k==="e"?"alert":"status"}">${esc(t)}</div>`};
const ui={loading:(b,k)=>b.innerHTML=k==="kpi"?'<div class="kpi sk"></div>'.repeat(4):'<div class="sk"></div>',
 empty:(b,t,s)=>b.innerHTML=`<div class="panel"><h3>${esc(t)}</h3><p class="muted">${esc(s||"")}</p></div>`,
 error(b,e,retry){b.innerHTML=`<div class="panel bad" role="alert"><h3>${e.status===0?"Backend offline":"Could not load"}</h3><p>${esc(errText(e))}</p><button class="btn" type="button">Retry</button></div>`;b.querySelector("button").onclick=retry}};
const table=(cols,rows)=>`<div class="tw"><table><thead><tr>${cols.map(c=>`<th>${esc(c[0])}</th>`).join("")}</tr></thead><tbody>${rows.map(r=>`<tr>${cols.map(c=>`<td>${c[1](r)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
const fdate=s=>s?esc(new Date(s).toLocaleString()):"";
const canEnter=u=>u&&(u.role==="admin"||u.role==="staff");
const isAdmin=()=>ADMIN&&ADMIN.role==="admin";

let ADMIN=null;
async function boot(){$("#boot").hidden=false;$("#gate").hidden=true;$("#app").hidden=true;
 try{const u=await apiRequest("/auth/me");$("#boot").hidden=true;
  if(canEnter(u)){ADMIN=u;showApp()}else showGate("Signed in, but this account is not authorized for the portal.")}
 catch(e){$("#boot").hidden=true;showGate(e.status===401?"":e.status===403?"This account is not permitted to access this portal.":e.status===0?"The backend is unreachable, so credentials cannot be verified. Retry when online.":errText(e),e.status===0)}}
function showGate(msg,retry){$("#app").hidden=true;$("#gate").hidden=false;const m=$("#gm");msg?note(m,"e",msg):m.innerHTML="";
 if(retry){const b=document.createElement("button");b.className="btn";b.type="button";b.style.marginTop="10px";b.textContent="Retry";b.onclick=boot;m.appendChild(b)}}
$("#gf").onsubmit=async e=>{e.preventDefault();const v=Object.fromEntries(new FormData(e.target)),m=$("#gm");if(!v.otp_code)delete v.otp_code;
 if(!/^\S+@\S+\.\S+$/.test(v.email||"")||!v.password)return note(m,"e","Enter your email and password.");
 try{const d=await apiRequest("/auth/login",{method:"POST",body:v});if(d&&(d.access_token||d.token))setToken(d.access_token||d.token);
  const u=await apiRequest("/auth/me");
  if(!canEnter(u)){try{await apiRequest("/auth/logout",{method:"POST"})}catch(x){}setToken(null);return note(m,"e","Signed in, but this account is not staff or administrator.")}
  ADMIN=u;$("#gp").value="";showApp()}
 catch(er){note(m,"e",er.status===401?"Invalid credentials.":er.status===429?"Too many attempts. Wait a minute and retry.":errText(er))}};
$("#lo").onclick=async()=>{try{await apiRequest("/auth/logout",{method:"POST"})}catch(e){}setToken(null);ADMIN=null;showGate("")};

function showApp(){
 $("#gate").hidden=true;$("#app").hidden=false;
 $("#who").textContent=ADMIN.name||ADMIN.email;
 const rb=$("#role-badge");
 rb.textContent=isAdmin()?"Admin":"Staff (Protected)";
 rb.className="badge "+(isAdmin()?"g":"b");
 $('aside button[data-t="users"]').hidden=!isAdmin();
 $('aside button[data-t="ai"]').hidden=!isAdmin();
 go("overview");ping();
}
async function ping(){const s=(c,t)=>{$("#ad").className="dot "+c;$("#at").textContent=t};try{await apiRequest("/health");s("on","Connected")}catch(e){s("off","Offline")}}
const T={overview,properties,inquiries,users,ai};
function go(t){if((t==="users"||t==="ai")&&!isAdmin())t="overview";$$("aside button").forEach(b=>b.classList.toggle("on",b.dataset.t===t));$("#view").innerHTML="";T[t]($("#view"))}
$$("aside button").forEach(b=>b.onclick=()=>go(b.dataset.t));

async function overview(v){v.innerHTML='<h2>Overview</h2><div class="kpis" id="k"></div><div class="box" id="ob"></div>';const k=$("#k"),b=$("#ob");ui.loading(k,"kpi");ui.loading(b);
 try{const s=await apiRequest("/admin/stats");
  const cards=isAdmin()
   ?[["Total Residences",s.total_properties],["New Inquiries",s.new_inquiries],["Registered Users",s.registered_users],["AI Conversations",s.ai_conversations]]
   :[["Total Residences",s.total_properties],["New Inquiries",s.new_inquiries]];
  k.innerHTML=cards.map(x=>`<div class="kpi"><span class="muted">${x[0]}</span><b>${esc(x[1])}</b></div>`).join("");
  const rec=s.recent_inquiries||[];
  const aiLine=isAdmin()
   ?`<h3 style="margin-bottom:10px">AI usage this month</h3><p class="muted" style="margin-bottom:20px">Average latency ${esc(s.ai_avg_latency_ms??"n/a")} ms · Estimated cost ${money(s.ai_cost_usd_month??0)}</p>`
   :`<p class="muted" style="margin-bottom:20px">Staff access active — you can add or edit residences and manage client inquiries.</p>`;
  b.innerHTML=aiLine+`<h3 style="margin-bottom:10px">Recent inquiries</h3>`+(rec.length?table([["Name",r=>esc(r.name)],["Email",r=>esc(r.email)],["Type",r=>esc(r.inquiry_type)],["Status",r=>`<span class="badge">${esc(r.status)}</span>`],["Received",r=>fdate(r.created_at)]],rec):'<div class="panel"><h3>No inquiries yet</h3><p class="muted">New inquiries from the public site appear here.</p></div>')}
 catch(e){k.innerHTML="";ui.error(b,e,()=>overview(v))}}

async function properties(v){v.innerHTML='<h2>Residences</h2><div class="tools"><input id="ps" placeholder="Search residences" aria-label="Search"><button class="btn dark" id="pn">Add residence</button></div><div class="box" id="pb"></div>';
 let q="",rows=[];const b=$("#pb");
 const load=async()=>{ui.loading(b);try{const d=await apiRequest("/admin/properties"+(q?"?q="+encodeURIComponent(q):""));rows=d.items||[];
  if(!rows.length)return ui.empty(b,"No residences found","Add your first residence to publish it on the public site.");
  b.innerHTML=table([
   ["Title",r=>esc(r.title)],
   ["Location",r=>esc(r.neighborhood||r.city)],
   ["Price",r=>money(r.price,r.currency)],
   ["Beds",r=>esc(r.bedrooms)],
   ["Status",r=>`<span class="badge g">${esc(r.status)}</span>`],
   ["",r=>`<button class="btn sm" data-e="${esc(r.id)}">Edit</button>`+(isAdmin()?` <button class="btn sm danger" data-d="${esc(r.id)}">Delete</button>`:"")]
  ],rows)}
  catch(e){ui.error(b,e,load)}};
 let tm;$("#ps").oninput=e=>{clearTimeout(tm);tm=setTimeout(()=>{q=e.target.value.trim();load()},300)};
 $("#pn").onclick=()=>pform(null,load);
 b.onclick=async e=>{const ed=e.target.closest("[data-e]"),de=e.target.closest("[data-d]");
  if(ed)return pform(rows.find(r=>String(r.id)===ed.dataset.e),load);
  if(de&&isAdmin()){if(!de.dataset.sure){de.dataset.sure=1;de.textContent="Confirm delete";return}
   try{await apiRequest("/admin/properties/"+encodeURIComponent(de.dataset.d),{method:"DELETE"});load()}catch(er){de.textContent=errText(er)}}};
 load()}

function compressImage(file){
 return new Promise((resolve,reject)=>{
  const reader=new FileReader();
  reader.onerror=()=>reject(new Error("Could not read file."));
  reader.onload=()=>{
   const img=new Image();
   img.onerror=()=>reject(new Error("Invalid image file."));
   img.onload=()=>{
    const maxDim=1400;
    let w=img.width,h=img.height;
    if(w>maxDim||h>maxDim){if(w>=h){h=Math.round(h*(maxDim/w));w=maxDim}else{w=Math.round(w*(maxDim/h));h=maxDim}}
    const canvas=document.createElement("canvas");
    canvas.width=w;canvas.height=h;
    canvas.getContext("2d").drawImage(img,0,0,w,h);
    resolve(canvas.toDataURL("image/jpeg",0.84));
   };
   img.src=reader.result;
  };
  reader.readAsDataURL(file);
 });
}

function pform(p,done){p=p||{};const f=(n,l,t="text",x="")=>`<div class="fld"><label for="f_${n}">${l}</label><input id="f_${n}" name="${n}" type="${t}" value="${esc(x)}"></div>`;
 const so=$("#so");so.hidden=false;so.innerHTML=`<div><h3 style="margin-bottom:16px">${p.id?"Edit":"Add"} residence</h3><form id="pf" novalidate>${f("title","Title","text",p.title)}${f("neighborhood","Location (neighborhood)","text",p.neighborhood)}${f("city","City","text",p.city)}${f("price","Price","number",p.price)}${f("bedrooms","Bedrooms","number",p.bedrooms)}${f("bathrooms","Bathrooms","number",p.bathrooms)}${f("area_sqft","Area (sqft)","number",p.area_sqft)}
 <div class="fld"><label for="f_status">Status</label><select id="f_status" name="status">${["available","reserved","sold"].map(s=>`<option ${p.status===s?"selected":""}>${s}</option>`).join("")}</select></div>
 <div class="upbox"><label for="f_upload">Upload photos from Phone or PC</label><input id="f_upload" type="file" accept="image/jpeg,image/png,image/webp" multiple><div id="up_status" class="muted" style="font-size:12px;margin-top:4px"></div><div class="thumbs" id="f_thumbs"></div></div>
 <div class="fld"><label for="f_images">Image URLs (auto-filled on upload, or paste links)</label><textarea id="f_images" name="images" rows="3">${esc((p.images||[]).join("\n"))}</textarea></div>
 <div class="fld"><label for="f_description">Description</label><textarea id="f_description" name="description" rows="4">${esc(p.description)}</textarea></div>
 <button class="btn dark" id="psave">Save residence</button> <button class="btn" type="button" id="pc">Cancel</button><div id="pm"></div></form></div>`;
 const close=()=>{so.hidden=true;so.innerHTML=""};$("#pc").onclick=close;
 const ta=$("#f_images"),th=$("#f_thumbs"),ups=$("#up_status"),saveBtn=$("#psave");
 let uploading=0;

 const renderThumbs=()=>{
  const urls=ta.value.split("\n").map(s=>s.trim()).filter(Boolean);
  th.innerHTML=urls.map((u,idx)=>`<div class="thumb"><img src="${esc(u)}" alt="Preview"><button type="button" data-rm="${idx}" title="Remove">×</button></div>`).join("");
 };
 renderThumbs();
 ta.oninput=renderThumbs;
 th.onclick=e=>{const rm=e.target.closest("[data-rm]");if(!rm)return;const urls=ta.value.split("\n").map(s=>s.trim()).filter(Boolean);urls.splice(Number(rm.dataset.rm),1);ta.value=urls.join("\n");renderThumbs()};

 $("#f_upload").onchange=async e=>{
  const files=[...e.target.files];if(!files.length)return;
  uploading+=files.length;saveBtn.disabled=true;
  for(const file of files){
   ups.textContent=`Compressing & uploading ${file.name}...`;
   try{
    const dataUrl=await compressImage(file);
    const res=await apiRequest("/admin/media",{method:"POST",body:{filename:file.name,data_base64:dataUrl},timeoutMs:25000});
    const cur=ta.value.trim();ta.value=(cur?cur+"\n":"")+res.url;
    renderThumbs();
    ups.textContent="Photo uploaded & saved permanently.";
   }catch(er){note($("#pm"),"e",errText(er));ups.textContent=""}
   finally{uploading--}
  }
  if(uploading<=0){saveBtn.disabled=false;e.target.value=""}
 };

 $("#pf").onsubmit=async e=>{e.preventDefault();if(uploading>0)return;
  const v=Object.fromEntries(new FormData(e.target));["price","bedrooms","bathrooms","area_sqft"].forEach(k=>v[k]=Number(v[k]));
  v.images=v.images.split("\n").map(s=>s.trim()).filter(Boolean);if(!v.title?.trim())return note($("#pm"),"e","Title is required.");
  try{await apiRequest("/admin/properties"+(p.id?"/"+encodeURIComponent(p.id):""),{method:p.id?"PUT":"POST",body:v});close();done()}catch(er){note($("#pm"),"e",errText(er))}}}

async function inquiries(v){v.innerHTML='<h2>Inquiries and contact</h2><div class="tools"><select id="is" aria-label="Filter status"><option value="">All statuses</option><option>new</option><option>contacted</option><option>scheduled</option><option>closed</option></select></div><div class="box" id="ib"></div>';const b=$("#ib");
 const load=async()=>{ui.loading(b);try{const s=$("#is").value,d=await apiRequest("/admin/inquiries"+(s?"?status="+s:"")),rows=d.items||[];
  if(!rows.length)return ui.empty(b,"No inquiries","Nothing matches this filter yet.");
  b.innerHTML=table([["Name",r=>esc(r.name)],["Contact",r=>esc(r.email)+"<br>"+esc(r.phone||"")],["Type",r=>esc(r.inquiry_type)],["Message",r=>esc((r.message||"").slice(0,90))],["Reference",r=>esc(r.reference_id)],["Status",r=>`<select data-i="${esc(r.id)}">${["new","contacted","scheduled","closed"].map(s=>`<option ${r.status===s?"selected":""}>${s}</option>`).join("")}</select>`]],rows)}
  catch(e){ui.error(b,e,load)}};
 $("#is").onchange=load;
 b.onchange=async e=>{const s=e.target.closest("[data-i]");if(!s)return;s.disabled=true;try{await apiRequest("/admin/inquiries/"+encodeURIComponent(s.dataset.i),{method:"PATCH",body:{status:s.value}})}catch(er){load()}s.disabled=false};
 load()}

async function users(v){v.innerHTML='<h2>Users and security</h2><p class="muted" style="margin-bottom:14px">Only the administrator can grant Staff access (add/edit residences & inquiries; cannot delete or edit AI/users).</p><div class="box" id="ub"></div>';const b=$("#ub");
 const load=async()=>{ui.loading(b);try{const d=await apiRequest("/admin/users"),rows=d.items||[];if(!rows.length)return ui.empty(b,"No registered users","Accounts created on the public site appear here.");
  b.innerHTML=table([
   ["Name",r=>esc(r.name)],
   ["Email",r=>esc(r.email)],
   ["Role",r=>`<span class="badge ${r.role==="admin"?"g":r.role==="staff"?"b":""}">${esc(r.role)}</span>`],
   ["Account",r=>r.is_active?"Active":"Disabled"],
   ["Joined",r=>fdate(r.created_at)],
   ["",r=>{
    if(r.role==="admin"||r.id===ADMIN.id)return '<span class="muted" style="font-size:12px">Protected</span>';
    const nextRole=r.role==="staff"?"user":"staff";
    const staffBtn=`<button class="btn sm staff" data-r="${esc(r.id)}" data-role="${nextRole}">${r.role==="staff"?"Remove Staff":"Make Staff"}</button>`;
    const actBtn=`<button class="btn sm" data-u="${esc(r.id)}" data-on="${r.is_active?0:1}">${r.is_active?"Disable":"Enable"}</button>`;
    return staffBtn+" "+actBtn;
   }]
  ],rows)}
  catch(e){ui.error(b,e,load)}};
 b.onclick=async e=>{
  const rb=e.target.closest("[data-r]");
  if(rb){rb.disabled=true;try{await apiRequest("/admin/users/"+encodeURIComponent(rb.dataset.r),{method:"PATCH",body:{role:rb.dataset.role}});load()}catch(er){rb.textContent=errText(er)}return}
  const t=e.target.closest("[data-u]");if(!t)return;t.disabled=true;try{await apiRequest("/admin/users/"+encodeURIComponent(t.dataset.u),{method:"PATCH",body:{is_active:t.dataset.on==="1"}});load()}catch(er){t.textContent=errText(er)}
 };
 load()}

async function ai(v){v.innerHTML='<h2>AI concierge</h2><div class="box" id="as" style="margin-bottom:28px"></div><h3 style="margin-bottom:10px">Conversation audit log</h3><div class="box" id="al"></div>';const s=$("#as"),l=$("#al");
 const loadS=async()=>{ui.loading(s);try{const c=await apiRequest("/admin/ai-settings");
  s.innerHTML=`<form id="sf" novalidate style="max-width:640px"><div class="fld"><label for="sp">System prompt</label><textarea id="sp" name="system_prompt" rows="5">${esc(c.system_prompt)}</textarea></div><div style="display:grid;grid-template-columns:1fr 1fr;gap:12px"><div class="fld"><label for="sb">Monthly budget cap (USD)</label><input id="sb" name="monthly_budget_usd" type="number" min="0" step="0.01" value="${esc(c.monthly_budget_usd)}"></div><div class="fld"><label for="sr">Rate limit per minute</label><input id="sr" name="rate_limit_per_minute" type="number" min="1" value="${esc(c.rate_limit_per_minute)}"></div></div><button class="btn dark">Save settings</button><div id="sm"></div></form>`;
  $("#sf").onsubmit=async e=>{e.preventDefault();const x=Object.fromEntries(new FormData(e.target));x.monthly_budget_usd=Number(x.monthly_budget_usd);x.rate_limit_per_minute=Number(x.rate_limit_per_minute);
   try{await apiRequest("/admin/ai-settings",{method:"PATCH",body:x});note($("#sm"),"s","Settings saved.")}catch(er){note($("#sm"),"e",errText(er))}}}
  catch(e){ui.error(s,e,loadS)}};
 const loadL=async()=>{ui.loading(l);try{const d=await apiRequest("/admin/ai-logs"),rows=d.items||[];if(!rows.length)return ui.empty(l,"No conversations logged","Concierge exchanges appear here once visitors start chatting.");
  l.innerHTML=table([["Time",r=>fdate(r.created_at)],["Query",r=>esc((r.query||"").slice(0,100))],["Latency",r=>esc(r.latency_ms)+" ms"],["Est. cost",r=>money(r.cost_usd??0)],["Status",r=>`<span class="badge ${r.status_code===429?"":"g"}">${esc(r.status_code===429?"429 rate limited":r.status||r.status_code)}</span>`]],rows)}
  catch(e){ui.error(l,e,loadL)}};
 loadS();loadL()}

boot();
</script></body></html>
''',
}

for rel, content in FILES.items():
    p = ROOT / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content.lstrip("\n"), encoding="utf-8")
    print(f"[UPGRADED] {rel}")

print("\nOCOZAN v2 UPGRADE COMPLETE!")