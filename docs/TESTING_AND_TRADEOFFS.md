# Testing Approach, Limitations, and Trade-offs

## Testing approach

**21 automated tests, all passing**, run with `pytest tests/ -v`. Each test
uses an isolated in-memory SQLite DB (fresh per test, via a `StaticPool`
fixture) plus cleared cache/rate-limiter state, so tests are independent and
order doesn't matter — a test suite that only passes in one specific run
order is a latent bug, not a passing suite.

| File | Covers |
|---|---|
| `test_create_url.py` | Valid creation, ID uniqueness across many creates, invalid/missing URL scheme rejection, empty-URL rejection, custom alias happy path, alias collision (409), alias format validation, reserved-path rejection, expiry-in-days sets a future expiry |
| `test_redirect.py` | Correct redirect target, 404 for unknown code, cache-hit path returns identical result to cache-miss, deactivated link returns 404, expired link returns 410 |
| `test_analytics.py` | Zero-state analytics shape, click count increments after *real* redirects (not mocked), 404 for unknown code, referrer tracking |
| `test_rate_limiting.py` | Limiter actually returns 429 past threshold, exactly `limit` requests succeed (boundary correctness), `/health` is exempt from rate limiting |
| `test_delete_auth.py` | Missing token → 401, wrong token → 403, correct token → 204, another link's *valid* token → 403 (authorization, not just authentication), unknown code → 404 checked before auth |
| `test_redis_backends.py` | Cache set/invalidate visible across two independent Redis client connections (multi-instance simulation), TTL expiry through Redis, rate-limit budget shared across two limiter instances (not doubled), separate buckets don't leak into each other, graceful fallback to in-memory when `REDIS_URL` is set but unreachable — all skipped cleanly if Redis isn't installed, so the suite still passes with zero external dependencies |

**35 automated tests total, all passing** — verified in both configurations:
with no `REDIS_URL` set (default, everything on in-memory backends) and with
`REDIS_URL` pointed at a real Redis (the app's own cache/limiter singletons
become Redis-backed at import time, and the *entire* pre-existing suite
still passes against that live backend — not just the Redis-specific
tests).

Beyond the automated suite, I also ran a **live manual smoke test** against
a running `uvicorn` instance (documented in `README.md`) — create, redirect,
metadata, analytics, custom alias, 404, and input rejection all verified
against real HTTP responses, not just the test client. This matters because
"the test suite passes" and "the service actually runs end-to-end" are
different claims, and the assignment specifically asks for a *working,
runnable* prototype.

## What's covered vs. what isn't

**Covered:**
- Core CRUD behavior for short URLs
- Input validation (scheme allow-list, alias format, empty input)
- Concurrency-adjacent correctness (alias collision race → DB unique
  constraint + `IntegrityError` handling)
- Expiry logic, including the naive/aware datetime bug surfaced by testing
- Cache hit/miss parity
- Rate limiting boundary behavior

**Deliberately not covered (and why):**
- **Load/concurrency testing under real parallel traffic.** The test suite
  exercises the *logic* for the alias-collision race but doesn't spin up
  actual concurrent clients hammering the same endpoint. Out of scope for
  a 2–3 day prototype; would use `locust` or similar for a real load test.
- **Multi-instance cache/rate-limiter behavior.** Both are single-process
  in-memory (documented in `cache.py` / `rate_limiter.py`); testing
  multi-instance behavior would require actually running multiple
  instances behind a shared store, which isn't part of this prototype's
  deployment shape.
- **Malformed/adversarial HTTP-level input** (e.g., huge payloads,
  malformed JSON) beyond what FastAPI/Pydantic reject by default. FastAPI's
  built-in validation handles most of this; I didn't add custom fuzzing.

## Known limitations (stated plainly, not hidden)

1. **No user accounts.** Delete authorization is per-link (an owner token
   issued at creation), not tied to a signed-in user, so there's no way to
   list or manage "my links" as a set, and a lost token means lost delete
   access to that link. Resolved from a pure "no auth at all" state in
   iteration 1, but a full account system is still out of scope.
2. **SQLite, not a production database.** Fine for a prototype; would not
   handle production write concurrency. Swappable via `database.py`'s
   connection string since data access goes through the ORM.
3. **Redis is optional, not required, and the service must still run
   without it.** This is a deliberate scope boundary, not an oversight:
   requiring Redis just to run the prototype would raise the bar to try it.
   Shared cache/rate-limit state (the multi-instance gap from iteration 1)
   is resolved *when `REDIS_URL` is configured*; the in-memory fallback
   still has the original single-process limitation if it isn't.
4. **Sequential, guessable short codes.** A deliberate trade-off for
   simplicity and write-path performance (see `shortener.py`); would need
   revisiting if link-enumeration privacy were a stated requirement.
5. **No admin/moderation tooling.** Nothing prevents shortening a URL to
   another shortener (redirect chains) or to a known-malicious domain. A
   production system would likely integrate a URL reputation check.

## Trade-offs summary (also covered per-scenario in `SCENARIOS.md`)

| Trade-off | Chosen | Alternative | Why not the alternative (here) |
|---|---|---|---|
| Code generation | base62(auto-increment id) | Random string + collision retry | Retry loop adds write-path latency and complexity for a prototype scope |
| Rate limiting | Fixed-window | Token bucket / sliding window | Simpler to implement and reason about correctly in the time available; burst trade-off documented and accepted |
| Cache | In-memory TTL | Redis | No external infra dependency for a prototype; same read-through pattern ports directly to Redis later |
| Click recording | Background task (fire-and-forget) | Synchronous write before responding | Redirect latency is user-facing and must not wait on analytics; small risk of losing a click on crash is acceptable for this data's importance level |
| Delete authorization | Per-link owner token | Single shared admin API key | A shared secret is a single point of catastrophic failure (one leak deletes everything); per-link tokens keep blast radius to one link, without requiring a full user-account system |
| Multi-instance cache/rate-limit state | Redis, made optional via `REDIS_URL` with in-memory fallback | Require Redis unconditionally | Forcing external infra just to run the prototype raises the barrier to trying it; optional + fail-open gets the production-readiness benefit without the mandatory dependency |
