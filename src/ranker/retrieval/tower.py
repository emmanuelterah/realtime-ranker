"""NumPy inference for the two-tower user tower."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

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
    """Weights of the user tower, as exported from training."""

    item_emb: np.ndarray
    surface_emb: np.ndarray
    locale_emb: np.ndarray
    device_emb: np.ndarray
    w1: np.ndarray
    b1: np.ndarray
    w2: np.ndarray
    b2: np.ndarray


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
        """User vector for item-index ``history`` and context."""
        w = self.w
        if history:
            pooled = w.item_emb[np.asarray(history, dtype=np.int64)].mean(axis=0)
            has_history = 1.0
        else:
            pooled = np.zeros(w.item_emb.shape[1], dtype=np.float32)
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
        return l2_normalize(h @ w.w2 + w.b2)
