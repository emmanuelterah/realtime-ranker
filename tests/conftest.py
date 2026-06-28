"""Shared fixtures: synthetic events, popularity and retrieval artifacts, settings."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from ranker.common.config import Settings
from ranker.data.build_popularity import build, iter_events
from ranker.data.synthetic import generate, write_jsonl
from ranker.training.config import TwoTowerConfig
from ranker.training.two_tower import to_artifact, train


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
    """Service settings pointing at the test artifact, with Redis and retrieval disabled."""
    return Settings(
        _env_file=None,
        popularity_path=artifact_path,
        redis_url="",
        model_version="test-model",
        allow_missing_artifact=False,
        retrieval_dir=tmp_path / "no-retrieval",
    )


@pytest.fixture(name="retrieval_dir", scope="session")
def fixture_retrieval_dir(events_path: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A small two-tower artifact trained on ``events_path``."""
    events = [e for e in iter_events(events_path) if e["event_type"] != "impression"]
    for e in events:
        e["ts"] = datetime.fromisoformat(e["ts"])
    events.sort(key=lambda e: (e["ts"], e["event_id"]))
    catalog = sorted({e["item_id"] for e in iter_events(events_path)})
    cfg = TwoTowerConfig(epochs=2, hard_negative_start_epoch=1, dim=16, id_dim=8, hidden=32)
    result = train(events, catalog, {}, cfg)
    root = tmp_path_factory.mktemp("retrieval")
    to_artifact(result, cfg, "two_tower-test", {"snapshot_id": "test"}).save(root)
    return root
