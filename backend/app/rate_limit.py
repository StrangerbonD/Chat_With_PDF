"""
Lightweight async-safe in-memory sliding-window rate limiter for FastAPI endpoints.
"""
import time
from collections import deque
from typing import Dict

from fastapi import HTTPException, Request, status

_BUCKETS: Dict[str, deque] = {}
_LAST_SWEEP: float = 0.0
_SWEEP_INTERVAL: float = 120.0


def reset_rate_limits() -> None:
    """Clear all rate-limit buckets (used by automated test suites)."""
    _BUCKETS.clear()


def get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        first = forwarded.split(",")[0].strip()
        if first:
            return first
    real_ip = request.headers.get("x-real-ip")
    if real_ip and real_ip.strip():
        return real_ip.strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _sweep_stale(now: float, max_window: float = 3600.0) -> None:
    global _LAST_SWEEP
    if now - _LAST_SWEEP < _SWEEP_INTERVAL:
        return
    _LAST_SWEEP = now
    cutoff = now - max_window
    empty_keys = [k for k, dq in _BUCKETS.items() if not dq or dq[-1] < cutoff]
    for k in empty_keys:
        _BUCKETS.pop(k, None)


def RateLimiter(scope: str, max_requests: int, window_seconds: int):
    """Return a FastAPI dependency function enforcing *max_requests* per *window_seconds* per IP."""

    async def _rate_limit_dependency(request: Request) -> None:
        now = time.monotonic()
        _sweep_stale(now)

        ip = get_client_ip(request)
        key = f"{scope}:{ip}"
        dq = _BUCKETS.get(key)
        if dq is None:
            dq = deque()
            _BUCKETS[key] = dq

        cutoff = now - window_seconds
        while dq and dq[0] <= cutoff:
            dq.popleft()

        if len(dq) >= max_requests:
            retry_after = max(1, int(window_seconds - (now - dq[0])))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Too many requests. Please wait {retry_after}s and try again.",
                headers={"Retry-After": str(retry_after)},
            )

        dq.append(now)

    return _rate_limit_dependency
