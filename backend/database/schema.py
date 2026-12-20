"""Normalized schema + strategic indexes.

Written in portable SQL (types and constraints map directly to PostgreSQL later:
INTEGER PRIMARY KEY -> BIGSERIAL, TEXT timestamps -> TIMESTAMPTZ, *_json -> JSONB).

No users are ever seeded. Only the singleton `ai_settings` row is created when missing.
"""
import sqlite3

from ..config import get_settings
from .connection import now_iso

SCHEMA_VERSION = 1

DEFAULT_SYSTEM_PROMPT = (
    "You are the Ocozan AI Concierge, a calm and concise assistant for Ocozan, a luxury residential and "
    "apartment brand. Answer only from the Ocozan inventory and site information provided to you. If the "
    "answer is not in that information, say you do not have it and suggest the contact form. Never invent "
    "prices, availability, addresses, amenities or policies. Keep answers under 120 words."
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name     TEXT NOT NULL,
    email         TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    password_salt TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin')),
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
    id                          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id                  TEXT NOT NULL,
    user_id                     INTEGER REFERENCES users(id) ON DELETE SET NULL,
    user_message                TEXT NOT NULL,
    ai_reply                    TEXT,
    referenced_property_ids_json TEXT NOT NULL DEFAULT '[]',
    latency_ms                  INTEGER NOT NULL DEFAULT 0,
    estimated_cost_usd          REAL NOT NULL DEFAULT 0,
    status_code                 INTEGER NOT NULL DEFAULT 200,
    created_at                  TEXT NOT NULL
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


def init_db(conn: sqlite3.Connection) -> None:
    """Create tables/indexes if missing and seed the singleton AI settings row."""
    conn.executescript(SCHEMA_SQL)
    settings = get_settings()
    conn.execute(
        "INSERT OR IGNORE INTO ai_settings "
        "(id, system_prompt, monthly_budget_cap_usd, rate_limit_per_min, updated_at) VALUES (1, ?, ?, ?, ?)",
        (DEFAULT_SYSTEM_PROMPT, settings.ai_budget_default_usd, settings.ai_default_rate_per_min, now_iso()),
    )
    conn.execute("PRAGMA user_version = 1")  # keep in step with SCHEMA_VERSION (PRAGMA cannot bind parameters)
