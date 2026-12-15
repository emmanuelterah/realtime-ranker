"""Tests for shadow scoring: trial measures, verdicts, and the reloader and API around them."""

from __future__ import annotations

import json
import shutil
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from ranker.common.config import Settings
from ranker.common.schemas import RequestContext
from ranker.serving.app import build_pipeline, create_app
from ranker.serving.pipeline import RankingPipeline
from ranker.serving.reload import ModelReloader, versions
from ranker.serving.shadow import ShadowCriteria, ShadowTrial

CONTEXT = RequestContext()


class _BrokenBooster:
    """A booster whose every prediction raises."""

    def predict(self, x: np.ndarray, **kwargs: object) -> np.ndarray:
        """Raise."""
        del x, kwargs
        raise RuntimeError("booster broke")


@pytest.fixture(name="cfg")
def fixture_cfg(
    settings: Settings, retrieval_dir: Path, ranker_dir: Path, tmp_path: Path
) -> Settings:
    """Settings over the retrieval artifact and a writable copy of the ranker root."""
    ranker = tmp_path / "ranker"
    shutil.copytree(ranker_dir, ranker)
    return settings.model_copy(
        update={"retrieval_dir": retrieval_dir, "ranker_dir": ranker, "request_timeout_ms": 60_000}
    )


def _publish(root: Path, version: str) -> None:
    """Copy the fixture's ``ranker-test`` to ``version`` and point ``LATEST`` at it."""
    shutil.copytree(root / "ranker-test", root / version)
    manifest = json.loads((root / version / "manifest.json").read_text(encoding="utf-8"))
    (root / version / "manifest.json").write_text(json.dumps({**manifest, "version": version}))
    (root / "LATEST").write_text(version + "\n", encoding="utf-8")


def _run(trial: ShadowTrial, serving: RankingPipeline, n: int) -> None:
    """Offer ``n`` requests for different users to ``trial``, served by ``serving``."""
    assert serving.retriever is not None
    for user in serving.retriever.users[:n]:
        served = serving.recommend(CONTEXT, 10, user_id=user)
        if trial.wants():
            trial.observe(CONTEXT, 10, [], user, None, served)


def test_criteria_that_could_never_finish_are_rejected() -> None:
    """Zero requests, zero sampling or a non-positive timeout is a configuration error."""
    for bad in (
        {"requests": 0},
        {"requests": 5, "sample_every": 0},
        {"requests": 5, "timeout_s": 0},
    ):
        with pytest.raises(ValueError, match="shadow"):
            ShadowCriteria(**bad)  # type: ignore[arg-type]


def test_an_identical_candidate_passes_with_full_overlap(cfg: Settings) -> None:
    """The same models ranked twice overlap fully, with zero score PSI, and pass."""
    serving, candidate = build_pipeline(cfg), build_pipeline(cfg)
    trial = ShadowTrial(candidate, (), ShadowCriteria(requests=10), 0.0)
    _run(trial, serving, 9)
    assert trial.verdict() is None
    _run(trial, serving, 30)
    assert trial.requests == 10 and not trial.wants()
    summary = trial.summary()
    assert summary["overlap"] == 1.0 and summary["score_psi"] == 0.0 and summary["error_rate"] == 0
    verdict = trial.verdict()
    assert verdict is not None and verdict.passed and "overlap 1.0" in verdict.reason


def test_sampling_ranks_one_offered_request_in_n(cfg: Settings) -> None:
    """With ``sample_every=3`` nine offered requests give three shadow rankings."""
    serving = build_pipeline(cfg)
    trial = ShadowTrial(build_pipeline(cfg), (), ShadowCriteria(requests=100, sample_every=3), 0.0)
    _run(trial, serving, 9)
    assert trial.requests == 3


def test_a_candidate_that_raises_fails_on_its_error_rate(cfg: Settings) -> None:
    """Every request hitting ``ranker_error`` fails the trial on errors."""
    serving = build_pipeline(cfg)
    assert serving.ranker is not None
    broken = RankingPipeline(
        serving.store, "m", serving.retriever, 20, replace(serving.ranker, booster=_BrokenBooster())
    )
    trial = ShadowTrial(broken, (), ShadowCriteria(requests=5), 0.0)
    _run(trial, serving, 5)
    verdict = trial.verdict()
    assert verdict is not None and not verdict.passed and "error rate 1.0" in verdict.reason


def test_a_candidate_ranking_something_else_fails_on_overlap(cfg: Settings) -> None:
    """Popularity alone, against the ranker's lists, falls below a high overlap bound."""
    serving = build_pipeline(cfg)
    popularity = RankingPipeline(serving.store, "popularity")
    trial = ShadowTrial(popularity, (), ShadowCriteria(requests=10, min_overlap=0.9), 0.0)
    _run(trial, serving, 10)
    verdict = trial.verdict()
    assert verdict is not None and not verdict.passed and "overlap" in verdict.reason


def test_a_slow_candidate_fails_on_latency(cfg: Settings) -> None:
    """A p99 bound below any real latency fails the trial."""
    serving = build_pipeline(cfg)
    trial = ShadowTrial(build_pipeline(cfg), (), ShadowCriteria(requests=3, max_p99_ms=0.0), 0.0)
    _run(trial, serving, 3)
    verdict = trial.verdict()
    assert verdict is not None and not verdict.passed and "p99" in verdict.reason


def test_a_trial_short_of_traffic_fails_at_the_timeout(cfg: Settings) -> None:
    """Too few requests by the timeout fails the trial; before it, it keeps waiting."""
    trial = ShadowTrial(build_pipeline(cfg), (), ShadowCriteria(requests=5, timeout_s=60), 0.0)
    assert trial.verdict(now=trial.started_at + 59) is None
    verdict = trial.verdict(now=trial.started_at + 60)
    assert verdict is not None and not verdict.passed and "0 of 5" in verdict.reason


class _Holder:
    """The serving pipeline, as the app state holds it."""

    def __init__(self, pipeline: RankingPipeline) -> None:
        """Serve ``pipeline``."""
        self.pipeline = pipeline

    def swap(self, pipeline: RankingPipeline) -> None:
        """Serve ``pipeline`` from now on."""
        self.pipeline = pipeline


def _reloader(cfg: Settings, criteria: ShadowCriteria) -> tuple[ModelReloader, _Holder]:
    """A reloader with shadow ``criteria`` and the holder it swaps into."""
    holder = _Holder(build_pipeline(cfg))
    reloader = ModelReloader(
        cfg, lambda: build_pipeline(cfg), lambda: holder.pipeline, holder.swap, criteria
    )
    return reloader, holder


@pytest.mark.asyncio
async def test_a_candidate_serves_only_after_its_trial_passes(cfg: Settings) -> None:
    """A checked candidate is shadowed first and swapped in once its trial passes."""
    reloader, holder = _reloader(cfg, ShadowCriteria(requests=5))
    old = holder.pipeline
    _publish(cfg.ranker_dir, "ranker-shadow-1")
    assert await reloader.check() == "pending"
    assert await reloader.check() == "shadowing"
    assert holder.pipeline is old and reloader.trial is not None
    assert await reloader.check() == "shadowing"
    _run(reloader.trial, old, 5)
    assert await reloader.check() == "swapped"
    assert versions(holder.pipeline)["ranker"] == "ranker-shadow-1" and reloader.trial is None
    assert await reloader.check() == "idle"


@pytest.mark.asyncio
async def test_a_failed_trial_keeps_serving_and_is_not_retried(cfg: Settings) -> None:
    """A trial that fails rejects its candidate once; the serving pipeline stays."""
    reloader, holder = _reloader(cfg, ShadowCriteria(requests=2, max_p99_ms=0.0))
    old = holder.pipeline
    _publish(cfg.ranker_dir, "ranker-shadow-2")
    assert await reloader.check() == "pending"
    assert await reloader.check() == "shadowing"
    assert reloader.trial is not None
    _run(reloader.trial, old, 2)
    assert await reloader.check() == "rejected"
    assert holder.pipeline is old and "p99" in str(reloader.info()["last_error"])
    assert await reloader.check() == "idle"


@pytest.mark.asyncio
async def test_a_newer_publish_supersedes_a_running_trial(cfg: Settings) -> None:
    """Publishing again during a trial drops it and shadows the newer candidate instead."""
    reloader, _ = _reloader(cfg, ShadowCriteria(requests=5))
    _publish(cfg.ranker_dir, "ranker-shadow-3")
    assert await reloader.check() == "pending"
    assert await reloader.check() == "shadowing"
    _publish(cfg.ranker_dir, "ranker-shadow-4")
    assert await reloader.check() == "pending" and reloader.trial is None
    assert await reloader.check() == "shadowing"
    assert reloader.trial is not None
    assert reloader.trial.candidate.model_version == "ranker-shadow-4"


def test_the_api_shadows_live_requests_then_promotes(cfg: Settings) -> None:
    """Live requests feed the trial after their responses; the candidate then serves."""
    update = {"reload_interval_s": 3600, "shadow_requests": 3, "shadow_sample_every": 1}
    with TestClient(create_app(cfg.model_copy(update=update))) as client:
        reloader = client.app.state.reloader  # type: ignore[attr-defined]
        _publish(cfg.ranker_dir, "ranker-shadow-5")
        for expected in ("pending", "shadowing"):
            assert client.portal.call(reloader.check) == expected  # type: ignore[union-attr]
        for user in ("u_000001", "u_000002", "u_000003"):
            body = client.post("/v1/recommend", json={"user_id": user, "k": 5}).json()
            assert body["model_version"] == "ranker-test"
        shadow = client.get("/v1/model").json()["reload"]["shadow"]
        assert shadow["requests"] == 3 and shadow["candidate"] == "ranker-shadow-5"
        assert client.portal.call(reloader.check) == "swapped"  # type: ignore[union-attr]
        model = client.get("/v1/model").json()
        assert model["ranker"]["version"] == "ranker-shadow-5" and model["reload"]["shadow"] is None
