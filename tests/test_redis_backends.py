"""
Integration tests for the Redis-backed cache and rate limiter.

These specifically test the thing that matters for the multi-instance
claim: that state set through one client connection is visible through a
*separate* client connection to the same Redis. Two independent
`RedisCache`/`RedisFixedWindowLimiter` objects, each wrapping its own
`redis.Redis` connection, is a faithful simulation of "two service
instances" — the object identity is different, only the backing store is
shared, exactly as it would be with two uvicorn processes behind the same
Redis.

Skipped automatically if Redis isn't reachable, so the rest of the suite
(and anyone running `pytest` without Redis installed) is unaffected.
"""
import os
import time

import pytest

REDIS_URL = os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0")


def _redis_available() -> bool:
    try:
        import redis as redis_lib
        client = redis_lib.from_url(REDIS_URL, socket_connect_timeout=1, socket_timeout=1)
        client.ping()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _redis_available(),
    reason="Redis is not reachable at REDIS_URL / redis://127.0.0.1:6379/0 — skipping Redis-backed tests",
)


def _new_redis_client():
    import redis as redis_lib
    return redis_lib.from_url(REDIS_URL, decode_responses=True)


@pytest.fixture(autouse=True)
def _clean_redis_keys():
    """Isolate each test: clear only this app's keys before and after,
    rather than FLUSHALL, so this doesn't clobber unrelated data if the
    Redis instance is ever shared with something else."""
    client = _new_redis_client()
    for pattern in ("urlshort:cache:*", "urlshort:ratelimit:*"):
        keys = client.keys(pattern)
        if keys:
            client.delete(*keys)
    yield
    for pattern in ("urlshort:cache:*", "urlshort:ratelimit:*"):
        keys = client.keys(pattern)
        if keys:
            client.delete(*keys)


class TestRedisCacheSharedAcrossInstances:
    def test_set_on_one_client_visible_on_another(self):
        from app.cache import RedisCache

        instance_a_cache = RedisCache(_new_redis_client(), ttl_seconds=30)
        instance_b_cache = RedisCache(_new_redis_client(), ttl_seconds=30)

        instance_a_cache.set("abc123", ["https://example.com/target", None])

        # A *different* connection object reads the same value — this is
        # the property that in-memory caching cannot provide.
        assert instance_b_cache.get("abc123") == ["https://example.com/target", None]

    def test_invalidate_on_one_client_propagates_to_another(self):
        from app.cache import RedisCache

        instance_a_cache = RedisCache(_new_redis_client(), ttl_seconds=30)
        instance_b_cache = RedisCache(_new_redis_client(), ttl_seconds=30)

        instance_a_cache.set("xyz789", ["https://example.com/other", None])
        assert instance_b_cache.get("xyz789") is not None

        # Simulates: user deletes the link via whichever instance handled
        # the DELETE request (instance A); instance B must stop serving
        # the stale cached redirect immediately, not after its own local
        # TTL expires.
        instance_a_cache.invalidate("xyz789")
        assert instance_b_cache.get("xyz789") is None

    def test_ttl_expiry_still_works_through_redis(self):
        from app.cache import RedisCache

        cache = RedisCache(_new_redis_client(), ttl_seconds=1)
        cache.set("shortlived", ["https://example.com", None])
        assert cache.get("shortlived") is not None
        time.sleep(1.5)
        assert cache.get("shortlived") is None


class TestRedisRateLimiterSharedAcrossInstances:
    def test_budget_is_shared_not_per_instance(self):
        """The core claim: N instances do NOT get N x the limit. Two
        separate limiter objects (simulating two uvicorn processes) drawing
        against the same key must share one budget."""
        from app.rate_limiter import RedisFixedWindowLimiter

        instance_a_limiter = RedisFixedWindowLimiter(
            _new_redis_client(), bucket="test_shared", limit=5, window_seconds=60
        )
        instance_b_limiter = RedisFixedWindowLimiter(
            _new_redis_client(), bucket="test_shared", limit=5, window_seconds=60
        )

        client_ip = "10.0.0.1"
        results = []
        # Alternate requests between "instance A" and "instance B" the way
        # a load balancer would round-robin real traffic.
        for i in range(8):
            limiter = instance_a_limiter if i % 2 == 0 else instance_b_limiter
            results.append(limiter.allow(client_ip))

        assert results == [True, True, True, True, True, False, False, False]

    def test_different_buckets_do_not_share_budget(self):
        """Sanity check on the key scheme: the create-path and redirect-path
        limiters must not accidentally share counters just because they hit
        the same Redis."""
        from app.rate_limiter import RedisFixedWindowLimiter

        create_limiter = RedisFixedWindowLimiter(
            _new_redis_client(), bucket="test_create", limit=2, window_seconds=60
        )
        redirect_limiter = RedisFixedWindowLimiter(
            _new_redis_client(), bucket="test_redirect", limit=2, window_seconds=60
        )

        ip = "10.0.0.2"
        assert create_limiter.allow(ip) is True
        assert create_limiter.allow(ip) is True
        assert create_limiter.allow(ip) is False  # create budget exhausted

        # redirect budget for the same IP is untouched
        assert redirect_limiter.allow(ip) is True
        assert redirect_limiter.allow(ip) is True
        assert redirect_limiter.allow(ip) is False


class TestFallbackWhenRedisUnreachable:
    def test_build_redirect_cache_falls_back_to_in_memory_on_bad_url(self, monkeypatch):
        from app.cache import build_redirect_cache, InMemoryTTLCache

        monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")  # port 1: nothing listens there
        cache = build_redirect_cache()
        assert isinstance(cache, InMemoryTTLCache)
        # and it's actually usable, not just the right type
        cache.set("k", "v")
        assert cache.get("k") == "v"

    def test_build_limiter_falls_back_to_in_memory_on_bad_url(self, monkeypatch):
        from app.rate_limiter import _build_limiter, InMemoryFixedWindowLimiter

        monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")
        limiter = _build_limiter("test_fallback", limit=3, window_seconds=60)
        assert isinstance(limiter, InMemoryFixedWindowLimiter)
        assert limiter.allow("1.1.1.1") is True

    def test_no_redis_url_uses_in_memory_directly(self, monkeypatch):
        from app.cache import build_redirect_cache, InMemoryTTLCache

        monkeypatch.delenv("REDIS_URL", raising=False)
        cache = build_redirect_cache()
        assert isinstance(cache, InMemoryTTLCache)
