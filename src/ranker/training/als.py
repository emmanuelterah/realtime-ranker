"""Implicit-feedback ALS (Hu, Koren and Volinsky, 2008) with fold-in for unseen users."""

from __future__ import annotations

from collections import Counter, deque
from datetime import datetime
from typing import Any

import numpy as np

from ranker.retrieval.als import AlsArtifact, fold_in, top_k
from ranker.retrieval.artifact import Histories
from ranker.training.config import AlsConfig
from ranker.training.dataset import EvalRequest

# Each chunk materialises about (entries + rows) * factors**2 float64 values: 2**25 is 256 MiB.
_CHUNK_ELEMENTS = 2**25


def solve_side(
    fixed: np.ndarray,
    rows: np.ndarray,
    cols: np.ndarray,
    conf: np.ndarray,
    n_rows: int,
    reg: float,
) -> np.ndarray:
    """Solve every row's factors given the other side's ``fixed`` factors.

    ``rows``, ``cols`` and ``conf`` hold the observed entries, sorted by row.
    """
    f = fixed.shape[1]
    gram = fixed.T @ fixed + reg * np.eye(f)
    out = np.zeros((n_rows, f))
    bounds = np.searchsorted(rows, np.arange(n_rows + 1))
    limit = max(1, _CHUNK_ELEMENTS // (f * f))
    start = 0
    while start < n_rows:
        end = start + 1
        while end < n_rows and bounds[end + 1] - bounds[start] + (end + 1 - start) <= limit:
            end += 1
        lo, hi = bounds[start], bounds[end]
        local = rows[lo:hi] - start
        y = fixed[cols[lo:hi]]
        c = conf[lo:hi]
        a = np.broadcast_to(gram, (end - start, f, f)).copy()
        np.add.at(a, local, (c - 1.0)[:, None, None] * y[:, :, None] * y[:, None, :])
        b = np.zeros((end - start, f))
        np.add.at(b, local, c[:, None] * y)
        out[start:end] = np.linalg.solve(a, b[:, :, None])[:, :, 0]
        start = end
    return out


class AlsModel:
    """ALS item factors; users are folded in from their request history."""

    name = "als"

    def __init__(self, cfg: AlsConfig, fallback: Any) -> None:
        """Use ``fallback`` (a fitted-alongside model) for requests with no usable history."""
        self._cfg = cfg
        self._fallback = fallback
        self.item_index: dict[str, int] = {}
        self.items: list[str] = []
        self.item_factors = np.zeros((0, cfg.factors))
        self._gram = np.zeros((cfg.factors, cfg.factors))

    def fit(self, events: list[dict[str, Any]], as_of: datetime) -> None:
        """Factorise the user-item interaction counts of ``events``."""
        self._fallback.fit(events, as_of)
        counts = Counter((e["user_id"], e["item_id"]) for e in events)
        users = sorted({u for u, _ in counts})
        self.items = sorted({i for _, i in counts})
        user_index = {u: n for n, u in enumerate(users)}
        self.item_index = {i: n for n, i in enumerate(self.items)}

        pairs = sorted(
            counts.items(), key=lambda kv: (user_index[kv[0][0]], self.item_index[kv[0][1]])
        )
        u_idx = np.array([user_index[u] for (u, _), _ in pairs], dtype=np.int64)
        i_idx = np.array([self.item_index[i] for (_, i), _ in pairs], dtype=np.int64)
        conf = 1.0 + self._cfg.alpha * np.array([n for _, n in pairs], dtype=np.float64)
        by_item = np.lexsort((u_idx, i_idx))

        rng = np.random.default_rng(self._cfg.seed)
        y = rng.normal(0, 0.01, (len(self.items), self._cfg.factors))
        for _ in range(self._cfg.iterations):
            x = solve_side(y, u_idx, i_idx, conf, len(users), self._cfg.regularization)
            y = solve_side(
                x,
                i_idx[by_item],
                u_idx[by_item],
                conf[by_item],
                len(self.items),
                self._cfg.regularization,
            )
        self.item_factors = y
        self._gram = y.T @ y + self._cfg.regularization * np.eye(self._cfg.factors)

    def user_vector(self, history: list[str]) -> np.ndarray | None:
        """Fold in a user from ``history``; ``None`` if no history item is known."""
        rows = [self.item_index[i] for i in history if i in self.item_index]
        if not rows:
            return None
        return fold_in(self.item_factors, self._gram, self._cfg.alpha, rows)

    def to_artifact(
        self,
        events: list[dict[str, Any]],
        history_len: int,
        version: str,
        manifest: dict[str, Any],
    ) -> AlsArtifact:
        """The serving artifact, with each user's last ``history_len`` known items from
        ``events`` (oldest first), most recent first."""
        recent: dict[str, deque[int]] = {}
        for e in events:
            row = self.item_index.get(e["item_id"])
            if row is not None:
                recent.setdefault(e["user_id"], deque(maxlen=history_len)).append(row)
        return AlsArtifact(
            version=version,
            item_ids=list(self.items),
            item_factors=self.item_factors,
            gram=self._gram,
            alpha=self._cfg.alpha,
            histories=Histories.from_mapping({u: list(reversed(q)) for u, q in recent.items()}),
            manifest=manifest,
        )

    def candidates(self, request: EvalRequest, n: int) -> list[tuple[str, float]] | None:
        """Top ``n`` (item, factor score), best first; ``None`` without usable history."""
        vec = self.user_vector(request.history)
        if vec is None:
            return None
        scores = self.item_factors @ vec
        return [(self.items[i], float(scores[i])) for i in top_k(scores, n)]

    def rank(self, request: EvalRequest, k: int) -> list[str]:
        """Top ``k`` items by factor score; fallback model when there is no usable history."""
        vec = self.user_vector(request.history)
        if vec is None:
            return self._fallback.rank(request, k)
        return [self.items[i] for i in top_k(self.item_factors @ vec, k)]

    def score(self, request: EvalRequest, items: list[str]) -> list[float]:
        """Factor scores for ``items``; unknown items score -inf."""
        vec = self.user_vector(request.history)
        if vec is None:
            return self._fallback.score(request, items)
        return [
            float(self.item_factors[self.item_index[i]] @ vec) if i in self.item_index else -np.inf
            for i in items
        ]
