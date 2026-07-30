def _create(client, url="https://example.com/track"):
    return client.post("/api/v1/urls", json={"long_url": url}).json()


def test_analytics_starts_at_zero_clicks(client):
    created = _create(client)
    resp = client.get(f"/api/v1/urls/{created['short_code']}/analytics")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total_clicks"] == 0
    assert len(body["clicks_last_7_days"]) == 7


def test_analytics_counts_increment_after_redirects(client):
    created = _create(client)
    code = created["short_code"]
    for _ in range(3):
        client.get(f"/{code}", follow_redirects=False)

    resp = client.get(f"/api/v1/urls/{code}/analytics")
    assert resp.status_code == 200
    assert resp.json()["total_clicks"] == 3


def test_analytics_for_unknown_code_returns_404(client):
    resp = client.get("/api/v1/urls/nope/analytics")
    assert resp.status_code == 404


def test_analytics_tracks_referrer(client):
    created = _create(client)
    code = created["short_code"]
    client.get(f"/{code}", follow_redirects=False, headers={"referer": "https://twitter.com"})

    resp = client.get(f"/api/v1/urls/{code}/analytics")
    referrers = resp.json()["top_referrers"]
    assert any(r["referrer"] == "https://twitter.com" for r in referrers)
