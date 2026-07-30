"""
Reliability feature: fixed-window rate limiting per client IP.

Design decision: fixed-window counter, not sliding-window/token-bucket.
Simpler to reason about and sufficient to blunt basic abuse (scripted mass
URL creation, redirect-endpoint hammering) for a prototype. Documented
trade-off: fixed windows allow up to 2x the limit in a burst straddling a
window boundary. Acceptable here; a production system with strict abuse
requirements would use a token bucket or a true sliding window.

Two backends, same interface (`Limiter.allow(key) -> bool`):

- `InMemoryFixedWindowLimiter` — per-process counters. The original
  implementation; still the default with no `REDIS_URL` configured.
  Documented gap this closes: without shared state, an attacker gets
  `N × limit` requests through by spreading traffic across N instances,
  since each instance's counter starts fresh.
- `RedisFixedWindowLimiter` — counters shared across every instance behind
  the same Redis, so the abuse budget is enforced against the whole
  deployment, not per-box. Uses `INCR` (atomic in Redis) + `EXPIRE` set
  only on the first increment of a window, which is race-free under
  concurrent requests without needing a Lua script or transaction: `INCR`
  is atomic, and re-setting an already-set TTL on a losing race is harmless
  (it's a no-op relative to correctness — the key still expires at
  approximately the right time either way).

Same fail-open principle as cache.py: if Redis is unreachable, requests are
allowed through rather than the service refusing all traffic because its
abuse-prevention mechanism is degraded. A broken rate limiter should not
become a self-inflicted denial of service.
"""
import logging
import os
import time
from abc import ABC, abstractmethod
from threading import Lock

from fastapi import Request
from starlette.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

logger = logging.getLogger("url_shortener.rate_limiter")

RATE_LIMIT_KEY_PREFIX = "urlshort:ratelimit:"


class Limiter(ABC):
    @abstractmethod
    def allow(self, key: str) -> bool: ...

    @abstractmethod
    def reset_for_testing(self) -> None: ...


class InMemoryFixedWindowLimiter(Limiter):
    def __init__(self, limit: int, window_seconds: int):
        self.limit = limit
        self.window = window_seconds
        self._counts: dict[str, tuple[int, float]] = {}
        self._lock = Lock()

    def allow(self, key: str) -> bool:
        now = time.time()
        with self._lock:
            count, window_start = self._counts.get(key, (0, now))
            if now - window_start >= self.window:
                count, window_start = 0, now
            count += 1
            self._counts[key] = (count, window_start)
            return count <= self.limit

    def reset_for_testing(self) -> None:
        with self._lock:
            self._counts.clear()


class RedisFixedWindowLimiter(Limiter):
    """Shared fixed-window limiter. The window is baked into the key itself
    (`{prefix}{bucket}:{ip}:{window_index}`), so a new window is naturally a
    new key — no explicit reset logic needed, and TTL cleans up old windows
    automatically instead of leaking keys forever."""

    def __init__(self, redis_client, bucket: str, limit: int, window_seconds: int):
        self._redis = redis_client
        self._bucket = bucket
        self.limit = limit
        self.window = window_seconds

    def allow(self, key: str) -> bool:
        window_index = int(time.time() // self.window)
        redis_key = f"{RATE_LIMIT_KEY_PREFIX}{self._bucket}:{key}:{window_index}"
        try:
            count = self._redis.incr(redis_key)
            if count == 1:
                # Only set TTL on the increment that created the key — avoids
                # repeatedly resetting the expiry (and thus never expiring)
                # on every subsequent request in the same window.
                self._redis.expire(redis_key, self.window)
            return count <= self.limit
        except Exception as exc:
            logger.warning("Redis rate limiter unavailable, failing open (allowing request): %s", exc)
            return True

    def reset_for_testing(self) -> None:
        keys = self._redis.keys(f"{RATE_LIMIT_KEY_PREFIX}{self._bucket}:*")
        if keys:
            self._redis.delete(*keys)


def _build_limiter(bucket: str, limit: int, window_seconds: int) -> Limiter:
    redis_url = os.environ.get("REDIS_URL")
    if not redis_url:
        return InMemoryFixedWindowLimiter(limit=limit, window_seconds=window_seconds)
    try:
        import redis as redis_lib
        client = redis_lib.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2, decode_responses=True)
        client.ping()
        logger.info("Rate limiter '%s' using shared Redis state.", bucket)
        return RedisFixedWindowLimiter(client, bucket=bucket, limit=limit, window_seconds=window_seconds)
    except Exception as exc:
        logger.warning(
            "REDIS_URL set but unreachable for rate limiter '%s' (%s); "
            "falling back to per-instance in-memory limiting.", bucket, exc
        )
        return InMemoryFixedWindowLimiter(limit=limit, window_seconds=window_seconds)


# Write path: 20 URL creations / minute / IP
create_limiter = _build_limiter("create", limit=20, window_seconds=60)
# Redirect path: 120 requests / minute / IP
redirect_limiter = _build_limiter("redirect", limit=120, window_seconds=60)


class RateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        client_ip = request.client.host if request.client else "unknown"
        path = request.url.path

        if path.startswith("/api/v1/urls") and request.method == "POST":
            limiter, label = create_limiter, "create"
        elif path not in ("/health", "/docs", "/openapi.json", "/redoc") and not path.startswith("/api/"):
            limiter, label = redirect_limiter, "redirect"
        else:
            limiter, label = None, None

        if limiter and not limiter.allow(client_ip):
            return JSONResponse(
                status_code=429,
                content={
                    "error": "rate_limited",
                    "detail": f"Too many {label} requests. Try again shortly.",
                },
            )
        return await call_next(request)
