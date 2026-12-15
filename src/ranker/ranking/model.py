"""Ranker artifact: a LightGBM LambdaMART model, its calibration and its feature state.

    <root>/<version>/{manifest.json, model.txt, calibration.npz, state.npz, vocab.json,
                      drift.json}
    <root>/LATEST

Every file's SHA-256 is in the manifest; a mismatch, or a candidate source or
retrieval version other than the one the ranker was trained on, refuses the load.
A manifest without ``candidate_source`` predates ALS candidates and means two-tower;
an artifact without ``drift.json`` has no drift reference.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import lightgbm as lgb
import numpy as np

from ranker.common.artifacts import LATEST, MANIFEST, latest, publish
from ranker.common.hashing import sha256_file
from ranker.ranking.drift import DriftReference
from ranker.ranking.features import (
    FEATURE_NAMES,
    HALF_LIVES_DAYS,
    Codes,
    FeatureState,
    FeatureView,
    RequestFeatures,
    feature_matrix,
)


class RankerArtifactError(RuntimeError):
    """The ranker artifact is missing, incomplete, fails its checksums or does not match."""


@dataclass(frozen=True)
class Calibrator:
    """Monotone piecewise-linear map from raw ranker score to probability of a positive."""

    x: np.ndarray
    y: np.ndarray

    def __call__(self, scores: np.ndarray) -> np.ndarray:
        """Calibrated probabilities, clipped to [0, 1]."""
        if self.x.size == 0:
            return np.clip(1.0 / (1.0 + np.exp(-scores)), 0.0, 1.0)
        return np.clip(np.interp(scores, self.x, self.y), 0.0, 1.0)


@dataclass
class RankerArtifact:
    """Everything needed to score candidates at serving time."""

    version: str
    booster: lgb.Booster
    calibrator: Calibrator
    state: FeatureState
    codes: Codes
    categories: dict[str, str]
    manifest: dict[str, Any]
    drift: DriftReference | None = None

    def features(
        self,
        request: RequestFeatures,
        candidates: Sequence[tuple[str, float, int]],
        view: FeatureView | None = None,
    ) -> np.ndarray:
        """Feature rows, one per candidate; aggregates from ``view`` or the artifact's state."""
        return feature_matrix(view or self.state, self.codes, self.categories, request, candidates)

    def predict(self, x: np.ndarray) -> np.ndarray:
        """Uncalibrated LambdaMART scores for feature rows ``x``."""
        if x.size == 0:
            return np.empty(0)
        return np.asarray(self.booster.predict(x, num_threads=1), dtype=np.float64)

    def raw_scores(
        self,
        request: RequestFeatures,
        candidates: Sequence[tuple[str, float, int]],
        view: FeatureView | None = None,
    ) -> np.ndarray:
        """Uncalibrated LambdaMART scores, one per candidate; features from ``view`` or the
        artifact's own state."""
        if not candidates:
            return np.empty(0)
        return self.predict(self.features(request, candidates, view))

    def score(
        self, request: RequestFeatures, candidates: Sequence[tuple[str, float, int]]
    ) -> np.ndarray:
        """Calibrated probability of a positive outcome, one per candidate."""
        return self.calibrator(self.raw_scores(request, candidates))

    def save(self, root: Path) -> Path:
        """Write to ``root/<version>``, fill in checksums, and point ``LATEST`` at it."""
        directory = root / self.version
        tmp = root / f".{self.version}.tmp"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        self.booster.save_model(str(tmp / "model.txt"))
        np.savez(tmp / "calibration.npz", x=self.calibrator.x, y=self.calibrator.y)
        s = self.state
        items = sorted(s.item_index, key=s.item_index.__getitem__)
        np.savez(
            tmp / "state.npz",
            as_of=np.array([s.as_of]),
            items=np.asarray(items, dtype=np.str_),
            pos=np.stack([s.pos[hl] for hl in HALF_LIVES_DAYS]),
            views_7d=s.views_7d,
            carts_30d=s.carts_30d,
            views_30d=s.views_30d,
            impressions_7d=s.impressions_7d,
            first_seen=s.first_seen,
        )
        if self.drift is not None:
            (tmp / "drift.json").write_text(
                json.dumps(self.drift.to_json(), sort_keys=True), encoding="utf-8"
            )
        users = sorted(s.user_total)
        (tmp / "vocab.json").write_text(
            json.dumps(
                {
                    "codes": self.codes.values,
                    "categories": self.categories,
                    "surface_pos_7d": s.surface_pos_7d,
                    "locale_pos_7d": s.locale_pos_7d,
                    "users": users,
                    "user_total": [s.user_total[u] for u in users],
                    "user_last": [s.user_last[u] for u in users],
                },
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        self.manifest = publish(
            tmp, root, self.version, {**self.manifest, "features": list(FEATURE_NAMES)}
        )
        return directory


def resolve(root: Path) -> Path:
    """The artifact directory named by ``root/LATEST``."""
    directory = latest(root)
    if directory is None:
        raise RankerArtifactError(f"no {LATEST} under {root}")
    return directory


def candidate_source(manifest: dict[str, Any]) -> str:
    """The candidate source a ranker manifest was trained on."""
    return str(manifest.get("candidate_source", "two_tower"))


def load(
    directory: Path,
    retrieval_version: str | None = None,
    source: str | None = None,
) -> RankerArtifact:
    """Load and verify; refuse if checksums fail or the candidate source or retrieval
    version does not match."""
    manifest_path = directory / MANIFEST
    if not manifest_path.exists():
        raise RankerArtifactError(f"{manifest_path} not found")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for name, expected in manifest.get("files", {}).items():
        path = directory / name
        if not path.exists() or sha256_file(path) != expected:
            raise RankerArtifactError(f"{path} is missing or fails its checksum")
    if manifest.get("features") != list(FEATURE_NAMES):
        raise RankerArtifactError("artifact features differ from this code's feature list")
    if source is not None and candidate_source(manifest) != source:
        raise RankerArtifactError(
            f"ranker was trained on {candidate_source(manifest)} candidates, serving has {source}"
        )
    if retrieval_version is not None and manifest.get("retrieval_version") != retrieval_version:
        raise RankerArtifactError(
            f"ranker was trained on retrieval {manifest.get('retrieval_version')}, "
            f"serving has {retrieval_version}"
        )

    vocab = json.loads((directory / "vocab.json").read_text(encoding="utf-8"))
    with np.load(directory / "state.npz") as z:
        arrays = {name: np.asarray(z[name]) for name in z.files}
    items = [str(i) for i in arrays["items"].tolist()]
    state = FeatureState(
        as_of=float(arrays["as_of"][0]),
        item_index={item: n for n, item in enumerate(items)},
        pos={hl: arrays["pos"][n] for n, hl in enumerate(HALF_LIVES_DAYS)},
        views_7d=arrays["views_7d"],
        carts_30d=arrays["carts_30d"],
        views_30d=arrays["views_30d"],
        impressions_7d=arrays["impressions_7d"],
        first_seen=arrays["first_seen"],
        surface_pos_7d=vocab["surface_pos_7d"],
        locale_pos_7d=vocab["locale_pos_7d"],
        user_total=dict(zip(vocab["users"], vocab["user_total"], strict=True)),
        user_last=dict(zip(vocab["users"], vocab["user_last"], strict=True)),
    )
    with np.load(directory / "calibration.npz") as z:
        calibrator = Calibrator(z["x"], z["y"])
    drift = None
    if "drift.json" in manifest.get("files", {}):
        raw = json.loads((directory / "drift.json").read_text(encoding="utf-8"))
        drift = DriftReference.from_json(raw)
    return RankerArtifact(
        version=manifest["version"],
        booster=lgb.Booster(model_file=str(directory / "model.txt")),
        calibrator=calibrator,
        state=state,
        codes=Codes(vocab["codes"]),
        categories=vocab["categories"],
        manifest=manifest,
        drift=drift,
    )
