"""Tests for hot reload: change detection, checks, swaps and refusals."""

from __future__ import annotations

import asyncio
import gc
import json
import os
import shutil
import weakref
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from ranker.common.config import Settings
from ranker.online.redis_store import RedisFeatureStore
from ranker.serving.app import build_pipeline, create_app
from ranker.serving.online import OnlineFeatures
from ranker.serving.pipeline import RankingPipeline
from ranker.serving.reload import ModelReloader, artifact_signature, smoke_test, versions


class _BrokenBooster:
    """A booster whose every prediction raises."""

    def predict(self, x: np.ndarray, **kwargs: object) -> np.ndarray:
        """Raise."""
        del x, kwargs
        raise RuntimeError("booster broke")


class _FakeClient:
    """A Redis client stand-in that only registers scripts."""

    def register_script(self, script: str) -> object:
        """Accept the script."""
        del script
        return object()


class _Holder:
    """The serving pipeline, as the app state holds it."""

    def __init__(self, pipeline: RankingPipeline) -> None:
        """Serve ``pipeline``."""
        self.pipeline = pipeline

    def swap(self, pipeline: RankingPipeline) -> None:
        """Serve ``pipeline`` from now on."""
        self.pipeline = pipeline


def _publish(root: Path, version: str, *, corrupt: bool = False) -> None:
    """Copy the fixture's ``ranker-test`` version to ``version`` (corrupting its model if
    asked) and point ``LATEST`` at it."""
    source = root / "ranker-test"
    target = root / version
    shutil.copytree(source, target)
    manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
    (target / "manifest.json").write_text(json.dumps({**manifest, "version": version}), "utf-8")
    if corrupt:
        (target / "model.txt").write_text("broken", encoding="utf-8")
    (root / "LATEST").write_text(version + "\n", encoding="utf-8")


@pytest.fixture(name="cfg")
def fixture_cfg(
    settings: Settings, retrieval_dir: Path, ranker_dir: Path, tmp_path: Path
) -> Settings:
    """Settings over writable copies of the popularity, retrieval and ranker artifacts."""
    popularity = tmp_path / "popularity.json"
    shutil.copy(settings.popularity_path, popularity)
    ranker = tmp_path / "ranker"
    shutil.copytree(ranker_dir, ranker)
    return settings.model_copy(
        update={
            "popularity_path": popularity,
            "retrieval_dir": retrieval_dir,
            "ranker_dir": ranker,
            "request_timeout_ms": 60_000,
        }
    )


def _reloader(cfg: Settings) -> tuple[ModelReloader, _Holder]:
    """A reloader over ``cfg`` and the holder it swaps into."""
    holder = _Holder(build_pipeline(cfg))
    reloader = ModelReloader(cfg, lambda: build_pipeline(cfg), lambda: holder.pipeline, holder.swap)
    return reloader, holder


def _count(result: str) -> float:
    """Reload attempts with ``result`` so far."""
    return REGISTRY.get_sample_value("ranker_model_reloads_total", {"result": result}) or 0.0


def test_signature_follows_pointers_and_the_popularity_file(cfg: Settings) -> None:
    """A new ``LATEST`` or a rewritten popularity file changes the signature."""
    first = artifact_signature(cfg)
    assert artifact_signature(cfg) == first
    _publish(cfg.ranker_dir, "ranker-test-2")
    second = artifact_signature(cfg)
    assert second != first
    stat = cfg.popularity_path.stat()
    os.utime(cfg.popularity_path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    assert artifact_signature(cfg) != second


@pytest.mark.asyncio
async def test_a_new_ranker_version_is_swapped_in(cfg: Settings) -> None:
    """With nothing new the check is idle; a published version is loaded on the next check
    that still sees it, then checked and served."""
    reloader, holder = _reloader(cfg)
    before = _count("swapped")
    assert await reloader.check() == "idle"
    old = holder.pipeline
    _publish(cfg.ranker_dir, "ranker-test-2")
    assert await reloader.check() == "pending"
    assert holder.pipeline is old
    assert await reloader.check() == "swapped"
    assert holder.pipeline is not old
    assert versions(holder.pipeline)["ranker"] == "ranker-test-2"
    assert holder.pipeline.model_version == "ranker-test-2"
    assert _count("swapped") == before + 1
    assert reloader.info()["last_result"] == "swapped"


@pytest.mark.asyncio
async def test_a_broken_candidate_is_rejected_once_and_a_fixed_one_swapped(cfg: Settings) -> None:
    """A ranker failing its checksum leaves the current pipeline serving and is not
    retried; publishing a good version afterwards swaps."""
    reloader, holder = _reloader(cfg)
    old = holder.pipeline
    _publish(cfg.ranker_dir, "ranker-broken", corrupt=True)
    assert await reloader.check() == "pending"
    assert await reloader.check() == "rejected"
    assert holder.pipeline is old
    assert reloader.info()["last_error"] == "candidate lacks ranker"
    assert await reloader.check() == "idle"
    _publish(cfg.ranker_dir, "ranker-test-3")
    assert await reloader.check() == "pending"
    assert await reloader.check() == "swapped"
    assert versions(holder.pipeline)["ranker"] == "ranker-test-3"


@pytest.mark.asyncio
async def test_an_unreadable_popularity_file_fails_and_keeps_serving(cfg: Settings) -> None:
    """A popularity file that is not JSON fails the reload; the current pipeline stays."""
    reloader, holder = _reloader(cfg)
    old = holder.pipeline
    cfg.popularity_path.write_text("{half written", encoding="utf-8")
    assert await reloader.check() == "pending"
    assert await reloader.check() == "failed"
    assert holder.pipeline is old and "JSONDecodeError" in str(reloader.info()["last_error"])


@pytest.mark.asyncio
async def test_a_transient_reload_failure_is_retried(cfg: Settings) -> None:
    """A failed build is not cached as rejected; the next check tries the same publish."""
    holder = _Holder(build_pipeline(cfg))
    attempts = 0

    def build() -> RankingPipeline:
        """Fail once, then build the published pipeline."""
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("transient")
        return build_pipeline(cfg)

    reloader = ModelReloader(cfg, build, lambda: holder.pipeline, holder.swap)
    _publish(cfg.ranker_dir, "ranker-test-8")
    assert await reloader.check() == "pending"
    assert await reloader.check() == "failed"
    assert await reloader.check() == "swapped"
    assert versions(holder.pipeline)["ranker"] == "ranker-test-8"


@pytest.mark.asyncio
async def test_the_reload_loop_survives_a_check_exception(
    cfg: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unexpected exception in one check is recorded and the loop keeps polling."""
    reloader, _ = _reloader(cfg)
    reloader._cfg = cfg.model_copy(update={"reload_interval_s": 0.01})
    calls = 0
    original = reloader.check

    async def flaky() -> str:
        """Raise on the first check, then check normally."""
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("boom")
        return await original()

    monkeypatch.setattr(reloader, "check", flaky)
    reloader.start()
    try:
        for _ in range(100):
            if calls >= 2:
                break
            await asyncio.sleep(0.01)
    finally:
        await reloader.close()
    assert calls >= 2


@pytest.mark.asyncio
async def test_republishing_the_same_versions_swaps_nothing(cfg: Settings) -> None:
    """A rewritten but identical popularity file is loaded, found unchanged, and not swapped."""
    reloader, holder = _reloader(cfg)
    old = holder.pipeline
    cfg.popularity_path.write_bytes(cfg.popularity_path.read_bytes() + b"\n")
    assert await reloader.check() == "pending"
    assert await reloader.check() == "unchanged"
    assert holder.pipeline is old
    assert await reloader.check() == "idle"


def test_smoke_test_catches_a_ranker_that_raises(cfg: Settings) -> None:
    """A ranker that raises on every request fails the smoke test; a working one passes."""
    pipeline = build_pipeline(cfg)
    assert pipeline.ranker is not None
    assert smoke_test(pipeline) is None
    broken = replace(pipeline.ranker, booster=_BrokenBooster())
    failing = RankingPipeline(pipeline.store, "m", pipeline.retriever, 20, broken)
    assert "ranker_error" in str(smoke_test(failing))


def test_online_features_follow_the_swapped_pipeline(cfg: Settings) -> None:
    """Attaching a new pipeline hands it the current item aggregates."""
    old, new = build_pipeline(cfg), build_pipeline(cfg)
    assert old.ranker is not None
    old.set_item_state(old.ranker.state)
    store = RedisFeatureStore(_FakeClient())
    online = OnlineFeatures(store, old, refresh_s=60)
    online.attach(new)
    assert new.item_state is old.ranker.state


def test_the_api_serves_the_swapped_models(cfg: Settings) -> None:
    """After a reload the API ranks with the new version and reports the attempt."""
    with TestClient(create_app(cfg.model_copy(update={"reload_interval_s": 3600}))) as client:
        assert client.get("/v1/model").json()["reload"]["last_result"] is None
        _publish(cfg.ranker_dir, "ranker-test-4")
        reloader = client.app.state.reloader  # type: ignore[attr-defined]
        assert client.portal.call(reloader.check) == "pending"  # type: ignore[union-attr]
        assert client.portal.call(reloader.check) == "swapped"  # type: ignore[union-attr]
        model = client.get("/v1/model").json()
        assert model["ranker"]["version"] == "ranker-test-4"
        assert model["reload"]["last_result"] == "swapped"
        info = REGISTRY.get_sample_value(
            "ranker_model_info", {"component": "ranker", "version": "ranker-test-4"}
        )
        assert info == 1.0
        old = {"component": "ranker", "version": "ranker-test"}
        assert REGISTRY.get_sample_value("ranker_model_info", old) is None
        body = client.post("/v1/recommend", json={"user_id": "u_000001", "k": 5}).json()
        assert body["model_version"] == "ranker-test-4"
    with TestClient(create_app(cfg.model_copy(update={"reload_interval_s": 0}))) as client:
        assert client.get("/v1/model").json()["reload"] is None


@pytest.mark.asyncio
async def test_a_change_still_in_progress_waits_for_it_to_settle(cfg: Settings) -> None:
    """A signature that changes again between checks is not loaded until it holds."""
    reloader, holder = _reloader(cfg)
    old = holder.pipeline
    _publish(cfg.ranker_dir, "ranker-test-5")
    assert await reloader.check() == "pending"
    _publish(cfg.ranker_dir, "ranker-test-6")
    assert await reloader.check() == "pending"
    assert holder.pipeline is old
    assert await reloader.check() == "swapped"
    assert versions(holder.pipeline)["ranker"] == "ranker-test-6"


@pytest.mark.asyncio
async def test_the_replaced_pipeline_is_released(cfg: Settings) -> None:
    """Nothing keeps a swapped-out pipeline alive, so repeated reloads do not grow memory."""
    reloader, holder = _reloader(cfg)
    old = weakref.ref(holder.pipeline)
    _publish(cfg.ranker_dir, "ranker-test-7")
    assert await reloader.check() == "pending"
    assert await reloader.check() == "swapped"
    gc.collect()
    assert old() is None
