"""Tests for probation after a swap: request stats, guardrails, rollback and the API."""

from __future__ import annotations

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from helpers import PipelineHolder, publish_ranker
from ranker.common.config import Settings
from ranker.serving.app import build_pipeline, create_app
from ranker.serving.pipeline import (
    REASON_DEADLINE,
    REASON_NO_HISTORY,
    REASON_RANKER_ERROR,
)
from ranker.serving.probation import (
    GuardCriteria,
    LoopLag,
    Probation,
    RecentRequests,
    RequestStats,
)
from ranker.serving.reload import ModelReloader, versions


def _stats(n: int, latency_ms: float = 5.0, reason: str | None = None) -> RequestStats:
    """``n`` requests with the same latency and fallback reason."""
    stats = RequestStats()
    for _ in range(n):
        stats.add(reason, latency_ms)
    return stats


def _probation(cfg: Settings, baseline: RequestStats, criteria: GuardCriteria) -> Probation:
    """A probation of a fresh pipeline against ``baseline``."""
    previous, candidate = build_pipeline(cfg), build_pipeline(cfg)
    return Probation(previous, ("old",), candidate, ("new",), baseline, criteria)


def _feed(probation: Probation, n: int, latency_ms: float = 5.0, reason: str | None = None) -> None:
    """Record ``n`` requests served by the probation's candidate."""
    for _ in range(n):
        probation.observe(probation.candidate.model_version, reason, latency_ms)


def test_request_stats_rates_and_p99() -> None:
    """Error and degraded rates count their reasons; p99 is the nearest-rank quantile."""
    stats = _stats(97)
    stats.add(REASON_RANKER_ERROR, 5.0)
    stats.add(REASON_DEADLINE, 5.0)
    stats.add(REASON_NO_HISTORY, 80.0)
    summary = stats.summary()
    assert summary == {"requests": 100, "error_rate": 0.01, "degraded_rate": 0.01, "p99_ms": 5.0}
    assert RequestStats().summary()["p99_ms"] is None


def test_recent_requests_keep_the_last_n_by_version() -> None:
    """Only the last ``size`` requests are kept, and ``of`` filters them by version."""
    recent = RecentRequests(size=3)
    for version in ("a", "a", "b", "a"):
        recent.add(version, None, 1.0)
    assert recent.of("a").count == 2 and recent.of("b").count == 1


def test_criteria_that_could_never_judge_are_rejected() -> None:
    """A non-positive probation or request count is a configuration error."""
    with pytest.raises(ValueError, match="probation_s"):
        GuardCriteria(probation_s=0)


def test_healthy_models_are_kept_once_probation_ends(cfg: Settings) -> None:
    """Requests like the baseline's wait out the probation and then pass."""
    probation = _probation(cfg, _stats(200), GuardCriteria(probation_s=60, min_requests=100))
    _feed(probation, 150)
    assert probation.verdict(now=probation.started_at + 59) is None
    verdict = probation.verdict(now=probation.started_at + 60)
    assert verdict is not None and verdict.passed and "150 requests" in verdict.reason


def test_errors_fail_probation_as_soon_as_enough_requests_are_in(cfg: Settings) -> None:
    """Two percent ranker errors fail before the probation time is up, not before
    ``min_requests``."""
    probation = _probation(cfg, _stats(200), GuardCriteria(probation_s=600, min_requests=100))
    _feed(probation, 49)
    _feed(probation, 1, reason=REASON_RANKER_ERROR)
    assert probation.verdict(now=probation.started_at) is None
    _feed(probation, 49)
    _feed(probation, 1, reason=REASON_RANKER_ERROR)
    verdict = probation.verdict(now=probation.started_at)
    assert verdict is not None and not verdict.passed and "error rate 0.0200" in verdict.reason


def test_degraded_responses_are_judged_against_the_baseline(cfg: Settings) -> None:
    """Ten percent deadlines pass over a baseline with eight; over one with none they fail."""
    criteria = GuardCriteria(probation_s=600, min_requests=100, max_degraded_increase=0.05)
    noisy = _stats(92)
    for _ in range(8):
        noisy.add(REASON_DEADLINE, 5.0)
    for baseline, passes in ((noisy, True), (_stats(100), False)):
        probation = _probation(cfg, baseline, criteria)
        _feed(probation, 90)
        _feed(probation, 10, reason=REASON_DEADLINE)
        assert (probation.verdict(now=probation.started_at) is None) is passes


def test_latency_fails_only_above_both_the_ratio_and_the_floor(cfg: Settings) -> None:
    """A p99 three times the baseline's fails only once it is also above ``min_p99_ms``."""
    criteria = GuardCriteria(probation_s=600, min_requests=100, max_p99_ratio=2.0, min_p99_ms=50)
    for latency, fails in ((30.0, False), (60.0, True)):
        probation = _probation(cfg, _stats(100, latency_ms=latency / 3), criteria)
        _feed(probation, 100, latency_ms=latency)
        verdict = probation.verdict(now=probation.started_at)
        assert (verdict is not None and not verdict.passed) is fails


def test_too_little_traffic_is_kept_with_a_note(cfg: Settings) -> None:
    """A probation that ends short of ``min_requests`` keeps the models and says why."""
    probation = _probation(cfg, RequestStats(), GuardCriteria(probation_s=10, min_requests=100))
    _feed(probation, 3, reason=REASON_RANKER_ERROR)
    probation.observe("another-version", None, 1.0)
    assert probation.stats.count == 3
    verdict = probation.verdict(now=probation.started_at + 10)
    assert verdict is not None and verdict.passed and "too few to judge" in verdict.reason


def test_loop_lag_samples_split_at_a_time() -> None:
    """``before`` gives the last samples before a time and ``since`` the ones after it."""
    lag = LoopLag()
    for at, value in ((1.0, 2.0), (2.0, 3.0), (3.0, 400.0), (4.0, 500.0)):
        lag.record(at, value)
    assert lag.before(3.0, 1) == [3.0] and lag.before(3.0, 5) == [2.0, 3.0]
    assert lag.since(3.0) == [400.0, 500.0]


@pytest.mark.asyncio
async def test_loop_lag_sees_a_blocked_event_loop() -> None:
    """Blocking the loop for 200 ms shows up as a lag sample of at least 150 ms."""
    lag = LoopLag(interval_s=0.01)
    task = asyncio.create_task(lag.run())
    await asyncio.sleep(0.05)
    time.sleep(0.2)
    await asyncio.sleep(0.05)
    task.cancel()
    assert max(value for _, value in lag.samples) >= 150


def test_loop_lag_after_a_swap_fails_probation(cfg: Settings) -> None:
    """Lag p99 above both twice the baseline and ``min_lag_ms`` is a breach on its own."""
    lag = LoopLag()
    criteria = GuardCriteria(probation_s=600, min_requests=10, min_lag_ms=100)
    for i in range(100):
        lag.record(time.time() - 100 + i * 0.1, 5.0)
    probation = Probation(
        build_pipeline(cfg), ("old",), build_pipeline(cfg), ("new",), _stats(10), criteria, lag=lag
    )
    _feed(probation, 10)
    assert probation.verdict() is None
    lag.record(time.time() + 1, 900.0)
    verdict = probation.verdict()
    assert verdict is not None and not verdict.passed and "loop lag p99 900.0" in verdict.reason
    assert probation.summary()["baseline"]["loop_lag_p99_ms"] == 5.0


def test_loop_lag_fails_probation_before_min_requests_after_lag_after_s(cfg: Settings) -> None:
    """With too few requests to judge, lag alone fails once ``lag_after_s`` has passed."""
    lag = LoopLag()
    criteria = GuardCriteria(probation_s=600, min_requests=500, lag_after_s=5)
    probation = Probation(
        build_pipeline(cfg), ("old",), build_pipeline(cfg), ("new",), _stats(10), criteria, lag=lag
    )
    lag.record(probation.started_at + 1, 900.0)
    assert probation.verdict(now=probation.started_at + 4) is None
    verdict = probation.verdict(now=probation.started_at + 5)
    assert verdict is not None and not verdict.passed and "loop lag" in verdict.reason


def _reloader(cfg: Settings, criteria: GuardCriteria) -> tuple[ModelReloader, PipelineHolder]:
    """A reloader with probation ``criteria`` and the holder it swaps into."""
    holder = PipelineHolder(build_pipeline(cfg))
    reloader = ModelReloader(
        cfg, lambda: build_pipeline(cfg), lambda: holder.pipeline, holder.swap, guard=criteria
    )
    return reloader, holder


@pytest.mark.asyncio
async def test_a_breach_rolls_back_and_the_publish_is_not_retried(cfg: Settings) -> None:
    """Errors on the new models swap the old ones back; the bad publish stays refused."""
    reloader, holder = _reloader(cfg, GuardCriteria(probation_s=600, min_requests=10))
    old = holder.pipeline
    for _ in range(20):
        reloader.observe(old.model_version, None, 5.0)
    publish_ranker(cfg.ranker_dir, "ranker-probation-1")
    assert [await reloader.check() for _ in range(2)] == ["pending", "swapped"]
    assert reloader.probation is not None and reloader.probation.baseline.count == 20
    assert await reloader.check() == "probation"
    for _ in range(10):
        reloader.observe("ranker-probation-1", REASON_RANKER_ERROR, 5.0)
    assert await reloader.check() == "rolled_back"
    assert holder.pipeline is old and reloader.probation is None
    assert "error rate" in str(reloader.info()["last_error"])
    assert await reloader.check() == "idle"


@pytest.mark.asyncio
async def test_healthy_models_are_kept_and_publishes_wait_for_probation(cfg: Settings) -> None:
    """A publish during probation waits; once probation passes, it is picked up."""
    reloader, holder = _reloader(cfg, GuardCriteria(probation_s=600, min_requests=10))
    publish_ranker(cfg.ranker_dir, "ranker-probation-2")
    assert [await reloader.check() for _ in range(2)] == ["pending", "swapped"]
    publish_ranker(cfg.ranker_dir, "ranker-probation-3")
    assert await reloader.check() == "probation"
    for _ in range(10):
        reloader.observe("ranker-probation-2", None, 5.0)
    assert reloader.probation is not None
    reloader.probation.started_at -= 600
    assert await reloader.check() == "kept"
    assert versions(holder.pipeline)["ranker"] == "ranker-probation-2"
    assert [await reloader.check() for _ in range(2)] == ["pending", "swapped"]
    assert versions(holder.pipeline)["ranker"] == "ranker-probation-3"


def test_the_api_records_live_requests_and_rolls_back(cfg: Settings) -> None:
    """Freshly ranked requests feed probation; a breach puts the old version back."""
    update = {
        "reload_interval_s": 3600,
        "rollback_probation_s": 3600,
        "rollback_min_requests": 3,
        "rollback_min_p99_ms": 0.0,
        "rollback_max_p99_ratio": 0.0,
    }
    with TestClient(create_app(cfg.model_copy(update=update))) as client:
        reloader = client.app.state.reloader  # type: ignore[attr-defined]
        publish_ranker(cfg.ranker_dir, "ranker-probation-4")
        for expected in ("pending", "swapped"):
            assert client.portal.call(reloader.check) == expected  # type: ignore[union-attr]
        for user in ("u_000001", "u_000002", "u_000003", "u_000001"):
            body = client.post("/v1/recommend", json={"user_id": user, "k": 5}).json()
            assert body["model_version"] == "ranker-probation-4"
        probation = client.get("/v1/model").json()["reload"]["probation"]
        assert probation["current"]["requests"] == 3 and probation["previous"] == "ranker-test"
        assert client.portal.call(reloader.check) == "rolled_back"  # type: ignore[union-attr]
        body = client.post("/v1/recommend", json={"user_id": "u_000004", "k": 5}).json()
        assert body["model_version"] == "ranker-test"
        assert client.get("/v1/model").json()["reload"]["last_result"] == "rolled_back"
