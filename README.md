# URL Shortener — Interview Assignment Prototype

A working URL shortener service with core APIs, click analytics, and
reliability features (caching, rate limiting, expiry), built to demonstrate
AI-assisted, engineer-led software delivery.

**Start here for the full submission:**
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — components, control flow, key design decisions
- [`docs/SCENARIOS.md`](docs/SCENARIOS.md) — the three required scenarios (greenfield, brownfield, ambiguous), each with decomposition → execution → validation
- [`docs/AI_TRACEABILITY_LOG.md`](docs/AI_TRACEABILITY_LOG.md) — what AI generated, what I edited or rejected, and why
- [`docs/TESTING_AND_TRADEOFFS.md`](docs/TESTING_AND_TRADEOFFS.md) — testing approach, coverage, known limitations
- [`docs/ENGINEERING_SUMMARY.md`](docs/ENGINEERING_SUMMARY.md) — final summary: plan, risks, assumptions, limitations

## Setup

Requires Python 3.11+.

```bash
cd url-shortener
python3 -m venv .venv && source .venv/bin/activate   # optional but recommended
pip install -r requirements.txt

# run the server
uvicorn app.main:app --reload --port 8000
```

The service is now at `http://localhost:8000`. Interactive API docs (Swagger UI)
are auto-generated at `http://localhost:8000/docs`.

A SQLite file (`url_shortener.db`) is created automatically on first run —
no external database setup needed.

### Optional: shared cache/rate-limiting across multiple instances (Redis)

By default the service uses in-memory caching and rate limiting — zero
extra setup, but state isn't shared if you run more than one instance.
To enable shared state across instances, set `REDIS_URL` before starting:

```bash
export REDIS_URL="redis://localhost:6379/0"
uvicorn app.main:app --reload --port 8000
```

If `REDIS_URL` is set but Redis isn't reachable, the service logs a warning
and falls back to in-memory automatically — it will never fail to start
because of this.

## Run the tests

```bash
pytest tests/ -v
```

35 tests, all passing, covering URL creation, redirects, analytics, custom
aliases, expiry, rate limiting, delete authorization, and Redis-backed
cache/rate-limit sharing (Redis-specific tests skip automatically if Redis
isn't installed — the suite passes either way). See
`docs/TESTING_AND_TRADEOFFS.md` for what's covered and what's deliberately
out of scope for a prototype.

## Quick manual walkthrough

```bash
# create a short URL — response includes a one-time owner_token
curl -X POST http://localhost:8000/api/v1/urls \
  -H "Content-Type: application/json" \
  -d '{"long_url": "https://www.charlesschwab.com/careers"}'
# -> {"short_code": "1", "short_url": "http://localhost:8000/1", "owner_token": "...", ...}

# follow it
curl -i http://localhost:8000/1
# -> 302 redirect to the long URL

# check analytics
curl http://localhost:8000/api/v1/urls/1/analytics

# create a custom alias
curl -X POST http://localhost:8000/api/v1/urls \
  -H "Content-Type: application/json" \
  -d '{"long_url": "https://example.com", "custom_alias": "my-link"}'

# delete requires the owner_token from creation (401 without it, 403 if wrong)
curl -i -X DELETE http://localhost:8000/api/v1/urls/1 \
  -H "X-Owner-Token: <the owner_token from the create response>"
```

## Project layout

```
app/
  main.py          # FastAPI app, routes
  models.py        # SQLAlchemy ORM models (ShortURL, Click)
  schemas.py       # Pydantic request/response contracts
  database.py      # DB engine/session setup
  shortener.py     # base62 short-code generation
  analytics.py     # click recording + aggregation (brownfield addition)
  auth.py          # per-link owner token generation/verification (delete auth)
  cache.py         # TTL cache for the redirect hot path (in-memory or Redis)
  rate_limiter.py  # abuse-protection middleware (in-memory or Redis)
tests/             # pytest suite (35 tests)
docs/               # architecture, scenarios, testing, AI traceability, summary
```
