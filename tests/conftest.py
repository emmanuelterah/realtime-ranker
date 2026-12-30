"""Shared fixtures: synthetic events, popularity and retrieval artifacts, settings."""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from ranker.common.config import Settings
from ranker.common.logging import reset_logging
from ranker.data.build_popularity import build, iter_events
from ranker.data.synthetic import generate, write_jsonl
from ranker.ranking.features import FEATURE_NAMES, FeatureState
from ranker.ranking.model import RankerArtifact
from ranker.training.als import AlsModel
from ranker.training.baselines import PopularityModel
from ranker.training.config import AlsConfig, EvalConfig, RankerConfig, TwoTowerConfig
from ranker.training.ranker import GroupedRows, build_codes, train_ranker
from ranker.training.two_tower import to_artifact, train


@pytest.fixture(autouse=True)
def _clean_logging() -> Iterator[None]:
    """Stop any queued log writer a test started before its captured stdout goes away."""
    yield
    reset_logging()


@pytest.fixture(name="events_path", scope="session")
def fixture_events_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A small deterministic synthetic event file, shared by the session."""
    path = tmp_path_factory.mktemp("data") / "events.jsonl"
    write_jsonl(
        generate(users=25, items=40, days=6, events_per_user=6, seed=11),
        path,
    )
    return path


@pytest.fixture(name="artifact_path", scope="session")
def fixture_artifact_path(events_path: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A popularity artifact built from ``events_path``."""
    artifact = build(events_path, half_life_days=7.0)
    path = tmp_path_factory.mktemp("artifacts") / "popularity.json"
    path.write_text(json.dumps(artifact), encoding="utf-8")
    return path


@pytest.fixture(name="settings")
def fixture_settings(artifact_path: Path, tmp_path: Path) -> Settings:
    """Service settings pointing at the test artifact; Redis, candidates and ranker off."""
    return Settings(
        _env_file=None,
        popularity_path=artifact_path,
        redis_url="",
        model_version="test-model",
        allow_missing_artifact=False,
        retrieval_dir=tmp_path / "no-retrieval",
        als_dir=tmp_path / "no-als",
        ranker_dir=tmp_path / "no-ranker",
        als_ranker_dir=tmp_path / "no-ranker-als",
    )


def _positive_events(events_path: Path) -> list[dict]:
    """Non-impression events from ``events_path`` with parsed timestamps, oldest first."""
    events = [e for e in iter_events(events_path) if e["event_type"] != "impression"]
    for e in events:
        e["ts"] = datetime.fromisoformat(e["ts"])
    events.sort(key=lambda e: (e["ts"], e["event_id"]))
    return events


@pytest.fixture(name="retrieval_dir", scope="session")
def fixture_retrieval_dir(events_path: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A small two-tower artifact trained on ``events_path``."""
    events = _positive_events(events_path)
    catalog = sorted({e["item_id"] for e in iter_events(events_path)})
    cfg = TwoTowerConfig(epochs=2, hard_negative_start_epoch=1, dim=16, id_dim=8, hidden=32)
    result = train(events, catalog, {}, cfg)
    root = tmp_path_factory.mktemp("retrieval")
    to_artifact(result, cfg, "two_tower-test", {"snapshot_id": "test"}).save(root)
    return root


def _rows(rng: np.random.Generator, groups: int, size: int) -> GroupedRows:
    """Random feature rows where the label follows ``-retrieval_rank``."""
    x = rng.normal(size=(groups * size, len(FEATURE_NAMES)))
    rank = FEATURE_NAMES.index("retrieval_rank")
    x[:, rank] = np.tile(np.arange(1, size + 1), groups)
    for col in ("item_category", "surface", "locale", "device"):
        x[:, FEATURE_NAMES.index(col)] = rng.integers(0, 3, size=groups * size)
    y = (x[:, rank] <= 2).astype(np.float64) * rng.integers(1, 4, size=groups * size)
    return GroupedRows(x, y, [size] * groups)


def _ranker(events_path: Path, root: Path, version: str, manifest: dict) -> Path:
    """A small ranker artifact under ``root`` that prefers top retrieval ranks."""
    events = _positive_events(events_path)
    as_of = events[-1]["ts"].replace(microsecond=0) + (events[-1]["ts"] - events[0]["ts"]) / 100
    rng = np.random.default_rng(3)
    cfg = RankerConfig(n_estimators=30, min_data_in_leaf=5)
    trained = train_ranker(_rows(rng, 60, 10), _rows(rng, 20, 10), cfg)
    RankerArtifact(
        version=version,
        booster=trained.booster,
        calibrator=trained.calibrator,
        state=FeatureState.build(events, [], as_of),
        codes=build_codes(events, {}),
        categories={},
        manifest={**manifest, "snapshot_id": "test", "trained_through": as_of.isoformat()},
        drift=trained.reference,
    ).save(root)
    return root


@pytest.fixture(name="ranker_dir", scope="session")
def fixture_ranker_dir(events_path: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A ranker artifact over ``retrieval_dir``, from before candidate sources were recorded."""
    root = tmp_path_factory.mktemp("ranker")
    return _ranker(events_path, root, "ranker-test", {"retrieval_version": "two_tower-test"})


@pytest.fixture(name="als_model", scope="session")
def fixture_als_model(events_path: Path) -> AlsModel:
    """A small ALS model fitted on ``events_path``."""
    events = _positive_events(events_path)
    cfg = EvalConfig(als=AlsConfig(factors=8, iterations=4))
    model = AlsModel(cfg.als, PopularityModel(cfg, use_context=True))
    model.fit(events, events[-1]["ts"] + timedelta(microseconds=1))
    return model


@pytest.fixture(name="als_dir", scope="session")
def fixture_als_dir(
    events_path: Path, als_model: AlsModel, tmp_path_factory: pytest.TempPathFactory
) -> Path:
    """The ALS artifact of ``als_model``, with five-item histories."""
    root = tmp_path_factory.mktemp("als")
    events = _positive_events(events_path)
    als_model.to_artifact(events, 5, "als-test", {"snapshot_id": "test"}).save(root)
    return root


@pytest.fixture(name="ranker_als_dir", scope="session")
def fixture_ranker_als_dir(events_path: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A ranker artifact trained on ``als_dir`` candidates."""
    root = tmp_path_factory.mktemp("ranker-als")
    manifest = {"retrieval_version": "als-test", "candidate_source": "als"}
    return _ranker(events_path, root, "ranker-als-test", manifest)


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
