"""Tests for the ranker artifact: calibration, round trip and refusal on mismatch."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest

from ranker.ranking.features import RequestFeatures
from ranker.ranking.model import Calibrator, RankerArtifactError, load, resolve

REQUEST = RequestFeatures(
    "u_000001", "home_feed", "en-US", "ios", datetime(2026, 6, 1, tzinfo=UTC), ()
)
CANDIDATES = [(f"i{n}", 1.0 - n / 10, n) for n in range(1, 8)]


def _copy(ranker_dir: Path, tmp_path: Path) -> Path:
    """A writable copy of the artifact's version directory."""
    target = tmp_path / "copy"
    shutil.copytree(resolve(ranker_dir), target)
    return target


def test_calibrator_is_monotone_and_clipped() -> None:
    """Interpolation keeps order and stays in [0, 1]; empty knots fall back to a sigmoid."""
    cal = Calibrator(np.array([-1.0, 0.0, 1.0]), np.array([0.0, 0.2, 0.9]))
    out = cal(np.array([-5.0, -0.5, 0.5, 5.0]))
    assert list(out) == sorted(out)
    assert out[0] == 0.0 and out[-1] == 0.9
    sigmoid = Calibrator(np.empty(0), np.empty(0))(np.array([0.0]))
    assert sigmoid[0] == pytest.approx(0.5)


def test_round_trip_gives_identical_scores(ranker_dir: Path) -> None:
    """A loaded artifact scores exactly as the saved one does."""
    first = load(resolve(ranker_dir), "two_tower-test")
    second = load(resolve(ranker_dir))
    np.testing.assert_array_equal(
        first.raw_scores(REQUEST, CANDIDATES), second.raw_scores(REQUEST, CANDIDATES)
    )
    probs = first.score(REQUEST, CANDIDATES)
    assert ((probs >= 0) & (probs <= 1)).all()
    assert first.raw_scores(REQUEST, []).size == 0


def test_ranker_prefers_top_retrieval_ranks(ranker_dir: Path) -> None:
    """The fixture model learned its signal: rank 1 outscores rank 7."""
    raw = load(resolve(ranker_dir)).raw_scores(REQUEST, CANDIDATES)
    assert raw[0] > raw[-1]


def test_tampered_file_is_refused(ranker_dir: Path, tmp_path: Path) -> None:
    """A changed byte in any file fails the checksum."""
    copy = _copy(ranker_dir, tmp_path)
    model = copy / "model.txt"
    model.write_text(model.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(RankerArtifactError, match="checksum"):
        load(copy)


def test_other_retrieval_version_is_refused(ranker_dir: Path) -> None:
    """A ranker is never served over candidates from another retrieval model."""
    with pytest.raises(RankerArtifactError, match="retrieval"):
        load(resolve(ranker_dir), "two_tower-other")


def test_feature_list_mismatch_is_refused(ranker_dir: Path, tmp_path: Path) -> None:
    """An artifact trained on a different feature list is refused."""
    copy = _copy(ranker_dir, tmp_path)
    manifest = json.loads((copy / "manifest.json").read_text(encoding="utf-8"))
    manifest["features"] = manifest["features"][::-1]
    (copy / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(RankerArtifactError, match="features"):
        load(copy)


def test_missing_pointer_is_refused(tmp_path: Path) -> None:
    """No LATEST means no ranker."""
    with pytest.raises(RankerArtifactError):
        resolve(tmp_path)


def test_drift_reference_round_trips(ranker_dir: Path) -> None:
    """The saved drift reference loads with the same bins for every feature."""
    loaded = load(resolve(ranker_dir))
    assert loaded.drift is not None
    assert len(loaded.drift.features) == len(loaded.manifest["features"])
    assert loaded.drift.rows > 0


def test_artifact_without_a_drift_reference_still_loads(ranker_dir: Path, tmp_path: Path) -> None:
    """An artifact saved before drift references loads with ``drift`` set to ``None``."""
    copy = _copy(ranker_dir, tmp_path)
    (copy / "drift.json").unlink()
    manifest = json.loads((copy / "manifest.json").read_text(encoding="utf-8"))
    del manifest["files"]["drift.json"]
    (copy / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    assert load(copy).drift is None
