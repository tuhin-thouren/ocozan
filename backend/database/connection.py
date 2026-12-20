"""SQLite connection management.

Each request gets its own short-lived connection (cheap in SQLite) configured with the
production PRAGMAs. Connections run in autocommit mode; writes use `transaction()` which
takes the write lock up front (BEGIN IMMEDIATE) so concurrent writers queue instead of
failing half way through.
"""
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Annotated, Iterator

from fastapi import Depends

from ..config import get_settings


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def to_iso(moment: datetime) -> str:
    """UTC ISO-8601 with a Z suffix. Same-format strings compare correctly as text."""
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def now_iso() -> str:
    return to_iso(utcnow())


def connect(path: str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(
        path or get_settings().database_path,
        timeout=5.0,
        isolation_level=None,        # autocommit; transactions are explicit
        check_same_thread=False,     # a request's connection may hop between worker threads
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    else:
        conn.execute("COMMIT")


def get_db() -> Iterator[sqlite3.Connection]:
    """FastAPI dependency: one connection per request."""
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


DbConn = Annotated[sqlite3.Connection, Depends(get_db)]
