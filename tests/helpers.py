"""Test helpers: build a snapshot from event dicts; publish ranker versions and hold the
serving pipeline for hot reload."""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np
from prometheus_client import Counter, Gauge, Histogram

from ranker.common import metrics
from ranker.ingestion.dead_letter import FileDeadLetter
from ranker.ingestion.runner import IngestionRunner
from ranker.ingestion.sources import FileSource
from ranker.ingestion.validate import Validator
from ranker.offline.snapshot import create_snapshot
from ranker.offline.store import OfflineStore
from ranker.ranking.features import Codes, RequestFeatures, feature_matrix
from ranker.serving.pipeline import RankingPipeline


def snapshot_from_events(tmp_path: Path, events: list[dict[str, Any]], name: str = "s") -> Path:
    """Write ``events`` to JSONL, ingest them, snapshot, and return the snapshot directory."""
    base = tmp_path / name
    base.mkdir(parents=True, exist_ok=True)
    src = base / "events.jsonl"
    src.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
    root = base / "offline"
    IngestionRunner(
        FileSource(src), OfflineStore(root), Validator(), FileDeadLetter(root / "dlq.jsonl")
    ).run()
    return create_snapshot(root)[0]


def impression(eid: str, user: str, item: str, ts: str, request: str, pos: int = 1) -> dict:
    """A canonical impression event dict."""
    return {
        "schema_version": 2,
        "event_id": eid,
        "event_type": "impression",
        "request_id": request,
        "position": pos,
        "user_id": user,
        "item_id": item,
        "surface": "home_feed",
        "context": {"locale": "en-US"},
        "ts": ts,
    }


def outcome(eid: str, kind: str, user: str, item: str, ts: str) -> dict:
    """A canonical view, add-to-cart or transaction event dict."""
    return {
        "schema_version": 2,
        "event_id": eid,
        "event_type": kind,
        "user_id": user,
        "item_id": item,
        "surface": "home_feed",
        "context": {"locale": "en-US"},
        "ts": ts,
    }


def publish_ranker(root: Path, version: str) -> None:
    """Copy the fixture's ``ranker-test`` to ``version`` and point ``LATEST`` at it."""
    shutil.copytree(root / "ranker-test", root / version)
    manifest = json.loads((root / version / "manifest.json").read_text(encoding="utf-8"))
    (root / version / "manifest.json").write_text(json.dumps({**manifest, "version": version}))
    (root / "LATEST").write_text(version + "\n", encoding="utf-8")


class PipelineHolder:
    """The serving pipeline, as the app state holds it."""

    def __init__(self, pipeline: RankingPipeline) -> None:
        """Serve ``pipeline``."""
        self.pipeline = pipeline

    def swap(self, pipeline: RankingPipeline) -> None:
        """Serve ``pipeline`` from now on."""
        self.pipeline = pipeline


SERIES_SUFFIXES = {
    "counter": ("_total",),
    "histogram": ("_bucket", "_sum", "_count"),
    "gauge": ("",),
}


def exported_series() -> set[str]:
    """Every series name the service's Prometheus metrics export."""
    names: set[str] = set()
    for value in vars(metrics).values():
        if isinstance(value, Counter | Gauge | Histogram):
            for family in value.describe():
                names.update(family.name + s for s in SERIES_SUFFIXES[family.type])
    return names


def load_script(name: str) -> ModuleType:
    """The script ``scripts/<name>.py``, loaded as a module."""
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).parents[1] / "scripts" / f"{name}.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


async def assert_store_matches(
    store: Any, memory: Any, users: list[str], items: list[str], as_of: Any
) -> None:
    """``store`` holds the same users as ``memory``, and u1's feature rows for ``items`` at
    ``as_of`` match to 1e-9."""
    for user in users:
        assert await store.user(user) == memory.user(user)
    history = memory.user("u1").history
    state, view = await store.state(as_of), memory.state(as_of)
    state.user_total, state.user_last = view.user_total, view.user_last
    request = RequestFeatures("u1", "home_feed", "en-US", "ios", as_of, history)
    candidates = [(item, 0.5, n + 1) for n, item in enumerate(items)]
    rows = [feature_matrix(v, Codes(), {}, request, candidates) for v in (state, view)]
    np.testing.assert_allclose(rows[0], rows[1], rtol=1e-9)
