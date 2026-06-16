"""Baseline models for P1. Every later stage must beat these.

All models share one interface:

    fit(events, as_of)                 history strictly before as_of
    rank(request, k) -> item ids       full-catalog retrieval
    score(request, items) -> floats    re-ordering a given slate

``context_popularity`` is not a re-implementation: it builds the same artifact
as ``make popularity`` and ranks through the serving ``RankingPipeline``, so
offline numbers describe the code that actually serves.
"""

from __future__ import annotations

import hashlib
import random
from collections.abc import Callable
from datetime import datetime
from typing import Any, Protocol

from ranker.common.schemas import RequestContext
from ranker.data.build_popularity import build_from_events
from ranker.serving.pipeline import RankingPipeline
from ranker.serving.popularity import PopularityStore
from ranker.training.config import EvalConfig
from ranker.training.dataset import EvalRequest

# A fixed build time keeps artifacts byte-identical across runs.
_EPOCH = datetime(2000, 1, 1)


class Model(Protocol):
    name: str

    def fit(self, events: list[dict[str, Any]], as_of: datetime) -> None: ...
    def rank(self, request: EvalRequest, k: int) -> list[str]: ...
    def score(self, request: EvalRequest, items: list[str]) -> list[float]: ...


def _request_rng(seed: int, request_id: str) -> random.Random:
    digest = hashlib.sha256(f"{seed}:{request_id}".encode()).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


class RandomModel:
    """Lower bound. Seeded per request, so results do not depend on order."""

    name = "random"

    def __init__(self, catalog: list[str], seed: int) -> None:
        self._catalog = sorted(catalog)
        self._seed = seed

    def fit(self, events: list[dict[str, Any]], as_of: datetime) -> None:
        return None

    def rank(self, request: EvalRequest, k: int) -> list[str]:
        rng = _request_rng(self._seed, request.request_id)
        return rng.sample(self._catalog, min(k, len(self._catalog)))

    def score(self, request: EvalRequest, items: list[str]) -> list[float]:
        rng = _request_rng(self._seed + 1, request.request_id)
        return [rng.random() for _ in items]


class PopularityModel:
    """Decayed popularity, global or by context, served via the real pipeline."""

    def __init__(self, cfg: EvalConfig, *, use_context: bool) -> None:
        self.name = "context_popularity" if use_context else "global_popularity"
        self._cfg = cfg
        self._use_context = use_context
        self._pipeline: RankingPipeline | None = None
        self._store: PopularityStore | None = None
        self._rank_cache: dict[tuple[str, str, int], list[str]] = {}
        self._score_cache: dict[tuple[str, str], dict[str, tuple[int, float]]] = {}
        self.artifact: dict[str, Any] = {}

    def fit(self, events: list[dict[str, Any]], as_of: datetime) -> None:
        self.artifact = build_from_events(
            events,
            as_of=as_of,
            half_life_days=self._cfg.popularity.half_life_days,
            top_n=self._cfg.popularity.top_n,
            version=f"{self.name}@{as_of.isoformat()}",
            built_at=_EPOCH,
        )
        a = self.artifact
        self._store = PopularityStore(
            global_table=[(r["item_id"], r["score"]) for r in a["global"]],
            by_surface=_tables(a["by_surface"]) if self._use_context else {},
            by_locale=_tables(a["by_locale"]) if self._use_context else {},
            by_surface_locale=_tables(a["by_surface_locale"]) if self._use_context else {},
            version=a["version"],
        )
        self._pipeline = RankingPipeline(self._store, self.name)
        self._rank_cache.clear()
        self._score_cache.clear()

    def rank(self, request: EvalRequest, k: int) -> list[str]:
        assert self._pipeline is not None, "fit() first"
        key = (request.surface, request.locale, k)
        if key not in self._rank_cache:
            ctx = RequestContext(surface=request.surface, locale=request.locale)
            self._rank_cache[key] = [i.item_id for i in self._pipeline.recommend(ctx, k).items]
        return self._rank_cache[key]

    def score(self, request: EvalRequest, items: list[str]) -> list[float]:
        assert self._store is not None, "fit() first"
        key = (request.surface, request.locale)
        if key not in self._score_cache:
            self._score_cache[key] = self._store.scores(request.surface, request.locale)
        table = self._score_cache[key]
        # Tier dominates (more specific bucket first), then score within tier.
        return [(4 - table[i][0]) + table[i][1] if i in table else -1.0 for i in items]


def _tables(raw: dict[str, list[dict[str, Any]]]) -> dict[str, list[tuple[str, float]]]:
    return {k: [(r["item_id"], r["score"]) for r in rows] for k, rows in raw.items()}


def build_models(cfg: EvalConfig, catalog: list[str]) -> list[Model]:
    factories: dict[str, Callable[[], Model]] = {
        "random": lambda: RandomModel(catalog, cfg.evaluation.seed),
        "global_popularity": lambda: PopularityModel(cfg, use_context=False),
        "context_popularity": lambda: PopularityModel(cfg, use_context=True),
    }
    unknown = [m for m in cfg.models if m not in factories]
    if unknown:
        raise SystemExit(f"unknown models in config: {unknown}")
    return [factories[name]() for name in cfg.models]
