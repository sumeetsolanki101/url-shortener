def test_create_endpoint_rate_limited_after_threshold(client):
    responses = []
    for i in range(25):
        r = client.post("/api/v1/urls", json={"long_url": f"https://example.com/{i}"})
        responses.append(r.status_code)
    assert 429 in responses
    assert responses.count(201) == 20  # limiter allows exactly `limit` per window


def test_health_endpoint_not_rate_limited(client):
    for _ in range(25):
        r = client.get("/health")
        assert r.status_code == 200
