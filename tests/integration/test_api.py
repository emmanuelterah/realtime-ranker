from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ranker.common.config import Settings
from ranker.serving.app import create_app


@pytest.fixture
def client(settings: Settings) -> TestClient:
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def test_healthz(client: TestClient) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readyz(client: TestClient) -> None:
    response = client.get("/readyz")
    assert response.status_code == 200
    assert response.json()["status"] == "ready"


def test_model_info(client: TestClient) -> None:
    body = client.get("/v1/model").json()
    assert body["loaded"] is True
    assert body["model_version"] == "test-model"


def test_recommend_contract(client: TestClient) -> None:
    response = client.post("/v1/recommend", json={"user_id": "api-u1", "k": 5})
    assert response.status_code == 200

    body = response.json()
    assert body["request_id"].startswith("req_")
    assert body["model_version"] == "test-model"
    assert len(body["items"]) == 5
    assert [item["rank"] for item in body["items"]] == [1, 2, 3, 4, 5]
    assert all(0.0 <= item["score"] <= 1.0 for item in body["items"])
    assert response.headers["x-request-id"] == body["request_id"]
    assert "x-latency-ms" in response.headers
    assert response.headers["x-bucket"].startswith(
        ("surface_locale:", "surface:", "locale:", "global")
    )


def test_recommend_honours_exclusions(client: TestClient) -> None:
    first = client.post("/v1/recommend", json={"user_id": "api-u2", "k": 3}).json()
    excluded = [item["item_id"] for item in first["items"]]

    second = client.post(
        "/v1/recommend",
        json={"user_id": "api-u2", "k": 3, "exclude_items": excluded},
    ).json()

    returned = {item["item_id"] for item in second["items"]}
    assert not returned.intersection(excluded)
    assert len(returned) == 3


def test_unknown_user_is_not_an_error(client: TestClient) -> None:
    response = client.post("/v1/recommend", json={"user_id": "never-seen", "k": 3})
    assert response.status_code == 200
    assert len(response.json()["items"]) == 3


def test_invalid_k_is_rejected(client: TestClient) -> None:
    assert client.post("/v1/recommend", json={"user_id": "u", "k": 0}).status_code == 422
    assert client.post("/v1/recommend", json={"user_id": "u", "k": 51}).status_code == 422


def test_unknown_field_is_rejected(client: TestClient) -> None:
    response = client.post("/v1/recommend", json={"user_id": "u", "surprise": 1})
    assert response.status_code == 422


def test_cache_hit_on_repeat(client: TestClient) -> None:
    payload = {
        "user_id": "api-cache",
        "k": 4,
        "context": {"surface": "home_feed", "locale": "en-US"},
    }
    first = client.post("/v1/recommend", json=payload)
    second = client.post("/v1/recommend", json=payload)

    assert second.headers["x-cache"] == "hit"
    assert first.json()["items"] == second.json()["items"]


def test_request_id_is_echoed(client: TestClient) -> None:
    response = client.post(
        "/v1/recommend",
        json={"user_id": "api-u3"},
        headers={"X-Request-ID": "req_custom"},
    )
    assert response.json()["request_id"] == "req_custom"


def test_malformed_request_id_is_replaced(client: TestClient) -> None:
    response = client.post(
        "/v1/recommend",
        json={"user_id": "api-u4"},
        headers={"X-Request-ID": "bad id\twith spaces" + "x" * 200},
    )
    assert response.json()["request_id"].startswith("req_")
    assert len(response.json()["request_id"]) <= 128


def test_context_fallback_is_reported(client: TestClient) -> None:
    response = client.post(
        "/v1/recommend",
        json={"user_id": "api-u5", "k": 3, "context": {"surface": "nope", "locale": "zz-ZZ"}},
    )
    body = response.json()
    assert body["fallback_used"] is True
    assert body["fallback_reason"] == "global"
    assert response.headers["x-fallback"] == "global"
    metrics = client.get("/metrics").text
    assert 'ranker_fallback_total{reason="global"}' in metrics


def test_primary_bucket_is_not_a_fallback(client: TestClient) -> None:
    response = client.post(
        "/v1/recommend",
        json={"user_id": "api-u6", "k": 3, "context": {"surface": "home_feed", "locale": "en-US"}},
    )
    body = response.json()
    assert body["fallback_used"] is False
    assert body["fallback_reason"] is None
    assert "x-fallback" not in response.headers


def test_pipeline_error_serves_global_popularity(client: TestClient) -> None:
    pipeline = client.app.state.pipeline  # type: ignore[attr-defined]

    def boom(*_: object, **__: object) -> None:
        raise RuntimeError("ranker exploded")

    pipeline.recommend = boom
    response = client.post("/v1/recommend", json={"user_id": "api-err", "k": 3})
    assert response.status_code == 200
    body = response.json()
    assert len(body["items"]) == 3
    assert body["fallback_reason"] == "pipeline_error"


def test_metrics_endpoint(client: TestClient) -> None:
    response = client.get("/metrics")
    assert response.status_code == 200
    assert "ranker_requests_total" in response.text


def test_unready_without_artifact(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        popularity_path=tmp_path / "missing.json",
        allow_missing_artifact=True,
        redis_url="",
    )
    with TestClient(create_app(settings)) as unready:
        assert unready.get("/readyz").status_code == 503
        assert unready.post("/v1/recommend", json={"user_id": "u"}).status_code == 503
