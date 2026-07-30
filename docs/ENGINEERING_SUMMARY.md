# Final Engineering Summary

## Plan and rationale

The assignment asked for a URL shortener with core APIs, analytics, and
reliability features, executed to demonstrate AI-*assisted* (not AI-*autonomous*)
engineering. I sequenced the work to mirror how this would actually happen
in a real codebase:

1. **Greenfield** — build the core shortening/redirect service first, since
   nothing else (analytics, reliability features) has anything to attach to
   without it.
2. **Brownfield** — add analytics as an enhancement to that working system,
   doing explicit impact analysis (which modules/data flows are touched)
   before writing code, exactly as the assignment's brownfield requirement
   describes.
3. **Ambiguous** — treat "reliability and abuse protection" as the
   underspecified requirement it actually is in the source document,
   interpret it explicitly and defensibly, and implement within that
   stated scope rather than guessing at the broadest possible reading.

At every step, AI was used *within* a task I had already scoped — with
stated intent, constraints, and acceptance criteria — not to generate the
system architecture or make product decisions unsupervised. Every
non-trivial output was run, tested, and reviewed before acceptance; several
were corrected or restructured after review (full record in
`AI_TRACEABILITY_LOG.md`).

## Artifacts produced

- **Working prototype**: `app/` — FastAPI service, 6 endpoints, runs
  end-to-end via `uvicorn app.main:app` (see `README.md` for setup);
  optionally runs with shared Redis-backed state via `REDIS_URL`
- **Test suite**: `tests/` — 35 automated tests, all passing (27 core +
  8 covering delete auth and Redis-backed multi-instance behavior)
- **Architecture overview**: `docs/ARCHITECTURE.md`
- **Three required scenarios** with decomposition/execution/validation:
  `docs/SCENARIOS.md`
- **AI traceability log**: `docs/AI_TRACEABILITY_LOG.md` (includes a
  second iteration covering the auth and Redis work)
- **Testing approach and trade-offs**: `docs/TESTING_AND_TRADEOFFS.md`
- **This summary**: `docs/ENGINEERING_SUMMARY.md`

## Risks, trade-offs, and validation (consolidated)

The detailed per-decision rationale lives in `ARCHITECTURE.md` and
`SCENARIOS.md`; the headline risks accepted for this prototype's scope,
updated after a second iteration that closed two of the original gaps:

- **Delete authorization** — resolved via per-link owner tokens (iteration
  2). Remaining gap: no user-account system, so there's no way to manage
  "my links" as a set — a deliberate scope boundary, not an oversight.
- **Multi-instance cache/rate-limiter state** — resolved via optional
  Redis-backed shared state (iteration 2), with automatic fallback to the
  original in-memory behavior when `REDIS_URL` isn't configured or Redis is
  unreachable. The service still runs with zero external infra by default.
- **SQLite** — fine for this prototype's scale and setup simplicity; the
  ORM boundary makes swapping to Postgres a config change, not a rewrite.
- **Sequential short codes** — a conscious performance/simplicity trade-off
  that leaks approximate volume/order; would revisit if enumeration privacy
  became a stated requirement.

Validation performed: 35 automated tests (27 from the original submission +
8 covering delete auth and Redis-backed cache/rate-limiting), run and
passing in both configurations (with and without `REDIS_URL`). Live manual
verification covered both new features end-to-end: two real server
processes sharing one Redis, confirming the create-rate-limit budget is
genuinely shared (not doubled) and that a delete on one instance evicts the
cache on the other; plus the full auth flow (401 → 403 → 204) against a
running instance. See `TESTING_AND_TRADEOFFS.md` and
`AI_TRACEABILITY_LOG.md` ("Iteration 2") for the full detail.

## Assumptions made

- "From scratch" (Section 2) meant building the core service myself in this
  session rather than importing an existing shortener library — treated as
  the greenfield scenario.
- The assignment's Section 4 items (task decomposition, codebase reasoning,
  AI-assisted execution, validation) apply *per scenario*, which is why
  `SCENARIOS.md` repeats that structure three times rather than doing it
  once globally.
- "Production-quality" for a multi-hour prototype means: correct, tested,
  documented, and honest about its own limitations — not that every
  production concern (auth, horizontal scaling, observability/metrics,
  CI/CD) is actually built out. Those are named explicitly as limitations
  rather than either being skipped silently or over-built at the expense of
  the core deliverable.

## Limitations

Consolidated from `TESTING_AND_TRADEOFFS.md`: no full user-account system
(delete auth is per-link token, not per-user), SQLite rather than a
production DB, Redis is optional so the in-memory single-process caveat
still applies whenever it isn't configured, sequential codes, no
load/concurrency testing under real parallel traffic, no admin/moderation
tooling. Each is a scoping decision made explicitly, not an oversight — and
each is written down here so it can be challenged and discussed in review
rather than discovered by surprise.

## Closing note on process

The engineering judgment calls in this submission — where to put the
security backstop on custom aliases, why redirect latency can't wait on
analytics, why a shared abuse budget across write and redirect paths is the
wrong design, which datetime bug actually needed fixing at the root cause
versus patched at one call site — were mine, made by reviewing and tracing
what AI generated rather than accepting it on read-through. That's the
distinction the assignment is evaluating, and it's reflected throughout
`AI_TRACEABILITY_LOG.md` and `SCENARIOS.md` rather than asserted here alone.
