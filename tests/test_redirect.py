def _create(client, url="https://example.com/target"):
    return client.post("/api/v1/urls", json={"long_url": url}).json()


def test_redirect_follows_to_long_url(client):
    created = _create(client)
    resp = client.get(f"/{created['short_code']}", follow_redirects=False)
    assert resp.status_code == 302
    assert resp.headers["location"] == "https://example.com/target"


def test_unknown_code_returns_404(client):
    resp = client.get("/does-not-exist", follow_redirects=False)
    assert resp.status_code == 404


def test_redirect_served_from_cache_on_second_hit(client):
    created = _create(client)
    code = created["short_code"]
    first = client.get(f"/{code}", follow_redirects=False)
    second = client.get(f"/{code}", follow_redirects=False)
    assert first.status_code == second.status_code == 302
    assert first.headers["location"] == second.headers["location"]


def test_deactivated_url_returns_404(client):
    created = _create(client)
    code = created["short_code"]
    del_resp = client.delete(
        f"/api/v1/urls/{code}", headers={"X-Owner-Token": created["owner_token"]}
    )
    assert del_resp.status_code == 204
    resp = client.get(f"/{code}", follow_redirects=False)
    assert resp.status_code == 404


def test_expired_url_returns_410(client):
    # expires_in_days must be >=1 per schema; exercise expiry logic directly
    # against a manually-inserted past-expiry row to avoid waiting real time.
    from datetime import datetime, timedelta, timezone
    from app.main import app
    from app.database import get_db
    from app import models, auth

    override = app.dependency_overrides[get_db]
    db = next(override())
    url = models.ShortURL(
        short_code="pastex",
        long_url="https://example.com/expired",
        expires_at=datetime.now(timezone.utc) - timedelta(days=1),
        owner_token_hash=auth.hash_token(auth.generate_owner_token()),
    )
    db.add(url)
    db.commit()

    resp = client.get("/pastex", follow_redirects=False)
    assert resp.status_code == 410
