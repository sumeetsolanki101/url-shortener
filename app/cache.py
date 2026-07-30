"""
Reliability feature: TTL cache in front of the redirect lookup.

Rationale: redirects are the highest-QPS, latency-sensitive path (real users
waiting on a 302). A short-lived cache absorbs read load for popular links
so hot links don't repeatedly hit the DB. TTL (not permanent) so
deactivation/expiry propagate within a bounded window instead of never.

Two backends, same interface (`CacheBackend.get/set/invalidate`):

- `InMemoryTTLCache` — single-process, zero external dependency. This is
  what the prototype ran on originally, and remains the default when no
  `REDIS_URL` is configured, so the service still runs with nothing but
  `pip install` (no infra requirement forced on a reviewer just to run it).
- `RedisCache` — shared across instances. This is the fix for the
  documented multi-instance gap: without a shared cache, a link deactivated
  on instance A could still serve stale from instance B's local cache.
  With Redis, `invalidate()` removes the entry for every instance
  immediately, not just the one that received the DELETE request.

Selection is automatic via `build_redirect_cache()`: if `REDIS_URL` is set
and reachable at startup, use Redis; otherwise fall back to in-memory with
a logged warning rather than crashing the whole service over a cache
backend. A cache is an accelerator, not a source of truth — failing open
(degrading to a working single-instance cache) is the right behavior here,
not failing closed.
"""
import json
import logging
import os
import time
from abc import ABC, abstractmethod
from threading import Lock
from typing import Optional

logger = logging.getLogger("url_shortener.cache")

CACHE_KEY_PREFIX = "urlshort:cache:"
DEFAULT_TTL_SECONDS = 30


class CacheBackend(ABC):
    @abstractmethod
    def get(self, key: str) -> Optional[object]: ...

    @abstractmethod
    def set(self, key: str, value: object) -> None: ...

    @abstractmethod
    def invalidate(self, key: str) -> None: ...

    @abstractmethod
    def reset_for_testing(self) -> None:
        """Clears all entries. Used only by the test fixture to isolate
        tests from each other; never called from application code."""
        ...


class InMemoryTTLCache(CacheBackend):
    """Original single-process implementation. Documented limitation:
    each process has its own copy, so this does not solve cross-instance
    cache consistency — see RedisCache for that."""

    def __init__(self, ttl_seconds: int = DEFAULT_TTL_SECONDS, max_size: int = 10_000):
        self._ttl = ttl_seconds
        self._max_size = max_size
        self._store: dict[str, tuple[float, object]] = {}
        self._lock = Lock()

    def get(self, key: str) -> Optional[object]:
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if expires_at < time.time():
                del self._store[key]
                return None
            return value

    def set(self, key: str, value: object) -> None:
        with self._lock:
            if len(self._store) >= self._max_size:
                # cheap eviction: drop an arbitrary (oldest-inserted-ish) entry
                # rather than a full LRU — adequate for prototype scope.
                self._store.pop(next(iter(self._store)), None)
            self._store[key] = (time.time() + self._ttl, value)

    def invalidate(self, key: str) -> None:
        with self._lock:
            self._store.pop(key, None)

    def reset_for_testing(self) -> None:
        with self._lock:
            self._store.clear()


class RedisCache(CacheBackend):
    """Shared cache across all service instances.

    Values are JSON-encoded before storage since redirect entries are
    tuples (`(long_url, expires_at_iso)`) or the sentinel `"GONE"` string,
    and Redis stores strings/bytes, not Python objects.

    Failure handling: if Redis becomes unreachable *after* startup (network
    blip, Redis restart), get/set/invalidate calls raise `redis.RedisError`,
    which we catch here and treat as a cache miss / no-op rather than
    letting it 500 the redirect endpoint. A degraded cache should degrade
    to "slower" (DB fallback), never to "service is down."
    """

    def __init__(self, redis_client, ttl_seconds: int = DEFAULT_TTL_SECONDS):
        self._redis = redis_client
        self._ttl = ttl_seconds

    def _k(self, key: str) -> str:
        return f"{CACHE_KEY_PREFIX}{key}"

    def get(self, key: str) -> Optional[object]:
        try:
            raw = self._redis.get(self._k(key))
        except Exception as exc:  # redis.RedisError and connection issues
            logger.warning("Redis cache GET failed, treating as miss: %s", exc)
            return None
        if raw is None:
            return None
        return json.loads(raw)

    def set(self, key: str, value: object) -> None:
        try:
            self._redis.set(self._k(key), json.dumps(value), ex=self._ttl)
        except Exception as exc:
            logger.warning("Redis cache SET failed, continuing without cache write: %s", exc)

    def invalidate(self, key: str) -> None:
        try:
            self._redis.delete(self._k(key))
        except Exception as exc:
            logger.warning("Redis cache INVALIDATE failed: %s", exc)

    def reset_for_testing(self) -> None:
        keys = self._redis.keys(f"{CACHE_KEY_PREFIX}*")
        if keys:
            self._redis.delete(*keys)


def build_redirect_cache() -> CacheBackend:
    redis_url = os.environ.get("REDIS_URL")
    if not redis_url:
        logger.info("REDIS_URL not set — using single-process in-memory cache.")
        return InMemoryTTLCache(ttl_seconds=DEFAULT_TTL_SECONDS)

    try:
        import redis as redis_lib
        client = redis_lib.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2, decode_responses=True)
        client.ping()
        logger.info("Connected to Redis at %s — using shared cache across instances.", redis_url)
        return RedisCache(client, ttl_seconds=DEFAULT_TTL_SECONDS)
    except Exception as exc:
        logger.warning(
            "REDIS_URL was set but Redis is unreachable (%s). "
            "Falling back to in-memory cache — this instance will NOT share "
            "cache state with other instances until Redis is restored.", exc
        )
        return InMemoryTTLCache(ttl_seconds=DEFAULT_TTL_SECONDS)


redirect_cache = build_redirect_cache()
