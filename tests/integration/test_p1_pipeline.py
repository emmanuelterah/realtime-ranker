"""End-to-end P1: generate -> ingest -> snapshot -> contracts -> evaluate.

The exit criterion for P1 is *reproducible baseline metrics*, so that is what
this asserts: two independent ingestions give the same snapshot hash, and two
evaluations of it give the same report.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from p1_helpers import snapshot_from_events
from ranker.data.synthetic import generate
from ranker.ingestion.contracts import check
from ranker.training.config import EvalConfig
from ranker.training.evaluate import main, reproducible_part, run

pytestmark = pytest.mark.slow


@pytest.fixture(scope="module")
def events() -> list[dict]:
    """A synthetic event stream large enough for every split to be populated."""
    return list(generate(users=120, items=80, days=14, events_per_user=10, seed=3))


def test_snapshot_hash_is_reproducible(tmp_path: Path, events: list[dict]) -> None:
    """Two independent ingestions of the same events give the same snapshot."""
    a = snapshot_from_events(tmp_path, events, "a")
    b = snapshot_from_events(tmp_path, events, "b")
    assert a.name == b.name


def test_contracts_hold_on_synthetic(tmp_path: Path, events: list[dict]) -> None:
    """Every blocking contract passes on clean synthetic data."""
    results = check(snapshot_from_events(tmp_path, events))
    assert all(r.passed for r in results if r.blocking), results


def test_baselines_are_reproducible_and_sane(tmp_path: Path, events: list[dict]) -> None:
    """Two evaluations agree exactly, and popularity clearly beats random."""
    snap = snapshot_from_events(tmp_path, events)
    cfg = EvalConfig()
    first, second = run(snap, cfg), run(snap, cfg)
    assert reproducible_part(first) == reproducible_part(second)

    test = first["results"]["test"]["segments"]["all"]
    assert test["requests"] > 50
    models = test["models"]
    # Popularity on Zipf data must beat random by a wide margin; if not, the
    # harness is broken, not the model.
    assert models["global_popularity"]["ndcg@10"] > 5 * models["random"]["ndcg@10"]
    assert models["context_popularity"]["recall@10"] > models["random"]["recall@10"]
    assert set(first["results"]["test"]["segments"]) == {"all", "warm", "cold_user"}


def test_cli_writes_report(tmp_path: Path, events: list[dict]) -> None:
    """The CLI writes both JSON and markdown reports for the latest snapshot."""
    snap = snapshot_from_events(tmp_path, events)
    root = snap.parent.parent
    out = tmp_path / "reports" / "baseline"
    main(["--root", str(root), "--out", str(out), "--catalog", str(tmp_path / "none.json")])
    report = json.loads(out.with_suffix(".json").read_text())
    assert report["snapshot"]["id"] == snap.name
    assert out.with_suffix(".md").read_text().startswith("# P1 baseline report")
