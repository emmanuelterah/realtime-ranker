"""Retrieval artifact: item vectors, HNSW index, user tower and user histories.

    <root>/<version>/{manifest.json, vocab.json, item_vectors.npy, index.faiss,
                      user_tower.npz, histories.npz}
    <root>/LATEST

Every file's SHA-256 is in the manifest; a mismatch refuses the load.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import faiss
import numpy as np

from ranker.common.artifacts import LATEST, MANIFEST, latest, publish
from ranker.common.hashing import sha256_file
from ranker.retrieval.tower import UserTower, UserTowerWeights, Vocab


class ArtifactError(RuntimeError):
    """The artifact is missing, incomplete or fails its checksums."""


def build_hnsw(vectors: np.ndarray, m: int, ef_construction: int) -> faiss.IndexHNSWFlat:
    """Inner-product HNSW index over unit ``vectors``, built single-threaded for determinism."""
    threads = faiss.omp_get_max_threads()
    faiss.omp_set_num_threads(1)
    try:
        index = faiss.IndexHNSWFlat(vectors.shape[1], m, faiss.METRIC_INNER_PRODUCT)
        index.hnsw.efConstruction = ef_construction
        index.add(np.ascontiguousarray(vectors, dtype=np.float32))
    finally:
        faiss.omp_set_num_threads(threads)
    return index


@dataclass
class Histories:
    """Most recent item indexes per user, in CSR form."""

    users: dict[str, int]
    offsets: np.ndarray
    items: np.ndarray

    @classmethod
    def from_mapping(cls, histories: Mapping[str, Sequence[int]]) -> Histories:
        """Build from ``{user_id: [item_index, ...]}``, users sorted."""
        users = sorted(histories)
        lengths = [len(histories[u]) for u in users]
        offsets = np.concatenate([[0], np.cumsum(lengths)]).astype(np.int64)
        flat = [i for u in users for i in histories[u]]
        return cls({u: n for n, u in enumerate(users)}, offsets, np.asarray(flat, dtype=np.int64))

    def get(self, user_id: str) -> list[int] | None:
        """Item indexes for ``user_id``, most recent first; ``None`` if unknown."""
        row = self.users.get(user_id)
        if row is None:
            return None
        return self.items[self.offsets[row] : self.offsets[row + 1]].tolist()

    def save(self, path: Path) -> None:
        """Write to an ``.npz`` file at ``path``."""
        np.savez(
            path,
            users=np.asarray(sorted(self.users, key=self.users.__getitem__)),
            offsets=self.offsets,
            items=self.items,
        )

    @classmethod
    def load(cls, path: Path) -> Histories:
        """Read a file written by ``save``."""
        with np.load(path) as z:
            return cls({str(u): n for n, u in enumerate(z["users"])}, z["offsets"], z["items"])


@dataclass
class RetrievalArtifact:
    """Everything needed to retrieve candidates for a user without torch."""

    version: str
    item_ids: list[str]
    item_vectors: np.ndarray
    index: faiss.Index
    tower: UserTower
    histories: Histories
    manifest: dict[str, Any]

    def search(self, vector: np.ndarray, n: int) -> tuple[list[str], list[float]]:
        """Top ``n`` items by inner product with ``vector``; with one row per interest, by
        each item's best inner product over the rows."""
        n = min(n, len(self.item_ids))
        if vector.ndim == 1:
            scores, idx = self.index.search(vector.reshape(1, -1).astype(np.float32), n)
            pairs = [(int(i), float(s)) for i, s in zip(idx[0], scores[0], strict=True) if i >= 0]
            return [self.item_ids[i] for i, _ in pairs], [s for _, s in pairs]
        best: dict[int, float] = {}
        for row in vector.astype(np.float32):
            # One query per call: faiss spreads a batch over threads, which costs more than
            # it saves for a few queries.
            scores, idx = self.index.search(row.reshape(1, -1), n)
            for i, s in zip(idx[0], scores[0], strict=True):
                if i >= 0 and s > best.get(int(i), -np.inf):
                    best[int(i)] = float(s)
        pairs = sorted(best.items(), key=lambda p: (-p[1], p[0]))[:n]
        return [self.item_ids[i] for i, _ in pairs], [s for _, s in pairs]

    def save(self, root: Path) -> Path:
        """Write to ``root/<version>``, fill in checksums, and point ``LATEST`` at it."""
        directory = root / self.version
        tmp = root / f".{self.version}.tmp"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        t = self.tower
        (tmp / "vocab.json").write_text(
            json.dumps(
                {
                    "item_ids": self.item_ids,
                    "tower_items": list(t.items.tokens),
                    "surfaces": list(t.surfaces.tokens),
                    "locales": list(t.locales.tokens),
                    "devices": list(t.devices.tokens),
                },
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        np.save(tmp / "item_vectors.npy", self.item_vectors.astype(np.float32))
        faiss.write_index(self.index, str(tmp / "index.faiss"))
        np.savez(tmp / "user_tower.npz", **t.w.arrays())
        self.histories.save(tmp / "histories.npz")
        self.manifest = publish(
            tmp,
            root,
            self.version,
            {
                **self.manifest,
                "items": len(self.item_ids),
                "users": len(self.histories.users),
                "dim": int(self.item_vectors.shape[1]),
            },
        )
        return directory


def resolve(root: Path) -> Path:
    """The artifact directory named by ``root/LATEST``."""
    directory = latest(root)
    if directory is None:
        raise ArtifactError(f"no {LATEST} under {root}")
    return directory


def verified_manifest(directory: Path) -> dict[str, Any]:
    """The manifest of ``directory``, after checking every file's SHA-256 against it."""
    manifest_path = directory / MANIFEST
    if not manifest_path.exists():
        raise ArtifactError(f"{manifest_path} not found")
    manifest: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
    for name, expected in manifest.get("files", {}).items():
        path = directory / name
        if not path.exists() or sha256_file(path) != expected:
            raise ArtifactError(f"{path} is missing or fails its checksum")
    return manifest


def load(directory: Path, ef_search: int = 128) -> RetrievalArtifact:
    """Load and verify an artifact directory. Raises ``ArtifactError`` on any mismatch."""
    manifest = verified_manifest(directory)

    vocab = json.loads((directory / "vocab.json").read_text(encoding="utf-8"))
    with np.load(directory / "user_tower.npz") as z:
        weights = UserTowerWeights.from_arrays({name: z[name] for name in z.files})
    histories = Histories.load(directory / "histories.npz")
    index = faiss.read_index(str(directory / "index.faiss"))
    faiss.ParameterSpace().set_index_parameter(index, "efSearch", ef_search)
    tower = UserTower(
        weights,
        Vocab(tuple(vocab["tower_items"])),
        Vocab(tuple(vocab["surfaces"])),
        Vocab(tuple(vocab["locales"])),
        Vocab(tuple(vocab["devices"])),
    )
    return RetrievalArtifact(
        version=manifest["version"],
        item_ids=list(vocab["item_ids"]),
        item_vectors=np.load(directory / "item_vectors.npy"),
        index=index,
        tower=tower,
        histories=histories,
        manifest=manifest,
    )
