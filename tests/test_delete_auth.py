def _create(client, url="https://example.com/owned"):
    return client.post("/api/v1/urls", json={"long_url": url}).json()


def test_create_response_includes_owner_token(client):
    created = _create(client)
    assert "owner_token" in created
    assert len(created["owner_token"]) > 20  # secrets.token_urlsafe(24) output


def test_delete_without_token_returns_401(client):
    created = _create(client)
    resp = client.delete(f"/api/v1/urls/{created['short_code']}")
    assert resp.status_code == 401


def test_delete_with_wrong_token_returns_403(client):
    created = _create(client)
    resp = client.delete(
        f"/api/v1/urls/{created['short_code']}",
        headers={"X-Owner-Token": "not-the-real-token"},
    )
    assert resp.status_code == 403


def test_delete_with_correct_token_succeeds(client):
    created = _create(client)
    resp = client.delete(
        f"/api/v1/urls/{created['short_code']}",
        headers={"X-Owner-Token": created["owner_token"]},
    )
    assert resp.status_code == 204


def test_delete_with_another_links_token_returns_403(client):
    """A valid token for a *different* link must not authorize deleting this one."""
    created_a = _create(client, "https://example.com/a")
    created_b = _create(client, "https://example.com/b")
    resp = client.delete(
        f"/api/v1/urls/{created_a['short_code']}",
        headers={"X-Owner-Token": created_b["owner_token"]},
    )
    assert resp.status_code == 403


def test_delete_unknown_code_returns_404_before_checking_auth(client):
    resp = client.delete(
        "/api/v1/urls/does-not-exist", headers={"X-Owner-Token": "irrelevant"}
    )
    assert resp.status_code == 404
