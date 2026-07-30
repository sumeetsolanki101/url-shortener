def test_create_short_url_returns_code(client):
    resp = client.post("/api/v1/urls", json={"long_url": "https://example.com/page"})
    assert resp.status_code == 201
    body = resp.json()
    assert body["short_code"]
    assert body["long_url"] == "https://example.com/page"
    assert body["is_custom_alias"] is False


def test_sequential_ids_produce_distinct_codes(client):
    codes = set()
    for i in range(5):
        resp = client.post("/api/v1/urls", json={"long_url": f"https://example.com/{i}"})
        codes.add(resp.json()["short_code"])
    assert len(codes) == 5


def test_rejects_invalid_scheme(client):
    resp = client.post("/api/v1/urls", json={"long_url": "javascript:alert(1)"})
    assert resp.status_code == 422


def test_rejects_missing_scheme(client):
    resp = client.post("/api/v1/urls", json={"long_url": "example.com"})
    assert resp.status_code == 422


def test_rejects_empty_url(client):
    resp = client.post("/api/v1/urls", json={"long_url": ""})
    assert resp.status_code == 422


def test_custom_alias_accepted(client):
    resp = client.post(
        "/api/v1/urls", json={"long_url": "https://example.com", "custom_alias": "my-link"}
    )
    assert resp.status_code == 201
    assert resp.json()["short_code"] == "my-link"
    assert resp.json()["is_custom_alias"] is True


def test_custom_alias_collision_returns_409(client):
    client.post("/api/v1/urls", json={"long_url": "https://example.com/a", "custom_alias": "taken"})
    resp = client.post("/api/v1/urls", json={"long_url": "https://example.com/b", "custom_alias": "taken"})
    assert resp.status_code == 409


def test_custom_alias_too_short_rejected(client):
    resp = client.post("/api/v1/urls", json={"long_url": "https://example.com", "custom_alias": "ab"})
    assert resp.status_code == 422


def test_reserved_alias_rejected(client):
    resp = client.post("/api/v1/urls", json={"long_url": "https://example.com", "custom_alias": "health"})
    assert resp.status_code == 400


def test_expiry_in_days_sets_future_expiry(client):
    resp = client.post(
        "/api/v1/urls", json={"long_url": "https://example.com", "expires_in_days": 7}
    )
    assert resp.status_code == 201
    assert resp.json()["expires_at"] is not None
