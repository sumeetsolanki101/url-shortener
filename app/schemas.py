"""Pydantic schemas — the API's public contract, kept separate from ORM models
so internal DB structure can change without breaking the API surface."""
from datetime import datetime
from typing import Optional, List

from pydantic import BaseModel, ConfigDict, Field, field_validator

ALLOWED_SCHEMES = ("http", "https")
CUSTOM_ALIAS_PATTERN = r"^[A-Za-z0-9_-]{4,16}$"


class ShortenRequest(BaseModel):
    long_url: str = Field(..., min_length=1, max_length=2048)
    custom_alias: Optional[str] = Field(
        None, min_length=4, max_length=16, pattern=CUSTOM_ALIAS_PATTERN
    )
    expires_in_days: Optional[int] = Field(None, ge=1, le=3650)

    @field_validator("long_url")
    @classmethod
    def validate_url(cls, v: str) -> str:
        v = v.strip()
        scheme = v.split("://", 1)[0].lower() if "://" in v else ""
        if scheme not in ALLOWED_SCHEMES:
            raise ValueError(
                f"URL must start with http:// or https:// (got scheme: '{scheme or 'none'}')"
            )
        return v


class ShortenResponse(BaseModel):
    short_code: str
    short_url: str
    long_url: str
    is_custom_alias: bool
    created_at: datetime
    expires_at: Optional[datetime]
    owner_token: str = Field(
        ..., description="Shown only once. Required in the X-Owner-Token header to delete this link."
    )


class URLMetadata(BaseModel):
    short_code: str
    long_url: str
    is_active: bool
    click_count: int
    created_at: datetime
    expires_at: Optional[datetime]

    model_config = ConfigDict(from_attributes=True)


class ClickEvent(BaseModel):
    clicked_at: datetime
    referrer: Optional[str]

    model_config = ConfigDict(from_attributes=True)


class AnalyticsResponse(BaseModel):
    short_code: str
    total_clicks: int
    clicks_last_7_days: dict  # {"YYYY-MM-DD": count}
    top_referrers: List[dict]  # [{"referrer": str, "count": int}]
    recent_clicks: List[ClickEvent]


class ErrorResponse(BaseModel):
    error: str
    detail: str
