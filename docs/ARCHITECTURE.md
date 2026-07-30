# Architecture Overview

## 1. System components

```
                         ┌─────────────────────────────┐
                         │      RateLimitMiddleware     │  (abuse protection,
                         │   (fixed-window, per-IP)     │   ambiguous-req work)
                         └───────────────┬──────────────┘
                                         │
                          ┌─────────────▼──────────────┐
                          │        FastAPI app          │
                          │  (app/main.py — routing)    │
                          └───┬───────────┬─────────┬───┘
                              │           │         │
                 ┌────────────▼──┐ ┌─────▼─────┐ ┌─▼───────────────┐
                 │ shortener.py   │ │ cache.py  │ │  analytics.py    │
                 │ (base62 codes) │ │ (TTL      │ │ (click recording │
                 │                │ │ redirect  │ │  + aggregation)  │
                 │                │ │ cache)    │ │                  │
                 └────────────────┘ └───────────┘ └─────────┬────────┘
                                                              │
                                            ┌─────────────────▼────────────────┐
                                            │  SQLAlchemy ORM (models.py)      │
                                            │  ShortURL, Click                 │
                                            └─────────────────┬─────────────────┘
                                                              │
                                                    ┌──────────▼──────────┐
                                                    │   SQLite (file db)   │
                                                    └───────────────────────┘
```

## 2. Control flow

**Write path — `POST /api/v1/urls`**
1. Rate limiter checks the caller's IP against the write-path budget (20/min).
2. Pydantic validates the payload (`schemas.ShortenRequest`) — URL scheme
   allow-list, custom-alias format, expiry bounds — before any DB work.
3. If a custom alias is supplied: existence check, then insert; a unique
   constraint on `short_code` is the final backstop against a race between
   the check and the insert (see `docs/SCENARIOS.md`, Scenario C).
4. If no alias: insert first (to obtain the auto-increment `id`), then derive
   the short code via `base62(id)` and update the row.
5. Response returned; no cache write yet (link may never be visited).

**Read path — `GET /{code}` (the hot path)**
1. Rate limiter checks the caller's IP against the redirect-path budget (120/min).
2. TTL cache lookup by code. On hit, skip the DB read entirely and go
   straight to building the redirect response.
3. On miss: DB lookup, active/expired checks, then cache the result
   (long URL + expiry) for 30s.
4. Click recording is dispatched as a FastAPI `BackgroundTask` — it runs
   *after* the response is already sent, so analytics writes never add
   latency to the redirect a real user is waiting on.
5. `302 Found` returned with the target URL.

**Analytics read — `GET /api/v1/urls/{code}/analytics`**
- Reads `ShortURL.click_count` (denormalized, O(1)) for the headline number,
  and queries the `Click` event table for the last-7-days breakdown and
  top referrers. Kept as a separate module (`analytics.py`) so this logic
  is unit-testable independent of the routing layer.

## 3. Key design decisions (and why)

| Decision | Rationale | Trade-off accepted |
|---|---|---|
| **base62(auto-increment id)** for codes, not random strings | No collision-retry loop needed on the write path; codes stay minimal-length as the table grows | Codes are sequential/guessable, leaking approximate volume and order. Acceptable for a public shortener; documented in `shortener.py` |
| **SQLite** for the prototype | Zero external infra to run the assignment; SQLAlchemy ORM makes a swap to Postgres a connection-string change | Not suitable for concurrent-write production load as-is |
| **Denormalized `click_count`** on `ShortURL` | Analytics headline number and the redirect hot path both need to be fast; avoids a `COUNT()` aggregate on every read | Counter and event log are updated in the same transaction to prevent drift, but this is one more thing that has to stay in sync |
| **In-memory TTL cache**, not Redis | Matches prototype scope; the read-through pattern is the same one you'd use with Redis in production | Single-process only — a multi-instance deployment would need a shared cache (called out explicitly in `cache.py`, not silently accepted) |
| **Background task for click recording** | Redirects are latency-sensitive and user-facing; analytics writes must never block them | If the process crashes between sending the redirect and the background task completing, that one click is lost. Acceptable for analytics (not billing/audit data) |
| **Fixed-window rate limiting**, not token bucket | Simple to reason about, sufficient to blunt scripted abuse for a prototype | Allows up to 2x the limit in a burst straddling a window boundary; documented in `rate_limiter.py` |
| **Separate write/redirect rate limits** | Redirects are the core product function; a false-positive rate limit there breaks real user-facing links, so it gets a much higher budget than link creation | Two limiters to reason about instead of one |
| **Per-link owner token** for DELETE auth, not a shared admin key | Smallest mechanism that achieves "only the creator can delete this link" without building a full user-account system; a shared secret would let one leak delete every link in the system | Lose the token, lose delete access to that link through this endpoint — no recovery flow without real user accounts |
| **Redis for shared cache/rate-limit state, with automatic in-memory fallback** | Closes the documented multi-instance gap: cache invalidation and abuse budgets are now enforced across every instance sharing the Redis, not per-process | Adds an external dependency; mitigated by making it optional (`REDIS_URL` env var) — the service still runs standalone with zero infra when unset, and fails open to in-memory if Redis is unreachable rather than crashing |

## 4. Execution approach (how AI was used)

Each unit of work (a scenario, or a feature within one) was scoped before
any code was generated: intent, constraints, and acceptance criteria written
first, then implementation drafted with AI assistance, then reviewed,
corrected, and tested by me before being accepted. Full task-by-task detail,
including what was generated vs. hand-edited vs. rejected and why, is in
`docs/AI_TRACEABILITY_LOG.md`.

Quality gates applied to every piece of generated code before acceptance:
- **Runs** — imported/executed, not just read
- **Tested** — covered by a test that fails if the behavior regresses
- **Reviewed** — I can explain every design decision above without notes
- **Secure** — input validation on all external input; no secrets in code;
  IPs hashed, not stored raw, in click logs

## 5. What's intentionally out of scope

Multi-tenant user accounts (as opposed to per-link owner tokens), a
production database (Postgres/MySQL), horizontal auto-scaling, and full
observability/metrics are still out of scope for this prototype and are
called out explicitly in `docs/ENGINEERING_SUMMARY.md` under Limitations.
Authentication on the delete path and shared cross-instance state (cache +
rate limiting) — previously listed as gaps — are now addressed; see
`docs/AI_TRACEABILITY_LOG.md`, "Iteration 2" for how and why.

### Running with Redis (optional)

Set `REDIS_URL` (e.g. `redis://localhost:6379/0`) before starting the
service to enable shared cache and rate-limit state across instances:

```bash
export REDIS_URL="redis://localhost:6379/0"
uvicorn app.main:app --port 8000
```

Unset (the default), the service runs with zero external dependencies on
the original single-process in-memory cache/limiter. If `REDIS_URL` is set
but Redis is unreachable at startup, the service logs a warning and falls
back to in-memory rather than failing to start.
