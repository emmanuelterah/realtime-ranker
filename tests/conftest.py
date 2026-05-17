from __future__ import annotations

import json
from pathlib import Path

import pytest

from ranker.common.config import Settings
from ranker.data.build_popularity import build
from ranker.data.synthetic import generate, write_jsonl


@pytest.fixture(scope="session")
def events_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("data") / "events.jsonl"
    write_jsonl(
        generate(users=25, items=40, days=6, events_per_user=6, seed=11),
        path,
    )
    return path


@pytest.fixture(scope="session")
def artifact_path(events_path: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    artifact = build(events_path, half_life_days=7.0)
    path = tmp_path_factory.mktemp("artifacts") / "popularity.json"
    path.write_text(json.dumps(artifact), encoding="utf-8")
    return path


@pytest.fixture
def settings(artifact_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        popularity_path=artifact_path,
        redis_url="",
        model_version="test-model",
        allow_missing_artifact=False,
    )
