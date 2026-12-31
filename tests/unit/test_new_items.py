"""Tests for local bootstrap helpers and the new-items validation script."""

from __future__ import annotations

import importlib.util
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from ranker.data.bootstrap import bootstrap_local
from ranker.training.config import EvalConfig, TwoTowerConfig
from ranker.training.dataset import EvalRequest


def test_bootstrap_local_creates_missing_files_and_is_idempotent(tmp_path: Path) -> None:
    """A clean directory gets events, catalog, popularity and a snapshot once."""
    data, artifacts = tmp_path / "data", tmp_path / "artifacts"
    first = bootstrap_local(
        data, artifacts, users=8, items=20, days=2, events_per_user=2, seed=1
    )
    assert len(first) == 4
    assert (data / "events.jsonl").is_file()
    assert json.loads((data / "catalog.json").read_text(encoding="utf-8"))
    assert (artifacts / "popularity.json").is_file()
    assert (data / "offline" / "snapshots" / "LATEST").exists()
    events = (data / "events.jsonl").read_bytes()
    popularity = (artifacts / "popularity.json").read_bytes()
    assert bootstrap_local(data, artifacts) == []
    assert (data / "events.jsonl").read_bytes() == events
    assert (artifacts / "popularity.json").read_bytes() == popularity


def _script() -> Any:
    """Load ``scripts/new_items.py`` as a module."""
    path = Path(__file__).resolve().parents[2] / "scripts" / "new_items.py"
    spec = importlib.util.spec_from_file_location("new_items_script", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_new_items_builds_validation_requests_per_variant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A variant's ``history_len`` override also sets the request histories it ranks."""
    module = _script()
    base = EvalConfig(two_tower=TwoTowerConfig(history_len=4))
    observed: list[tuple[int, int]] = []
    requested: list[int] = []

    class Dataset:
        """A minimal dataset that exposes the requested history length."""

        boundaries = SimpleNamespace(val_start=datetime(2026, 5, 1, tzinfo=UTC))

        def fit_events(self, cutoff: datetime) -> list[dict[str, Any]]:
            """No events before the cutoff, so every positive is new."""
            del cutoff
            return []

        def requests(self, split: str, history_len: int = 20) -> list[EvalRequest]:
            """One request whose history has the asked-for length."""
            del split
            requested.append(history_len)
            return [
                EvalRequest(
                    "r1",
                    "u1",
                    "home_feed",
                    "en-US",
                    "mobile",
                    self.boundaries.val_start,
                    ["old", "new"],
                    [1, 1],
                    False,
                    [f"h{n}" for n in range(history_len)],
                )
            ]

        def catalog(self) -> list[str]:
            """No catalog metadata."""
            return []

    class Model:
        """A model that records the request histories it received."""

        def __init__(self, history_len: int) -> None:
            """Remember the configured history length."""
            self.history_len = history_len

        def fit(self, events: list[dict[str, Any]], cutoff: datetime) -> None:
            """No-op."""

        def rank(self, request: EvalRequest, k: int) -> list[str]:
            """Record the request history length and return the slate."""
            del k
            observed.append((self.history_len, len(request.history)))
            return list(request.slate)

    def build_models(cfg: EvalConfig, *args: Any) -> tuple[Model]:
        """A single model remembering the config's history length."""
        return (Model(cfg.two_tower.history_len),)

    monkeypatch.setattr(module.EvalConfig, "load", classmethod(lambda cls, path: base))
    monkeypatch.setattr(module, "resolve_snapshot", lambda root, snapshot: tmp_path)
    monkeypatch.setattr(module, "verify_snapshot", lambda directory: None)
    monkeypatch.setattr(module, "build_dataset", lambda directory, cfg: Dataset())
    monkeypatch.setattr(module, "load_categories", lambda path: None)
    monkeypatch.setattr(module, "build_models", build_models)
    out = tmp_path / "new_items.md"
    module.main(
        [
            "--variants",
            "short=two_tower:history_len=2",
            "long=two_tower:history_len=9",
            "--out",
            str(out),
        ]
    )
    assert observed == [(2, 2), (9, 9)]
    assert requested == [4, 2, 9]
    assert "| short |" in out.read_text(encoding="utf-8")
