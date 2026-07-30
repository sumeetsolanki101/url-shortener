# Scenarios: Decomposition, Execution, Validation

Three scenarios as required: greenfield (new system), brownfield
(enhancement to existing code), and ambiguous (underspecified requirement
requiring interpretation). Presented in the order I actually executed them,
since the brownfield and ambiguous scenarios build on the greenfield core.

---

## Scenario A — Greenfield: core URL shortener service

### Requirement as given
"Build a URL shortener service from scratch with core APIs."

### 1. Requirement understanding
Normalized into concrete, testable behavior:
- A client can submit a long URL and receive a short code.
- Visiting the short code redirects to the original URL.
- The system must reject obviously malicious/malformed input (no shortening
  `javascript:` URLs, no shortening empty strings).
- Codes must be unique — collisions are a correctness bug, not an edge case.

Ambiguity identified and resolved *before* writing code: the spec doesn't
say how codes should be generated. I chose base62-encoded auto-increment
IDs over random strings specifically to avoid a collision-retry loop on the
write path — documented as a decision, not a default, in `shortener.py`.

### 2. Task decomposition
1. Data model (`ShortURL` table) — no dependencies
2. DB session/engine setup — no dependencies
3. Base62 encode function — no dependencies, independently testable
4. Pydantic request/response schemas (input validation contract) — depends on (1)
5. `POST /api/v1/urls` endpoint — depends on (1)(2)(3)(4)
6. `GET /{code}` redirect endpoint — depends on (1)(2)
7. `GET /api/v1/urls/{code}` metadata endpoint — depends on (1)(2)
8. Tests for all of the above — depends on (5)(6)(7)

### 3. AI-assisted execution
I asked for a first draft of the data model and the base62 encoder with an
explicit constraint: "codes must not require a DB round-trip to check for
uniqueness on the write path." The generated encoder was correct on first
pass. The generated first draft of the `POST` endpoint generated the short
code *before* inserting the row (i.e., tried to encode an ID it didn't have
yet) — I caught this in review, since it's not something that shows up
until you actually trace the ID lifecycle, and corrected the sequencing to
insert-then-encode-then-update (visible in `main.py`'s `create_short_url`).
See `AI_TRACEABILITY_LOG.md` for the full record.

### 4. Validation
- `tests/test_create_url.py` — 9 tests: valid creation, uniqueness across
  multiple creates, invalid scheme rejection, missing scheme rejection,
  empty URL rejection
- `tests/test_redirect.py` — redirect to correct target, 404 for unknown code
- Manual smoke test against a running instance (see README) confirming the
  create → redirect round trip end-to-end, not just against mocked tests

### Risks / trade-offs
- Sequential codes leak approximate creation volume/order (accepted trade-off,
  documented in `shortener.py`)
- No auth — anyone can shorten any URL. Acceptable for this prototype scope;
  called out as a limitation, not silently ignored

---

## Scenario B — Brownfield: add analytics to the existing service

### Requirement as given
"...with core APIs, **analytics**, and reliability features."
Treated as a brownfield enhancement to the Scenario A codebase, since that's
exactly what it is: new capability layered onto an existing, working system.

### 1. Codebase reasoning (impact analysis, done before writing code)
Before touching anything, I traced what analytics actually touches:
- **`models.py`** — needs a new `Click` table. Additive migration; existing
  `ShortURL` columns are untouched except one new denormalized column
  (`click_count`) for fast reads.
- **`main.py`'s `GET /{code}` handler** — this is the *only* place a click
  can be observed. Any analytics implementation has to hook here.
- **Critical constraint identified during reasoning**: this handler is the
  redirect hot path. A real user is waiting on that 302. Analytics writes
  must not add latency here — this ruled out a synchronous DB write inline
  in the handler.
- **New surface**: a read-only `GET /api/v1/urls/{code}/analytics` endpoint;
  no existing endpoint needed to change shape.

### 2. Task decomposition
1. `Click` model + migration (additive) — depends on existing `ShortURL`
2. `analytics.record_click()` — depends on (1)
3. Hook `record_click` into the redirect handler as a background task —
   depends on (2), must not change the handler's response behavior
4. `analytics.build_analytics()` aggregation (7-day breakdown, top referrers,
   recent clicks) — depends on (1), independently testable without touching
   the routing layer
5. New `GET .../analytics` endpoint — depends on (4)
6. Tests — depends on (3)(5)

### 3. AI-assisted execution
Asked for the aggregation logic (`build_analytics`) with an explicit
acceptance criterion: "the last-7-days breakdown must include every day in
the window even if it has zero clicks, so API consumers get a predictable
shape." The first draft only included days that actually had click rows —
I flagged this against the stated acceptance criterion and had it corrected
to pre-populate the 7-day dict with zeros before merging in real counts
(visible in `analytics.py`).

I made the call — not AI — to keep click recording as a `BackgroundTask`
rather than synchronous, based on the impact analysis above (redirect
latency is user-facing; analytics latency isn't).

### 4. Validation
- `tests/test_analytics.py` — 4 tests: zero-state analytics, count increments
  after real redirects (not mocked), 404 for unknown code, referrer tracking
- Re-ran the full Scenario A test suite after this change — all still green,
  confirming the addition didn't regress existing behavior (a brownfield
  requirement, not just "new tests pass")

### Risks / trade-offs
- Background task means a process crash between "redirect sent" and "click
  recorded" loses that one click. Acceptable for analytics; would not be
  acceptable if this were billing or audit data — flagged explicitly
- `click_count` (denormalized) and the `Click` event table are updated in
  the same DB transaction to prevent drift, but this is still one more
  invariant that has to be maintained correctly on every future change to
  this code path

---

## Scenario C — Ambiguous: "make sure the service is reliable and can't be abused"

### Requirement as given
The assignment's "reliability features" line item is intentionally
underspecified — it names a goal, not a mechanism. Treated as the ambiguous
scenario because real production requests arrive exactly like this.

### 1. Requirement understanding — interpreting the ambiguity
"Reliable" and "can't be abused" could mean many different things:
horizontal scaling, DB replication, circuit breakers, auth, rate limiting,
input sanitization, graceful degradation... Rather than guessing at the
broadest possible interpretation, I scoped it to what's *addressable and
verifiable within this prototype's boundaries* and stated the interpretation
explicitly instead of silently picking one:

**Interpretation adopted**: for a public, unauthenticated URL shortener, the
two concrete abuse/reliability risks are (a) scripted mass link creation
(spam/abuse) and (b) hot links causing repeated DB load. I did *not*
interpret this as "add horizontal scaling" or "add auth" — those are
legitimate but change the shape of the whole system and weren't clearly
implied by the line item as written. This is called out here rather than
silently assumed, so it can be challenged in review.

### 2. Task decomposition
1. Rate limiting: decide fixed-window vs. token bucket vs. sliding window
   — chose fixed-window for implementation simplicity, with the accepted
   burst trade-off documented (no dependencies)
2. Separate budgets for write vs. redirect paths (depends on 1) — because
   over-limiting the redirect path breaks real links, which is worse than
   under-limiting it
3. TTL cache in front of the redirect DB lookup — reduces load from hot
   links, independent of (1)/(2)
4. Custom-alias collision handling with a DB-level unique-constraint
   backstop (not just an application-level check) — closes a check-then-insert
   race condition
5. Expiry handling (soft, via `expires_at` check) — independent
6. Tests for all of the above, including a test that deliberately exceeds
   the rate limit to assert the 429 actually fires

### 3. AI-assisted execution
I explicitly asked for the trade-offs of fixed-window vs. token-bucket
rate limiting before choosing, rather than accepting a default
implementation. The generated fixed-window limiter was correct, but the
first draft applied a single shared limit to all endpoints. I rejected
that — traced through it and identified that a scripted-abuse limit tight
enough to matter would also throttle legitimate users clicking real short
links, which is a worse outcome than the abuse it prevents — and had it
split into separate write/redirect budgets (see `rate_limiter.py`).

For the custom-alias race condition: I asked specifically "what happens if
two requests claim the same alias at the same time" — the first generated
version only had an application-level existence check, which has a
TOCTOU race. I required the DB unique constraint as the actual backstop and
had the endpoint handle the resulting `IntegrityError` with a proper 409.

### 4. Validation
- `tests/test_rate_limiting.py` — asserts the limiter actually returns 429
  after the threshold, and that `/health` is exempt (so monitoring isn't
  accidentally rate-limited)
- `tests/test_create_url.py::test_custom_alias_collision_returns_409` —
  covers the collision path
- Manual reasoning check (not just tests): walked through what happens if
  the in-memory cache/rate-limiter state is lost on process restart — both
  fail open safely (empty cache = DB read; empty counters = full budget
  again), not fail closed/locked-out. This matters because a fail-closed
  reliability feature is itself a reliability bug.

### Risks / trade-offs
- Both the cache and the rate limiter are single-process/in-memory. In a
  multi-instance deployment, abuse limits and cache state aren't shared
  across instances — an attacker could get `N × limit` by hitting different
  instances. Documented explicitly in `rate_limiter.py` and `cache.py` as
  the next thing to fix before this ships to a multi-instance environment
  (shared Redis-backed limiter/cache)
- Fixed-window allows up to 2x burst at window boundaries — accepted for
  this scope, would move to token bucket or sliding window if abuse in
  practice proved this insufficient
