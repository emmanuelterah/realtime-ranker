"""Offline models behind one interface, and the factory that builds them from config."""

from __future__ import annotations

import hashlib
import random
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import Any, Protocol

from ranker.common.schemas import RequestContext
from ranker.data.build_popularity import build_from_events
from ranker.serving.pipeline import RankingPipeline
from ranker.serving.popularity import PopularityStore
from ranker.training.als import AlsModel
from ranker.training.config import EvalConfig
from ranker.training.dataset import Dataset, EvalRequest
from ranker.training.ranker import DiversifiedRanker, RankerModel
from ranker.training.two_tower import TwoTowerModel

_EPOCH = datetime(2000, 1, 1)

DIVERSE_SUFFIX = "_diverse"


class Model(Protocol):
    """The interface every offline model implements."""

    name: str

    def fit(self, events: list[dict[str, Any]], as_of: datetime) -> None:
        """Fit on ``events``, all before ``as_of``."""

    def rank(self, request: EvalRequest, k: int) -> list[str]:
        """Top ``k`` catalog items for ``request``."""

    def score(self, request: EvalRequest, items: list[str]) -> list[float]:
        """Scores for ``items``; higher ranks first."""


def _request_rng(seed: int, request_id: str) -> random.Random:
    """A random generator seeded from ``seed`` and the request id."""
    digest = hashlib.sha256(f"{seed}:{request_id}".encode()).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


class RandomModel:
    """Random ranking, seeded per request."""

    name = "random"

    def __init__(self, catalog: list[str], seed: int) -> None:
        """Sample from ``catalog`` with a fixed ``seed``."""
        self._catalog = sorted(catalog)
        self._seed = seed

    def fit(self, events: list[dict[str, Any]], as_of: datetime) -> None:
        """Nothing to learn."""
        del events, as_of

    def rank(self, request: EvalRequest, k: int) -> list[str]:
        """A random sample of ``k`` catalog items, the same every time for a request."""
        rng = _request_rng(self._seed, request.request_id)
        return rng.sample(self._catalog, min(k, len(self._catalog)))

    def score(self, request: EvalRequest, items: list[str]) -> list[float]:
        """Random scores, the same every time for a request."""
        rng = _request_rng(self._seed + 1, request.request_id)
        return [rng.random() for _ in items]


class PopularityModel:
    """Decayed popularity, global or by context, served via the real pipeline."""

    def __init__(self, cfg: EvalConfig, *, use_context: bool) -> None:
        """Global popularity, or the full context ladder if ``use_context``."""
        self.name = "context_popularity" if use_context else "global_popularity"
        self._cfg = cfg
        self._use_context = use_context
        self._pipeline: RankingPipeline | None = None
        self._store: PopularityStore | None = None
        self._rank_cache: dict[tuple[str, str, int], list[str]] = {}
        self._score_cache: dict[tuple[str, str], dict[str, tuple[int, float]]] = {}
        self.artifact: dict[str, Any] = {}

    def fit(self, events: list[dict[str, Any]], as_of: datetime) -> None:
        """Build a point-in-time artifact at ``as_of`` and load it into a serving pipeline."""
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
        """Rank via ``RankingPipeline``, cached per context and ``k``."""
        assert self._pipeline is not None, "fit() first"
        key = (request.surface, request.locale, k)
        if key not in self._rank_cache:
            ctx = RequestContext(surface=request.surface, locale=request.locale)
            self._rank_cache[key] = [i.item_id for i in self._pipeline.recommend(ctx, k).items]
        return self._rank_cache[key]

    def score(self, request: EvalRequest, items: list[str]) -> list[float]:
        """Score by tier, then popularity; unknown items score -1."""
        assert self._store is not None, "fit() first"
        key = (request.surface, request.locale)
        if key not in self._score_cache:
            self._score_cache[key] = self._store.scores(request.surface, request.locale)
        table = self._score_cache[key]
        return [(4 - table[i][0]) + table[i][1] if i in table else -1.0 for i in items]


def _tables(raw: dict[str, list[dict[str, Any]]]) -> dict[str, list[tuple[str, float]]]:
    """Convert artifact tables to the ``(item_id, score)`` form ``PopularityStore`` takes."""
    return {k: [(r["item_id"], r["score"]) for r in rows] for k, rows in raw.items()}


def build_models(
    cfg: EvalConfig,
    catalog: list[str],
    categories: dict[str, str] | None = None,
    dataset: Dataset | None = None,
) -> list[Model]:
    """Instantiate the models named in the config, in order.

    ``als``, ``two_tower`` and the rankers fall back to context popularity for
    requests without usable history. The rankers need ``dataset`` for their
    training window; ``ranker_frozen`` uses frozen features whatever the config
    says, and ``ranker_als`` re-orders ALS candidates instead of two-tower ones.
    A ranker name with ``_diverse`` appended is that ranker's order diversified by
    the config's ``diversity`` decay for its candidate source, sharing the ranker fitted
    under its own name when that is in the list too.
    """
    factories: dict[str, Callable[[], Model]] = {
        "random": lambda: RandomModel(catalog, cfg.evaluation.seed),
        "global_popularity": lambda: PopularityModel(cfg, use_context=False),
        "context_popularity": lambda: PopularityModel(cfg, use_context=True),
        "als": lambda: AlsModel(cfg.als, PopularityModel(cfg, use_context=True)),
        "two_tower": lambda: TwoTowerModel(
            cfg.two_tower,
            catalog,
            categories or {},
            PopularityModel(cfg, use_context=True),
            cfg.als,
        ),
    }
    if dataset is not None:
        frozen = replace(cfg, ranker=replace(cfg.ranker, features="frozen"))
        factories["ranker"] = lambda: RankerModel(
            cfg, catalog, categories or {}, dataset, PopularityModel(cfg, use_context=True)
        )
        factories["ranker_frozen"] = lambda: RankerModel(
            frozen,
            catalog,
            categories or {},
            dataset,
            PopularityModel(cfg, use_context=True),
            name="ranker_frozen",
        )
        factories["ranker_als"] = lambda: RankerModel(
            cfg,
            catalog,
            categories or {},
            dataset,
            PopularityModel(cfg, use_context=True),
            name="ranker_als",
            candidate_source="als",
        )
    diverse = [m for m in cfg.models if m.endswith(DIVERSE_SUFFIX)]
    if diverse and cfg.diversity is None:
        raise SystemExit(f"{diverse} need a diversity section in the config")
    bases = [m.removesuffix(DIVERSE_SUFFIX) for m in diverse]
    unknown = [m for m in [*cfg.models, *bases] if m not in factories and m not in diverse]
    if unknown:
        raise SystemExit(f"unknown models in config: {unknown}")
    built: dict[str, Model] = {}
    for name in cfg.models:
        if name in diverse:
            base_name = name.removesuffix(DIVERSE_SUFFIX)
            base = built.get(base_name) or factories[base_name]()
            assert isinstance(base, RankerModel) and cfg.diversity is not None
            built[name] = DiversifiedRanker(
                base, cfg.diversity.decay_for(base.candidate_source), categories or {}, name
            )
        else:
            built[name] = factories[name]()
    return [built[name] for name in cfg.models]
