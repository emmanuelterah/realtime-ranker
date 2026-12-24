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
class AttentionWeights:  # pylint: disable=too-many-instance-attributes
    """One pre-norm transformer layer over the history, read at position 0.

    ``ln1`` and ``ln2`` stack the layer-norm gain and bias. ``w_in`` maps to the
    concatenated query, key and value; matrices are stored input-by-output.
    """

    pos: np.ndarray
    ln1: np.ndarray
    w_in: np.ndarray
    b_in: np.ndarray
    w_out: np.ndarray
    b_out: np.ndarray
    ln2: np.ndarray
    w_ff1: np.ndarray
    b_ff1: np.ndarray
    w_ff2: np.ndarray
    b_ff2: np.ndarray
    heads: np.ndarray

    def __call__(self, x: np.ndarray) -> np.ndarray:
        """The layer's output at the most recent position for history vectors ``x``
        (most recent first, at most ``len(pos)`` rows)."""
        x = x.astype(np.float64) + self.pos[: len(x)]
        dim, heads = x.shape[1], int(self.heads[0])
        h = _layer_norm(x, self.ln1)
        q = h[0] @ self.w_in[:, :dim] + self.b_in[:dim]
        k = h @ self.w_in[:, dim : 2 * dim] + self.b_in[dim : 2 * dim]
        v = h @ self.w_in[:, 2 * dim :] + self.b_in[2 * dim :]
        width = dim // heads
        q, k, v = q.reshape(heads, width), k.reshape(-1, heads, width), v.reshape(-1, heads, width)
        scores = np.einsum("hd,lhd->hl", q, k) / np.sqrt(width)
        scores = np.exp(scores - scores.max(axis=1, keepdims=True))
        scores /= scores.sum(axis=1, keepdims=True)
        attended = np.einsum("hl,lhd->hd", scores, v).reshape(dim)
        y = x[0] + attended @ self.w_out + self.b_out
        ff = np.maximum(_layer_norm(y, self.ln2) @ self.w_ff1 + self.b_ff1, 0.0)
        return np.asarray(y + ff @ self.w_ff2 + self.b_ff2, dtype=np.float32)


def _layer_norm(x: np.ndarray, gain_bias: np.ndarray, eps: float = 1e-5) -> np.ndarray:
    """Layer norm over the last axis with ``gain_bias`` = (gain, bias)."""
    mean = x.mean(axis=-1, keepdims=True)
    var = x.var(axis=-1, keepdims=True)
    return np.asarray((x - mean) / np.sqrt(var + eps) * gain_bias[0] + gain_bias[1])


@dataclass(frozen=True)
class UserTowerWeights:
    """Weights of the user tower, as exported from training.

    The rest are optional: ``position_logits`` pools history with learned weights per
    position, ``attention`` pools it with a transformer layer, ``interest_queries`` and
    ``interest_positions`` pool it once per interest into several user vectors,
    ``history_vectors`` pools the item tower's vectors instead of the id embedding, and
    ``residual`` adds the pooled history to the output.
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
    interest_queries: np.ndarray | None = None
    interest_positions: np.ndarray | None = None
    attention: AttentionWeights | None = None

    def arrays(self) -> dict[str, Any]:
        """The weights to save, by name; optional ones only if set, attention ones as
        ``attention.<name>``."""
        out = {f.name: getattr(self, f.name) for f in fields(self) if f.name != "attention"}
        if self.attention is not None:
            out |= {
                f"attention.{f.name}": getattr(self.attention, f.name)
                for f in fields(AttentionWeights)
            }
        return {k: v for k, v in out.items() if v is not None}

    @classmethod
    def from_arrays(cls, arrays: dict[str, np.ndarray]) -> UserTowerWeights:
        """Weights from saved arrays; optional ones missing from older artifacts are None."""
        names = {f.name for f in fields(cls)} - {"attention"}
        attention = None
        if "attention.pos" in arrays:
            attention = AttentionWeights(
                **{f.name: arrays[f"attention.{f.name}"] for f in fields(AttentionWeights)}
            )
        return cls(**{n: arrays[n] for n in names if n in arrays}, attention=attention)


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
        """User vector for item-index ``history`` (most recent first) and context; with
        interests, one row per interest."""
        w = self.w
        if w.interest_queries is not None:
            return self._interests(history, surface, locale, device)
        table = w.history_vectors if w.history_vectors is not None else w.item_emb
        if w.position_logits is not None:
            history = history[: len(w.position_logits)]
        if w.attention is not None:
            history = history[: len(w.attention.pos)]
        if history:
            vectors = table[np.asarray(history, dtype=np.int64)]
            if w.attention is not None:
                pooled = w.attention(vectors)
            elif w.position_logits is not None:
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

    def _interests(
        self, history: Sequence[int], surface: str | None, locale: str | None, device: str | None
    ) -> np.ndarray:
        """One unit vector per interest: history pooled with each interest's query and
        position weights, then the shared MLP."""
        w = self.w
        assert w.interest_queries is not None and w.interest_positions is not None
        table = w.history_vectors if w.history_vectors is not None else w.item_emb
        history = history[: w.interest_positions.shape[1]]
        k = len(w.interest_queries)
        if history:
            vectors = table[np.asarray(history, dtype=np.int64)].astype(np.float64)
            logits = w.interest_queries.astype(np.float64) @ vectors.T
            logits += w.interest_positions[:, : len(history)]
            weights = np.exp(logits - logits.max(axis=1, keepdims=True))
            weights /= weights.sum(axis=1, keepdims=True)
            pooled = (weights @ vectors).astype(np.float32)
            has_history = 1.0
        else:
            pooled = np.zeros((k, table.shape[1]), dtype=np.float32)
            has_history = 0.0
        context = np.concatenate(
            [
                w.surface_emb[self.surfaces.index(surface)],
                w.locale_emb[self.locales.index(locale)],
                w.device_emb[self.devices.index(device)],
                np.array([has_history], dtype=np.float32),
            ]
        )
        x = np.concatenate([pooled, np.tile(context, (k, 1))], axis=1).astype(np.float32)
        out = np.maximum(x @ w.w1 + w.b1, 0.0) @ w.w2 + w.b2
        if w.residual is not None:
            out = out + w.residual[0] * pooled
        return l2_normalize(out)
