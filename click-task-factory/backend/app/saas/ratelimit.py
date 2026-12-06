"""Small sliding-window rate limiter.

State is per process. With several API processes behind a load balancer the
effective limit is multiplied by the process count; that is documented in
SECURITY.md (a shared store such as Redis is the production upgrade).
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

_LOCK = threading.Lock()
_HITS: dict[str, deque] = defaultdict(deque)


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def check(key: str, limit: int, window_s: float) -> None:
    now = time.monotonic()
    with _LOCK:
        hits = _HITS[key]
        while hits and now - hits[0] > window_s:
            hits.popleft()
        if len(hits) >= limit:
            retry = max(1, int(window_s - (now - hits[0])))
            raise HTTPException(
                status_code=429,
                detail=f"too many requests; try again in {retry} s",
                headers={"Retry-After": str(retry)},
            )
        hits.append(now)


def limit(scope: str, per_ip: int, window_s: float):
    """FastAPI dependency factory: ``Depends(limit("login", 10, 300))``."""

    def _dep(request: Request) -> None:
        check(f"{scope}:{client_ip(request)}", per_ip, window_s)

    return _dep


def reset() -> None:
    with _LOCK:
        _HITS.clear()
