"""
URL Shortener — main application.

Endpoints:
  POST   /api/v1/urls                    create a short URL
  GET    /api/v1/urls/{code}              get metadata for a short URL
  GET    /api/v1/urls/{code}/analytics    click analytics
  DELETE /api/v1/urls/{code}              deactivate (soft delete)
  GET    /{code}                          redirect to the long URL
  GET    /health                          liveness check
"""
import hashlib
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI, Depends, HTTPException, BackgroundTasks, Request, Header
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app import models, schemas, analytics, auth
from app.database import engine, get_db
from app.shortener import encode_base62, is_reserved
from app.cache import redirect_cache
from app.rate_limiter import RateLimitMiddleware

models.Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="URL Shortener",
    version="1.0.0",
    description="Interview assignment prototype — AI-assisted engineering execution.",
)
app.add_middleware(RateLimitMiddleware)


def _hash_ip(request: Request) -> str | None:
    ip = request.client.host if request.client else None
    if not ip:
        return None
    return hashlib.sha256(ip.encode()).hexdigest()[:16]


def _is_expired(expires_at) -> bool:
    """SQLite drops tzinfo on round-trip, so a value read back from the DB
    is naive even though it was written as UTC-aware. Normalize before
    comparing rather than letting this crash comparisons intermittently."""
    if expires_at is None:
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at < datetime.now(timezone.utc)


def _get_active_url_or_404(db: Session, code: str) -> models.ShortURL:
    url = db.query(models.ShortURL).filter(models.ShortURL.short_code == code).first()
    if url is None:
        raise HTTPException(status_code=404, detail="Short URL not found")
    return url


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/api/v1/urls", response_model=schemas.ShortenResponse, status_code=201)
def create_short_url(payload: schemas.ShortenRequest, db: Session = Depends(get_db)):
    expires_at = None
    if payload.expires_in_days:
        expires_at = datetime.now(timezone.utc) + timedelta(days=payload.expires_in_days)

    owner_token = auth.generate_owner_token()
    owner_token_hash = auth.hash_token(owner_token)

    if payload.custom_alias:
        if is_reserved(payload.custom_alias):
            raise HTTPException(status_code=400, detail=f"'{payload.custom_alias}' is a reserved path")
        existing = (
            db.query(models.ShortURL)
            .filter(models.ShortURL.short_code == payload.custom_alias)
            .first()
        )
        if existing:
            raise HTTPException(status_code=409, detail="Custom alias already in use")
        url = models.ShortURL(
            short_code=payload.custom_alias,
            long_url=payload.long_url,
            is_custom_alias=True,
            expires_at=expires_at,
            owner_token_hash=owner_token_hash,
        )
        db.add(url)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            # race: another request grabbed the same alias between check and commit
            raise HTTPException(status_code=409, detail="Custom alias already in use")
        db.refresh(url)
    else:
        # Auto-generated code: insert first to obtain the auto-increment id,
        # then derive the base62 code from that id and update the row.
        url = models.ShortURL(
            short_code="__pending__", long_url=payload.long_url, expires_at=expires_at,
            owner_token_hash=owner_token_hash,
        )
        db.add(url)
        db.commit()
        db.refresh(url)
        url.short_code = encode_base62(url.id)
        db.commit()
        db.refresh(url)

    return schemas.ShortenResponse(
        short_code=url.short_code,
        short_url=f"http://localhost:8000/{url.short_code}",
        long_url=url.long_url,
        is_custom_alias=url.is_custom_alias,
        created_at=url.created_at,
        expires_at=url.expires_at,
        owner_token=owner_token,
    )


@app.get("/api/v1/urls/{code}", response_model=schemas.URLMetadata)
def get_url_metadata(code: str, db: Session = Depends(get_db)):
    url = _get_active_url_or_404(db, code)
    return url


@app.get("/api/v1/urls/{code}/analytics", response_model=schemas.AnalyticsResponse)
def get_analytics(code: str, db: Session = Depends(get_db)):
    url = _get_active_url_or_404(db, code)
    return analytics.build_analytics(db, url)


@app.delete("/api/v1/urls/{code}", status_code=204)
def deactivate_url(
    code: str,
    db: Session = Depends(get_db),
    x_owner_token: str | None = Header(default=None, alias="X-Owner-Token"),
):
    url = _get_active_url_or_404(db, code)

    if x_owner_token is None:
        raise HTTPException(status_code=401, detail="X-Owner-Token header is required to delete a short URL")
    if not auth.verify_token(x_owner_token, url.owner_token_hash):
        raise HTTPException(status_code=403, detail="Invalid owner token for this short URL")

    url.is_active = False
    db.commit()
    redirect_cache.invalidate(code)
    return None


@app.get("/{code}")
def redirect(code: str, request: Request, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    cached = redirect_cache.get(code)
    if cached == "GONE":
        raise HTTPException(status_code=404, detail="Short URL not found")

    if cached is not None:
        long_url, expires_at_iso = cached
        if expires_at_iso and _is_expired(datetime.fromisoformat(expires_at_iso)):
            redirect_cache.invalidate(code)
        else:
            url = _get_active_url_or_404(db, code)  # needed for click recording
            background_tasks.add_task(
                analytics.record_click, db, url,
                request.headers.get("referer"), request.headers.get("user-agent"), _hash_ip(request),
            )
            return RedirectResponse(url=long_url, status_code=302)

    url = db.query(models.ShortURL).filter(models.ShortURL.short_code == code).first()
    if url is None or not url.is_active:
        redirect_cache.set(code, "GONE")
        raise HTTPException(status_code=404, detail="Short URL not found")

    if _is_expired(url.expires_at):
        raise HTTPException(status_code=410, detail="This short URL has expired")

    redirect_cache.set(code, (url.long_url, url.expires_at.isoformat() if url.expires_at else None))

    background_tasks.add_task(
        analytics.record_click, db, url,
        request.headers.get("referer"), request.headers.get("user-agent"), _hash_ip(request),
    )
    return RedirectResponse(url=url.long_url, status_code=302)
