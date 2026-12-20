"""Dual SQLite / PostgreSQL (pg8000) connection manager."""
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
