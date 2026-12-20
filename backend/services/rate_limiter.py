"""In-memory sliding-window IP rate limiter."""
import threading
import time
from collections import deque

from fastapi import HTTPException, Request

from ..config import get_settings

_lock = threading.Lock()
_buckets: dict[str, deque[float]] = {}


def get_client_ip(request: Request) -> str:
    if get_settings().trust_proxy:
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def check_rate_limit(bucket: str, key: str, limit_per_min: int) -> None:
    limit = max(1, int(limit_per_min))
    now = time.monotonic()
    window_start = now - 60.0
    full_key = f"{bucket}:{key}"

    with _lock:
        dq = _buckets.setdefault(full_key, deque())
        while dq and dq[0] <= window_start:
            dq.popleft()
        if len(dq) >= limit:
            retry_after = max(1, int(60.0 - (now - dq[0])) + 1)
            raise HTTPException(
                status_code=429,
                detail=f"Too many requests. Please wait {retry_after} seconds and try again.",
                headers={"Retry-After": str(retry_after)},
            )
        dq.append(now)
