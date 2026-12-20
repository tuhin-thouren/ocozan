"""Thread-safe in-memory TTL cache with prefix invalidation."""
import threading
import time
from typing import Any

_lock = threading.Lock()
_store: dict[str, tuple[float, Any]] = {}


def get(key: str) -> Any | None:
    now = time.monotonic()
    with _lock:
        entry = _store.get(key)
        if not entry:
            return None
        expires_at, value = entry
        if now >= expires_at:
            _store.pop(key, None)
            return None
        return value


def set(key: str, value: Any, ttl_seconds: float = 30.0) -> None:
    with _lock:
        _store[key] = (time.monotonic() + max(0.5, ttl_seconds), value)


def invalidate_prefix(prefix: str) -> None:
    with _lock:
        for k in [k for k in _store if k.startswith(prefix)]:
            _store.pop(k, None)


def clear() -> None:
    with _lock:
        _store.clear()
