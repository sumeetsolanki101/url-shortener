"""
ORM models.

ShortURL: one row per shortened link. click_count is a denormalized counter
kept in sync with the Click table so analytics reads (the hot path — every
redirect potentially triggers an analytics-adjacent read) don't require a
COUNT() aggregate query.

Click: append-only event log, one row per redirect. Kept separate from
ShortURL so analytics can evolve (new dimensions, time-series queries)
without touching the redirect hot path's schema.
"""
from datetime import datetime, timezone

from sqlalchemy import (
    Column, Integer, String, DateTime, Boolean, ForeignKey, Index
)
from sqlalchemy.orm import relationship

from app.database import Base


def utcnow():
    return datetime.now(timezone.utc)


class ShortURL(Base):
    __tablename__ = "short_urls"

    id = Column(Integer, primary_key=True, index=True)
    short_code = Column(String(16), unique=True, index=True, nullable=False)
    long_url = Column(String(2048), nullable=False)
    is_custom_alias = Column(Boolean, default=False, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    click_count = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, default=utcnow, nullable=False)
    expires_at = Column(DateTime, nullable=True)
    owner_token_hash = Column(String(64), nullable=False)  # sha256 hex digest; see app/auth.py

    clicks = relationship("Click", back_populates="url", cascade="all, delete-orphan")


class Click(Base):
    __tablename__ = "clicks"

    id = Column(Integer, primary_key=True, index=True)
    url_id = Column(Integer, ForeignKey("short_urls.id"), nullable=False)
    clicked_at = Column(DateTime, default=utcnow, nullable=False, index=True)
    referrer = Column(String(512), nullable=True)
    user_agent = Column(String(512), nullable=True)
    ip_hash = Column(String(64), nullable=True)  # hashed, never raw IP (privacy)

    url = relationship("ShortURL", back_populates="clicks")


Index("ix_clicks_url_id_clicked_at", Click.url_id, Click.clicked_at)
