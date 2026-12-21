"""NumPy inference for the two-tower user tower."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, fields
from typing import Any

import numpy as np

UNKNOWN = 0


@dataclass(frozen=True)
class Vocab:
    """Token to index map; index 0 is reserved for unknown and padding."""

    tokens: tuple[str, ...]

    def index(self, token: str | None) -> int:
        """Index of ``token``, or 0 if unknown."""
        return self._lookup.get(token, UNKNOWN) if token is not None else UNKNOWN

    @property
    def _lookup(self) -> dict[str, int]:
        """Token to index, built once."""
        cached: dict[str, int] | None = self.__dict__.get("_cached")
        if cached is None:
            cached = {t: n + 1 for n, t in enumerate(self.tokens)}
            object.__setattr__(self, "_cached", cached)
        return cached

    def __len__(self) -> int:
        """Number of rows needed, including the reserved row."""
        return len(self.tokens) + 1


@dataclass(frozen=True)
class UserTowerWeights:
    """Weights of the user tower, as exported from training.

    The last three are optional: ``position_logits`` pools history with learned weights
    per position, ``history_vectors`` pools the item tower's vectors instead of the
    id embedding, and ``residual`` adds the pooled history to the output.
    """

    item_emb: np.ndarray
    surface_emb: np.ndarray
    locale_emb: np.ndarray
    device_emb: np.ndarray
    w1: np.ndarray
    b1: np.ndarray
    w2: np.ndarray
    b2: np.ndarray
    position_logits: np.ndarray | None = None
    history_vectors: np.ndarray | None = None
    residual: np.ndarray | None = None

    def arrays(self) -> dict[str, Any]:
        """The weights to save, by name; optional ones only if set."""
        out = {f.name: getattr(self, f.name) for f in fields(self)}
        return {k: v for k, v in out.items() if v is not None}

    @classmethod
    def from_arrays(cls, arrays: dict[str, np.ndarray]) -> UserTowerWeights:
        """Weights from saved arrays; optional ones missing from older artifacts are None."""
        return cls(**{f.name: arrays[f.name] for f in fields(cls) if f.name in arrays})


def l2_normalize(x: np.ndarray) -> np.ndarray:
    """Rows of ``x`` scaled to unit length (zero rows stay zero)."""
    norm = np.linalg.norm(x, axis=-1, keepdims=True)
    return np.asarray(x / np.maximum(norm, 1e-12), dtype=np.float32)


class UserTower:
    """Maps (history, surface, locale, device) to a unit vector."""

    def __init__(
        self,
        weights: UserTowerWeights,
        items: Vocab,
        surfaces: Vocab,
        locales: Vocab,
        devices: Vocab,
    ) -> None:
        """Hold weights and vocabularies."""
        self.w = weights
        self.items = items
        self.surfaces = surfaces
        self.locales = locales
        self.devices = devices

    def encode_history(self, history: Sequence[str]) -> list[int]:
        """Item indexes for ``history``, unknown items dropped."""
        return [i for i in (self.items.index(h) for h in history) if i != UNKNOWN]

    def forward(
        self, history: Sequence[int], surface: str | None, locale: str | None, device: str | None
    ) -> np.ndarray:
        """User vector for item-index ``history`` (most recent first) and context."""
        w = self.w
        table = w.history_vectors if w.history_vectors is not None else w.item_emb
        if w.position_logits is not None:
            history = history[: len(w.position_logits)]
        if history:
            vectors = table[np.asarray(history, dtype=np.int64)]
            if w.position_logits is not None:
                logits = w.position_logits[: len(history)].astype(np.float64)
                weights = np.exp(logits - logits.max())
                pooled = (weights / weights.sum()).astype(np.float32) @ vectors
            else:
                pooled = vectors.mean(axis=0)
            has_history = 1.0
        else:
            pooled = np.zeros(table.shape[1], dtype=np.float32)
            has_history = 0.0
        x = np.concatenate(
            [
                pooled,
                w.surface_emb[self.surfaces.index(surface)],
                w.locale_emb[self.locales.index(locale)],
                w.device_emb[self.devices.index(device)],
                np.array([has_history], dtype=np.float32),
            ]
        ).astype(np.float32)
        h = np.maximum(x @ w.w1 + w.b1, 0.0)
        out = h @ w.w2 + w.b2
        if w.residual is not None:
            out = out + w.residual[0] * pooled
        return l2_normalize(out)
