"""Opaque, DB-backed sessions.

The browser holds a random 32-byte token (HttpOnly cookie, or an Authorization: Bearer header
for API clients). The database holds only a keyed SHA-256 hash of it, with expiry and
revocation timestamps, so sessions can be killed instantly (logout, account suspension).
"""
import sqlite3
from datetime import timedelta

from fastapi import Response

from ..config import get_settings
from ..database import repositories as repo
from ..database.connection import to_iso, utcnow
from .security import hash_token, new_session_token

COOKIE_NAME = "ocozan_session"


def create_session(conn: sqlite3.Connection, user_id: int) -> str:
    """Create a session and return the raw token (shown to the client once, never stored)."""
    raw = new_session_token()
    expires = utcnow() + timedelta(hours=get_settings().session_ttl_hours)
    repo.insert_session(conn, user_id, hash_token(raw), to_iso(expires))
    return raw


def resolve_session(conn: sqlite3.Connection, raw_token: str | None) -> dict | None:
    """Return the active user for a token, or None if unknown, expired, revoked or suspended."""
    if not raw_token or len(raw_token) > 200:
        return None
    return repo.find_user_by_token_hash(conn, hash_token(raw_token))


def revoke_session(conn: sqlite3.Connection, raw_token: str | None) -> None:
    if raw_token:
        repo.revoke_session(conn, hash_token(raw_token))


def revoke_all_user_sessions(conn: sqlite3.Connection, user_id: int) -> int:
    return repo.revoke_user_sessions(conn, user_id)


def set_session_cookie(response: Response, raw_token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=COOKIE_NAME,
        value=raw_token,
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(
        key=COOKIE_NAME, path="/", httponly=True, samesite="lax", secure=get_settings().cookie_secure
    )
