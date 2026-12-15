"""HTTP API tests against the full app lifespan."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ranker.common.config import Settings
from ranker.online.store import UserFeatures
from ranker.serving.app import create_app, hash_user


@pytest.fixture(name="client")
def fixture_client(settings: Settings) -> TestClient:
    """A TestClient running the full app lifespan against the test artifact."""
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def test_healthz(client: TestClient) -> None:
    """Liveness always answers 200 ok."""
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readyz(client: TestClient) -> None:
    """Readiness is green once the artifact is loaded."""
    response = client.get("/readyz")
    assert response.status_code == 200
    assert response.json()["status"] == "ready"


def test_model_info(client: TestClient) -> None:
    """/v1/model reports the configured model version and a loaded artifact."""
    body = client.get("/v1/model").json()
    assert body["loaded"] is True
    assert body["model_version"] == "test-model"


def test_recommend_contract(client: TestClient) -> None:
    """A recommendation matches the response contract and headers."""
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
    """Excluded items never come back, and k is still filled."""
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
    """An unseen user gets recommendations, not a 404."""
    response = client.post("/v1/recommend", json={"user_id": "never-seen", "k": 3})
    assert response.status_code == 200
    assert len(response.json()["items"]) == 3


def test_invalid_k_is_rejected(client: TestClient) -> None:
    """k outside 1..50 is a 422."""
    assert client.post("/v1/recommend", json={"user_id": "u", "k": 0}).status_code == 422
    assert client.post("/v1/recommend", json={"user_id": "u", "k": 51}).status_code == 422


def test_unknown_field_is_rejected(client: TestClient) -> None:
    """Unknown request fields are a 422."""
    response = client.post("/v1/recommend", json={"user_id": "u", "surprise": 1})
    assert response.status_code == 422


def test_cache_hit_on_repeat(client: TestClient) -> None:
    """An identical second request is served from cache with the same items."""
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
    """A well-formed client request id is kept."""
    response = client.post(
        "/v1/recommend",
        json={"user_id": "api-u3"},
        headers={"X-Request-ID": "req_custom"},
    )
    assert response.json()["request_id"] == "req_custom"


def test_malformed_request_id_is_replaced(client: TestClient) -> None:
    """A malformed or oversized request id is replaced."""
    response = client.post(
        "/v1/recommend",
        json={"user_id": "api-u4"},
        headers={"X-Request-ID": "bad id\twith spaces" + "x" * 200},
    )
    assert response.json()["request_id"].startswith("req_")
    assert len(response.json()["request_id"]) <= 128


def test_context_fallback_is_reported(client: TestClient) -> None:
    """An unknown context falls back to global and reports it."""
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
    """A context with its own bucket is not flagged as degraded."""
    response = client.post(
        "/v1/recommend",
        json={"user_id": "api-u6", "k": 3, "context": {"surface": "home_feed", "locale": "en-US"}},
    )
    body = response.json()
    assert body["fallback_used"] is False
    assert body["fallback_reason"] is None
    assert "x-fallback" not in response.headers


def test_pipeline_error_serves_global_popularity(client: TestClient) -> None:
    """A ranking error is served from global popularity."""
    pipeline = client.app.state.pipeline  # type: ignore[attr-defined]

    def boom(*_: object, **__: object) -> None:
        """Always raise."""
        raise RuntimeError("ranker exploded")

    pipeline.recommend = boom
    response = client.post("/v1/recommend", json={"user_id": "api-err", "k": 3})
    assert response.status_code == 200
    body = response.json()
    assert len(body["items"]) == 3
    assert body["fallback_reason"] == "pipeline_error"


def test_metrics_endpoint(client: TestClient) -> None:
    """/metrics exposes the request counter."""
    response = client.get("/metrics")
    assert response.status_code == 200
    assert "ranker_requests_total" in response.text


def test_unready_without_artifact(tmp_path: Path) -> None:
    """Without an artifact the service runs but is unready and refuses to rank."""
    settings = Settings(
        _env_file=None,
        popularity_path=tmp_path / "missing.json",
        allow_missing_artifact=True,
        redis_url="",
    )
    with TestClient(create_app(settings)) as unready:
        assert unready.get("/readyz").status_code == 503
        assert unready.post("/v1/recommend", json={"user_id": "u"}).status_code == 503


def _ranked(retrieval_dir: Path, ranker_dir: Path) -> dict[str, object]:
    """Overrides that load retrieval and the ranker with a budget no test run can exhaust."""
    return {"retrieval_dir": retrieval_dir, "ranker_dir": ranker_dir, "request_timeout_ms": 60_000}


def _client(settings: Settings, **overrides: object) -> TestClient:
    """TestClient for an app built with ``settings`` updated by ``overrides``."""
    return TestClient(create_app(settings.model_copy(update=overrides)))


def test_overload_is_shed_with_429(settings: Settings) -> None:
    """Past ``max_inflight``, recommend returns 429 with Retry-After; other routes still work."""
    with _client(settings, max_inflight=0) as shed:
        response = shed.post("/v1/recommend", json={"user_id": "u"})
        assert response.status_code == 429
        assert response.headers["retry-after"] == "1"
        assert response.headers["x-request-id"].startswith("req_")
        assert shed.get("/healthz").status_code == 200
        assert "ranker_shed_total" in shed.get("/metrics").text


def test_deadline_skips_ranking_and_is_not_cached(settings: Settings) -> None:
    """With the budget spent, global popularity is served and not cached."""
    with _client(settings, request_timeout_ms=0) as late:
        payload = {"user_id": "late", "k": 3, "context": {"surface": "home_feed"}}
        first = late.post("/v1/recommend", json=payload)
        second = late.post("/v1/recommend", json=payload)
    assert first.status_code == 200
    assert first.json()["fallback_reason"] == "deadline_exceeded"
    assert len(first.json()["items"]) == 3
    assert second.headers["x-cache"] == "miss"


def test_request_log_hashes_user_and_includes_scores(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """The per-request log has a user hash, scored items and stage timings, not the raw id."""
    with caplog.at_level("INFO", logger="ranker"):
        client.post("/v1/recommend", json={"user_id": "secret-user", "k": 2})
    record = next(r for r in caplog.records if r.getMessage() == "recommend")
    fields = record.fields  # type: ignore[attr-defined]
    assert "user_id" not in fields
    assert fields["user_hash"] == hash_user("secret-user", "ranker")
    assert len(fields["items"]) == 2 and all(len(pair) == 2 for pair in fields["items"])
    assert {"cache_ms", "rank_ms", "candidate_count", "fallback_used"} <= set(fields)
    assert "secret-user" not in json.dumps(fields)


def test_known_users_are_served_from_retrieval(settings: Settings, retrieval_dir: Path) -> None:
    """With an artifact, users with history get two-tower items; others get no_history."""
    with _client(settings, retrieval_dir=retrieval_dir, request_timeout_ms=60_000) as tt:
        model = tt.get("/v1/model").json()
        assert model["retrieval"]["version"] == "two_tower-test"
        known = tt.post("/v1/recommend", json={"user_id": "u_000001", "k": 3}).json()
        assert known["model_version"] == "two_tower-test"
        assert known["fallback_used"] is False
        assert {i["source"] for i in known["items"]} == {"two_tower"}
        assert all(0.0 <= i["score"] <= 1.0 for i in known["items"])
        new = tt.post("/v1/recommend", json={"user_id": "brand-new", "k": 3}).json()
        assert new["fallback_reason"] == "no_history"


def test_corrupt_artifact_is_refused(
    settings: Settings, retrieval_dir: Path, tmp_path: Path
) -> None:
    """A checksum failure keeps the service on popularity instead of loading the model."""
    copy = tmp_path / "copy"
    shutil.copytree(retrieval_dir, copy)
    version = (copy / "LATEST").read_text().strip()
    vectors = copy / version / "item_vectors.npy"
    vectors.write_bytes(vectors.read_bytes()[:-4] + b"\x01\x02\x03\x04")
    with _client(settings, retrieval_dir=copy) as broken:
        assert broken.get("/v1/model").json()["retrieval"] is None
        body = broken.post("/v1/recommend", json={"user_id": "u_000001", "k": 3}).json()
        assert body["model_version"] == "test-model"
        assert {i["source"] for i in body["items"]} == {"popularity"}


def test_ranker_reorders_retrieval_candidates(
    settings: Settings, retrieval_dir: Path, ranker_dir: Path
) -> None:
    """With a matching ranker, known users are served ranker order with calibrated scores."""
    with _client(settings, **_ranked(retrieval_dir, ranker_dir)) as tt:
        model = tt.get("/v1/model").json()
        assert model["ranker"]["version"] == "ranker-test"
        body = tt.post("/v1/recommend", json={"user_id": "u_000001", "k": 5}).json()
        assert body["model_version"] == "ranker-test"
        assert body["fallback_used"] is False
        assert {i["source"] for i in body["items"]} == {"ranker"}
        assert all(0.0 <= i["score"] <= 1.0 for i in body["items"])


def test_corrupt_ranker_serves_retrieval_order(
    settings: Settings, retrieval_dir: Path, ranker_dir: Path, tmp_path: Path
) -> None:
    """A ranker that fails its checksum is not loaded; retrieval order is served."""
    copy = tmp_path / "ranker"
    shutil.copytree(ranker_dir, copy)
    version = (copy / "LATEST").read_text().strip()
    (copy / version / "calibration.npz").write_bytes(b"broken")
    with _client(settings, **_ranked(retrieval_dir, copy)) as tt:
        assert tt.get("/v1/model").json()["ranker"] is None
        body = tt.post("/v1/recommend", json={"user_id": "u_000001", "k": 5}).json()
        assert body["model_version"] == "two_tower-test"
        assert {i["source"] for i in body["items"]} == {"two_tower"}


def test_tight_budget_skips_the_ranker(
    settings: Settings, retrieval_dir: Path, ranker_dir: Path
) -> None:
    """When the remaining budget is below the ranker's, retrieval order is served uncached."""
    overrides = {**_ranked(retrieval_dir, ranker_dir), "ranker_budget_ms": 10**6}
    with _client(settings, **overrides) as tt:
        body = tt.post("/v1/recommend", json={"user_id": "u_000001", "k": 5}).json()
        assert body["fallback_reason"] == "ranker_skipped"
        assert {i["source"] for i in body["items"]} == {"two_tower"}


class FakeOnline:
    """Online features that know one user, who is absent from the artifacts."""

    def __init__(self, history: tuple[str, ...]) -> None:
        """Serve ``history`` for ``fresh-user``."""
        self.history = history

    async def user(self, user_id: str) -> UserFeatures | None:
        """Features for ``fresh-user`` only."""
        return UserFeatures(self.history, 4, 1.0) if user_id == "fresh-user" else None

    def info(self) -> dict[str, str]:
        """Minimal store description."""
        return {"backend": "fake"}


def test_online_history_personalises_users_new_since_the_build(
    settings: Settings, retrieval_dir: Path, ranker_dir: Path
) -> None:
    """A user unknown to the artifacts is ranked from online history as soon as it appears."""
    with _client(settings, **_ranked(retrieval_dir, ranker_dir)) as tt:
        before = tt.post("/v1/recommend", json={"user_id": "other-user", "k": 3}).json()
        assert before["fallback_reason"] == "no_history"
        pipeline = tt.app.state.pipeline  # type: ignore[attr-defined]
        history = tuple(pipeline.retriever.history_items("u_000001"))
        tt.app.state.online = FakeOnline(())  # type: ignore[attr-defined]
        assert (
            tt.post("/v1/recommend", json={"user_id": "fresh-user", "k": 3}).json()[
                "fallback_reason"
            ]
            == "no_history"
        )
        tt.app.state.online = FakeOnline(history)  # type: ignore[attr-defined]
        body = tt.post("/v1/recommend", json={"user_id": "fresh-user", "k": 3}).json()
        assert body["fallback_used"] is False
        assert {i["source"] for i in body["items"]} == {"ranker"}
        assert tt.get("/v1/model").json()["features"] == {"backend": "fake"}


def test_unreachable_feature_store_serves_artifact_features(
    settings: Settings, retrieval_dir: Path, ranker_dir: Path
) -> None:
    """With the store down, startup succeeds and known users are still ranked."""
    overrides = {
        **_ranked(retrieval_dir, ranker_dir),
        "features_redis_url": "redis://127.0.0.1:1/0",
    }
    with _client(settings, **overrides) as tt:
        info = tt.get("/v1/model").json()["features"]
        assert info["backend"] == "redis" and info["items"] == 0
        body = tt.post("/v1/recommend", json={"user_id": "u_000001", "k": 3}).json()
        assert body["fallback_used"] is False
        assert {i["source"] for i in body["items"]} == {"ranker"}


def _als(als_dir: Path, ranker_dir: Path) -> dict[str, object]:
    """Overrides that serve ALS candidates, re-ranked by the ranker under ``ranker_dir``."""
    return {
        "candidate_source": "als",
        "als_dir": als_dir,
        "als_ranker_dir": ranker_dir,
        "request_timeout_ms": 60_000,
    }


def test_als_candidates_are_reranked_when_configured(
    settings: Settings, als_dir: Path, ranker_als_dir: Path
) -> None:
    """With ALS configured and a ranker trained on ALS candidates, ALS candidates are ranked."""
    with _client(settings, **_als(als_dir, ranker_als_dir)) as app:
        model = app.get("/v1/model").json()
        assert model["retrieval"]["source"] == "als"
        assert model["retrieval"]["configured_source"] == "als"
        assert model["retrieval"]["version"] == "als-test"
        assert model["ranker"]["candidate_source"] == "als"
        body = app.post("/v1/recommend", json={"user_id": "u_000001", "k": 5}).json()
        assert body["model_version"] == "ranker-als-test"
        assert body["fallback_used"] is False
        assert {i["source"] for i in body["items"]} == {"ranker"}
        new = app.post("/v1/recommend", json={"user_id": "brand-new", "k": 3}).json()
        assert new["fallback_reason"] == "no_history"


def test_als_order_is_served_without_a_ranker(settings: Settings, als_dir: Path) -> None:
    """Without a ranker, ALS candidates are served in factor-score order with clipped scores."""
    with _client(settings, **_als(als_dir, Path("missing"))) as app:
        response = app.post("/v1/recommend", json={"user_id": "u_000001", "k": 5})
        body = response.json()
        assert response.headers["x-bucket"] == "als"
        assert body["model_version"] == "als-test"
        assert {i["source"] for i in body["items"]} == {"als"}
        assert all(0.0 <= i["score"] <= 1.0 for i in body["items"])


def test_a_two_tower_ranker_is_refused_over_als_candidates(
    settings: Settings, als_dir: Path, ranker_dir: Path
) -> None:
    """A ranker trained on two-tower candidates is not applied to ALS candidates."""
    with _client(settings, **_als(als_dir, ranker_dir)) as app:
        assert app.get("/v1/model").json()["ranker"] is None
        body = app.post("/v1/recommend", json={"user_id": "u_000001", "k": 5}).json()
        assert {i["source"] for i in body["items"]} == {"als"}


def test_broken_als_falls_back_to_the_two_tower_ranker(
    settings: Settings,
    als_dir: Path,
    retrieval_dir: Path,
    ranker_dir: Path,
    ranker_als_dir: Path,
    tmp_path: Path,
) -> None:
    """If the ALS artifact fails its checksum, two-tower candidates and their ranker serve."""
    copy = tmp_path / "als"
    shutil.copytree(als_dir, copy)
    version = (copy / "LATEST").read_text().strip()
    (copy / version / "gram.npy").write_bytes(b"broken")
    overrides = {**_als(copy, ranker_als_dir), "retrieval_dir": retrieval_dir}
    with _client(settings, **overrides, ranker_dir=ranker_dir) as app:
        model = app.get("/v1/model").json()
        assert model["retrieval"]["source"] == "two_tower"
        assert model["retrieval"]["configured_source"] == "als"
        assert model["ranker"]["version"] == "ranker-test"
        body = app.post("/v1/recommend", json={"user_id": "u_000001", "k": 5}).json()
        assert body["model_version"] == "ranker-test"
        assert {i["source"] for i in body["items"]} == {"ranker"}
    with _client(settings, **overrides) as app:
        assert app.get("/v1/model").json()["ranker"] is None
        body = app.post("/v1/recommend", json={"user_id": "u_000001", "k": 5}).json()
        assert {i["source"] for i in body["items"]} == {"two_tower"}


def test_missing_two_tower_falls_back_to_als(settings: Settings, als_dir: Path) -> None:
    """With two-tower configured but absent, ALS candidates are served."""
    with _client(settings, als_dir=als_dir, request_timeout_ms=60_000) as app:
        model = app.get("/v1/model").json()
        assert model["retrieval"]["source"] == "als"
        assert model["retrieval"]["configured_source"] == "two_tower"
        body = app.post("/v1/recommend", json={"user_id": "u_000001", "k": 3}).json()
        assert {i["source"] for i in body["items"]} == {"als"}


def test_model_info_reports_the_category_decay(
    settings: Settings, retrieval_dir: Path, ranker_dir: Path
) -> None:
    """The active decay is reported: the artifact's by default, the setting when given."""
    with _client(settings, **_ranked(retrieval_dir, ranker_dir)) as app:
        assert app.get("/v1/model").json()["ranker"]["category_decay"] == 1.0
    with _client(settings, **_ranked(retrieval_dir, ranker_dir), category_decay=0.6) as app:
        assert app.get("/v1/model").json()["ranker"]["category_decay"] == 0.6
        body = app.post("/v1/recommend", json={"user_id": "u_000001", "k": 5}).json()
        assert {i["source"] for i in body["items"]} == {"ranker"}


def test_model_info_reports_drift_and_data_times(
    settings: Settings, retrieval_dir: Path, ranker_dir: Path
) -> None:
    """Drift windows and artifact data times are reported; a zero window turns drift off."""
    drift = {"drift_window_s": 1e-6, "drift_min_requests": 1}
    with _client(settings, **_ranked(retrieval_dir, ranker_dir), **drift) as app:
        for user in ("u_000001", "u_000002"):
            app.post("/v1/recommend", json={"user_id": user, "k": 5})
        ranker = app.get("/v1/model").json()["ranker"]
        assert ranker["trained_through"] is not None
        assert ranker["drift"]["window_s"] == 1e-6 and ranker["drift"]["windows"] == 1
        metrics = app.get("/metrics").text
        assert 'ranker_artifact_data_timestamp_seconds{artifact="ranker"}' in metrics
        assert 'ranker_artifact_data_timestamp_seconds{artifact="popularity"}' in metrics
        assert "ranker_score_psi" in metrics
    with _client(settings, **_ranked(retrieval_dir, ranker_dir), drift_window_s=0) as app:
        assert app.get("/v1/model").json()["ranker"]["drift"] is None
