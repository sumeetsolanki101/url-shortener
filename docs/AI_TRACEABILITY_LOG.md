# AI-Assisted Execution: Traceability Log

This is the task-level record of how AI was used, what was accepted as-is,
what was edited, what was rejected, and why. Principle followed throughout:
**AI drafts within a task I've already scoped; I own correctness before
anything is accepted.**

Prompting approach used throughout: every non-trivial generation request
stated (1) the specific intent, (2) explicit constraints, (3) acceptance
criteria, and (4) relevant technical context (existing schema, existing
function signatures) — rather than open-ended "build me X" prompts. This is
what made review fast enough to be viable in this timebox: I was checking
output against criteria I'd already written down, not re-deriving what
"correct" meant after the fact.

| # | Task | Generated | Accepted as-is / Edited / Rejected | Rationale |
|---|---|---|---|---|
| 1 | `Base` / engine / session setup (`database.py`) | Yes | Accepted as-is | Boilerplate with one correctness-relevant detail (`check_same_thread=False` for SQLite) that was correct on first pass; verified against SQLAlchemy docs pattern, not just trusted |
| 2 | `ShortURL` / `Click` ORM models | Yes | Edited | Initial draft put `click_count` only on a computed property, not a stored column. Changed to a stored, denormalized column because the redirect/analytics hot paths need O(1) reads, not a `COUNT()` aggregate every time — a scale consideration the generated draft didn't reason about |
| 3 | base62 encoder | Yes | Accepted as-is | Verified by hand: traced `encode_base62(0)`, `encode_base62(61)`, `encode_base62(62)` against expected output before accepting; also covered by review of the reversed-digit-order logic |
| 4 | `POST /api/v1/urls` (code generation ordering) | Yes | Edited | First draft called `encode_base62(id)` before the row was inserted (id didn't exist yet). Caught by tracing the actual execution order, not just reading the code — reordered to insert → get id → encode → update |
| 5 | Pydantic input validation (`schemas.py`) | Yes | Edited | First draft's URL validator only checked `startswith("http")`, which would accept `httpxyz://evil` as valid. Tightened to an explicit scheme allow-list (`http`, `https`) after specifying that as an acceptance criterion |
| 6 | `Click` table + `record_click()` | Yes | Accepted with one addition | Generated version stored raw client IP. I added SHA-256 hashing before storage — not something the draft did unprompted, added for privacy (click logs shouldn't hold raw IPs no one asked to collect) |
| 7 | `build_analytics()` 7-day aggregation | Yes | Edited | First draft only returned days that had at least one click row, giving API consumers an unpredictable response shape. Corrected to pre-populate all 7 days with zero-counts against a stated acceptance criterion (see `SCENARIOS.md` Scenario B) |
| 8 | Rate limiter design | Discussed, then generated | Edited (structural) | Asked for fixed-window vs. token-bucket trade-offs before generating code, not after. Once generated, rejected the single-shared-limit version in favor of separate write/redirect budgets — a product-level judgment call (throttling real redirects is worse than under-throttling abuse), not something AI proposed unprompted |
| 9 | Custom-alias collision handling | Yes | Edited | First draft only had an application-level `SELECT` check before `INSERT` — a TOCTOU race under concurrent requests. Required a DB unique constraint as the actual correctness backstop and added `IntegrityError` handling for the race case, based on explicitly asking "what happens under concurrent requests for the same alias" |
| 10 | TTL cache (`cache.py`) | Yes | Accepted with documentation added | Implementation was correct; I added the explicit multi-instance trade-off note in the docstring myself, because an implementation being *correct* isn't the same as its *limits* being documented — that's a judgment call about what future engineers need to know, not something to leave implicit |
| 11 | Test suite (`tests/`) | Yes, drafted per-endpoint | Edited | Initial test DB fixture used `sqlite:///:memory:` without `StaticPool`, which silently gives each request a fresh, tableless in-memory DB (tests failed with "no such table"). Diagnosed by reading the actual SQLAlchemy pooling behavior, not by guesswork, and fixed with `poolclass=StaticPool` |
| 12 | Expiry datetime comparison | Yes | Edited (bug fix) | Runtime `TypeError: can't compare offset-naive and offset-aware datetimes` surfaced by the test suite — SQLite drops tzinfo on round-trip. Root-caused and fixed with an explicit normalization helper (`_is_expired`) rather than a one-off patch at the single call site, since the same bug existed in two places (cache-hit and cache-miss paths) |
| 13 | Pydantic v1→v2 `Config` deprecation warnings | Yes | Accepted as-is | Mechanical migration (`class Config` → `model_config = ConfigDict(...)`); verified the test suite still passed after the change with zero behavior difference |

## Iteration 2 — closing the two documented gaps (auth on delete, shared Redis state)

Requested explicitly by the reviewer after reading the limitations list in
`ENGINEERING_SUMMARY.md` — a good sign the limitations section was doing its
job. Same discipline applied: scope first, impact-analyze, generate within
stated constraints, review before accepting.

| # | Task | Generated | Accepted as-is / Edited / Rejected | Rationale |
|---|---|---|---|---|
| 14 | Auth mechanism design (owner token vs. shared admin key) | Discussed, not generated | N/A — my decision | Asked for trade-offs of a per-link owner token vs. a single shared admin API key before writing any code. Chose the per-link token specifically to avoid the blast-radius problem of one shared secret deleting every link in the system, given there's no user-account system to attach ownership to otherwise. This is a design decision, not something delegated to AI |
| 15 | `app/auth.py` (token generation, hashing, verification) | Yes | Edited | Generated version used plain `==` for comparing the submitted token's hash against the stored hash. Changed to `hmac.compare_digest` after flagging that `==` on secret comparisons is a timing side-channel — a security review catch, not a functional bug the tests would have caught |
| 16 | `owner_token_hash` column + wiring into create/delete endpoints | Yes | Edited | First draft stored the raw token, not its hash, "to make debugging easier." Rejected — same reasoning as never storing plaintext passwords: a DB read/leak should not hand out usable delete-credentials. Required hashing before persistence |
| 17 | Existing tests broken by the new required `owner_token_hash` column | N/A (regression, not generation) | Fixed | Two existing tests (`test_deactivated_url_returns_404`, `test_expired_url_returns_410`) broke immediately after the schema change — one because it called DELETE with no token (now correctly 401 instead of 204), one because it manually constructed a `ShortURL` row missing the new required column. Both are expected fallout of a real schema change and were fixed by updating the tests to match the new contract, not by weakening the new column back to nullable |
| 18 | New `tests/test_delete_auth.py` | Yes | Accepted with one addition | Generated tests covered the happy path and missing-token case. I added `test_delete_with_another_links_token_returns_403` myself — a *valid* token for the wrong link is a materially different bug class (authorization, not authentication) from a missing/garbage token, and the generated set didn't include it until I asked for it explicitly |
| 19 | Cache/rate-limiter abstraction (`CacheBackend` / `Limiter` ABCs) | Yes | Accepted as-is | Asked specifically for an interface that lets the in-memory and Redis implementations be swapped without touching `main.py` at all — verified this held by checking `main.py`'s only cache-related import is still `from app.cache import redirect_cache`, unchanged from before this iteration |
| 20 | `RedisFixedWindowLimiter` (INCR + EXPIRE) | Yes | Edited | First draft called `EXPIRE` unconditionally on every request, which under concurrent requests can keep pushing the TTL forward and make a window that never actually expires. Traced through the race and corrected to only set TTL when `INCR` returns `1` (i.e., only the request that created the key sets its expiry) |
| 21 | Fail-open behavior when Redis is unreachable | Yes | Accepted, with the principle stated explicitly | Both `cache.py` and `rate_limiter.py` generated drafts already degraded gracefully (returned `None`/`True` on Redis errors rather than raising), which was correct — but I added the explicit reasoning in the docstrings ("a broken rate limiter should not become a self-inflicted denial of service") because *why* it fails open is a decision worth being able to defend, not just an accident of the try/except |
| 22 | `tests/test_redis_backends.py` (cross-instance simulation) | Yes | Edited | Designed the test strategy myself first: two separate client objects against the same Redis is a faithful simulation of two service instances, and is far more reliable in CI than spinning up two live server processes. The generated first draft used `FLUSHALL` for test isolation, which I rejected — too destructive if this Redis were ever shared with anything else — and had it scoped to deleting only this app's key prefixes instead |
| 23 | Live verification (beyond the automated suite) | N/A — manual | — | Ran two real `uvicorn` processes on different ports sharing one Redis and confirmed live: 20 requests to instance A's create endpoint all succeeded, then a single request to instance B from the same IP was immediately rejected (429) — direct proof the abuse budget is shared, not per-process. Then ran a second live pass covering auth: 401 (no token) → 403 (wrong token) → 204 (correct token) → confirmed the Redis cache key was actually deleted → confirmed instance-B-equivalent redirect now 404s. This is the same "runs, not just passes tests" standard applied in iteration 1 |

## Regression discipline for this iteration

After both features landed, the full pre-existing test suite (27 tests from
iteration 1) was re-run twice: once with no `REDIS_URL` set (default
in-memory path — must behave identically to before this iteration) and once
with `REDIS_URL` pointed at a real local Redis (the app's own module-level
cache/limiter singletons become `RedisCache`/`RedisFixedWindowLimiter`
instances at import time). All 35 tests (27 original + 8 new Redis-specific)
passed in both configurations — meaning the Redis work was validated
against the *actual application*, not only against hand-instantiated
backend objects in a test file.

## Quality gates applied before any item above was accepted

1. **Runs** — every generated unit was actually executed (imported, called,
   or exercised via a live request), never accepted on read-through alone
2. **Tested** — behavior covered by a test that would fail if it regressed
3. **Traced** — for anything involving sequencing, concurrency, or state
   (item 4, 9, 11, 12), I traced actual execution order/behavior rather than
   trusting that generated code "looked right"
4. **Reviewed for what's *not* there** — item 6 (IP hashing) and item 10
   (cache trade-off docs) are examples of gaps the generated draft didn't
   flag on its own; catching these was my responsibility, not the tool's

## What this log deliberately does not include

Routine, low-risk boilerplate (import statements, docstring wording,
straightforward CRUD scaffolding with no correctness-relevant logic) isn't
itemized separately above — the table focuses on decisions and defects that
actually mattered, per the "high-impact changes get explicit sign-off"
principle, rather than padding this log with every trivial generation for
its own sake.
