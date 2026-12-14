"""ALS candidates for serving: user fold-in, the item-factor artifact, and its retriever.

    <root>/<version>/{manifest.json, vocab.json, item_factors.npy, gram.npy, histories.npz}
    <root>/LATEST

Every file's SHA-256 is in the manifest; a mismatch refuses the load. Training
folds users in with the same ``fold_in``, so serving scores are bit-identical.
"""

from __future__ import annotations

import json
import shutil
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from ranker.common.artifacts import publish
from ranker.common.schemas import RequestContext
from ranker.retrieval.artifact import ArtifactError, Histories, resolve, verified_manifest

__all__ = ["AlsArtifact", "AlsRetriever", "fold_in", "load", "resolve", "top_k"]


def top_k(scores: np.ndarray, k: int) -> np.ndarray:
    """Indices of the ``k`` highest scores, ties broken by lower index."""
    k = min(k, scores.shape[0])
    if k <= 0:
        return np.empty(0, dtype=np.int64)
    part = np.argpartition(-scores, k - 1)[:k]
    return part[np.lexsort((part, -scores[part]))]


def fold_in(
    item_factors: np.ndarray, gram: np.ndarray, alpha: float, rows: Sequence[int]
) -> np.ndarray:
    """User factors for a history of item ``rows`` (repeats raise confidence), given
    ``gram`` = YᵀY + λI.

    Solves (YᵀY + λI + Yᵀ(C − I)Y) x = YᵀC·1 over the items in ``rows``, with
    confidence c = 1 + alpha · count.
    """
    known = Counter(rows)
    idx = np.array(sorted(known))
    c = 1.0 + alpha * np.array([known[i] for i in idx], dtype=np.float64)
    y = item_factors[idx]
    a = gram + (y.T * (c - 1.0)) @ y
    return np.linalg.solve(a, (y.T * c).sum(axis=1))


@dataclass
class AlsArtifact:
    """Item factors, their Gram matrix and user histories: enough to fold users in."""

    version: str
    item_ids: list[str]
    item_factors: np.ndarray
    gram: np.ndarray
    alpha: float
    histories: Histories
    manifest: dict[str, Any]

    def save(self, root: Path) -> Path:
        """Write to ``root/<version>``, fill in checksums, and point ``LATEST`` at it."""
        directory = root / self.version
        tmp = root / f".{self.version}.tmp"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        (tmp / "vocab.json").write_text(json.dumps({"item_ids": self.item_ids}), encoding="utf-8")
        np.save(tmp / "item_factors.npy", self.item_factors.astype(np.float64))
        np.save(tmp / "gram.npy", self.gram.astype(np.float64))
        self.histories.save(tmp / "histories.npz")
        described = {
            "source": "als",
            "alpha": self.alpha,
            "items": len(self.item_ids),
            "users": len(self.histories.users),
            "factors": int(self.item_factors.shape[1]),
        }
        self.manifest = publish(tmp, root, self.version, {**self.manifest, **described})
        return directory


def load(directory: Path) -> AlsArtifact:
    """Load and verify an ALS artifact directory. Raises ``ArtifactError`` on any mismatch."""
    manifest = verified_manifest(directory)
    if manifest.get("source") != "als":
        raise ArtifactError(f"{directory} is not an ALS artifact")
    vocab = json.loads((directory / "vocab.json").read_text(encoding="utf-8"))
    item_factors = np.load(directory / "item_factors.npy")
    gram = np.load(directory / "gram.npy")
    if item_factors.shape != (len(vocab["item_ids"]), gram.shape[0]):
        raise ArtifactError(f"{directory}: item factors do not match the vocabulary or Gram")
    histories = Histories.load(directory / "histories.npz")
    return AlsArtifact(
        version=manifest["version"],
        item_ids=list(vocab["item_ids"]),
        item_factors=item_factors,
        gram=gram,
        alpha=float(manifest["alpha"]),
        histories=histories,
        manifest=manifest,
    )


class AlsRetriever:
    """Folds a user in from their history and scores every item by its factors."""

    name = "als"

    def __init__(self, artifact: AlsArtifact, history_len: int) -> None:
        """Serve from ``artifact`` using at most ``history_len`` history items."""
        self.artifact = artifact
        self.history_len = history_len
        self._index = {item: n for n, item in enumerate(artifact.item_ids)}

    @property
    def version(self) -> str:
        """Artifact version."""
        return self.artifact.version

    @property
    def manifest(self) -> dict[str, Any]:
        """The artifact manifest."""
        return self.artifact.manifest

    @property
    def users(self) -> list[str]:
        """Users with a stored history, sorted."""
        return sorted(self.artifact.histories.users)

    def history_items(self, user_id: str) -> list[str]:
        """The user's stored history as item ids, most recent first."""
        ids = self.artifact.item_ids
        return [ids[i] for i in self.artifact.histories.get(user_id) or []]

    def display_score(self, score: float) -> float:
        """A factor score as a [0, 1] response score: the predicted preference, clipped."""
        return min(1.0, max(0.0, score))

    def retrieve(
        self,
        user_id: str,
        context: RequestContext,
        n: int,
        history_items: Sequence[str] | None = None,
    ) -> list[tuple[str, float]] | None:
        """Top ``n`` (item_id, factor score) from ``history_items`` (most recent first) or,
        if not given, the stored history; ``None`` if no history item is known."""
        del context
        history = self.history_items(user_id) if history_items is None else list(history_items)
        rows = [self._index[i] for i in history[: self.history_len] if i in self._index]
        if not rows:
            return None
        a = self.artifact
        scores = a.item_factors @ fold_in(a.item_factors, a.gram, a.alpha, rows)
        return [(a.item_ids[i], float(scores[i])) for i in top_k(scores, n)]
