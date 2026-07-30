"""
Analytics module — added to the existing greenfield core as a brownfield
enhancement (see docs/SCENARIOS.md, Scenario B).

Impacted surfaces when this was added:
- models.py: new Click table (additive migration, no change to ShortURL's
  existing columns except the new denormalized click_count).
- main.py: click recording hooked into the existing GET /{code} redirect
  handler as a background task (must not add latency to the redirect).
- New read-only endpoint: GET /api/v1/urls/{code}/analytics.

Kept as its own module rather than inlined into main.py so the aggregation
logic is independently unit-testable and the redirect handler stays thin.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import Click, ShortURL


def record_click(db: Session, url: ShortURL, referrer: str | None, user_agent: str | None, ip_hash: str | None):
    """Runs as a FastAPI BackgroundTask — executes *after* the redirect
    response is already sent, so it never adds latency to the user-facing
    redirect."""
    click = Click(url_id=url.id, referrer=referrer, user_agent=user_agent, ip_hash=ip_hash)
    db.add(click)
    # Denormalized counter kept in sync in the same transaction as the event
    # row, so total_clicks and the event log can never drift apart.
    db.query(ShortURL).filter(ShortURL.id == url.id).update(
        {ShortURL.click_count: ShortURL.click_count + 1}
    )
    db.commit()


def build_analytics(db: Session, url: ShortURL) -> dict:
    now = datetime.now(timezone.utc)
    seven_days_ago = now - timedelta(days=7)

    recent = (
        db.query(Click)
        .filter(Click.url_id == url.id, Click.clicked_at >= seven_days_ago)
        .all()
    )

    clicks_by_day = Counter()
    for c in recent:
        clicks_by_day[c.clicked_at.strftime("%Y-%m-%d")] += 1
    # ensure all 7 days present even with zero clicks (predictable shape for API consumers)
    clicks_last_7_days = {
        (now - timedelta(days=i)).strftime("%Y-%m-%d"): 0 for i in range(6, -1, -1)
    }
    clicks_last_7_days.update(dict(clicks_by_day))

    referrer_counts = Counter(c.referrer or "direct" for c in recent)
    top_referrers = [
        {"referrer": ref, "count": count}
        for ref, count in referrer_counts.most_common(5)
    ]

    latest = (
        db.query(Click)
        .filter(Click.url_id == url.id)
        .order_by(Click.clicked_at.desc())
        .limit(10)
        .all()
    )

    return {
        "short_code": url.short_code,
        "total_clicks": url.click_count,
        "clicks_last_7_days": clicks_last_7_days,
        "top_referrers": top_referrers,
        "recent_clicks": latest,
    }
