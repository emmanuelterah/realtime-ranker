"""LambdaMART ranker over two-tower candidates: training data, training, evaluation model.

Point-in-time in three ways. For a cutoff ``C``, the ranker learns from
requests in ``[C - window, C - label_window)``, so every training label had
settled by ``C``. Their candidates come from a two-tower model fitted on events
before ``C - window``. Their features come either from a ``FeatureState`` frozen
at ``C - window`` (``frozen``), or from replaying events into an online store up
to each request (``point_in_time``), which is what serving reads from Redis.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Protocol

import lightgbm as lgb
import numpy as np
from sklearn.isotonic import IsotonicRegression

from ranker.online.store import MemoryFeatureStore
from ranker.ranking.diversity import diversify
from ranker.ranking.drift import DriftReference
from ranker.ranking.features import (
    CATEGORICAL,
    FEATURE_NAMES,
    Codes,
    FeatureState,
    FeatureView,
    RequestFeatures,
    feature_matrix,
)
from ranker.ranking.model import Calibrator
from ranker.training.als import AlsModel
from ranker.training.config import CANDIDATE_SOURCES, EvalConfig, RankerConfig
from ranker.training.dataset import Dataset, EvalRequest
from ranker.training.two_tower import TwoTowerModel

LABEL_GAIN = [0.0, 1.0, 3.0, 7.0]


def request_features(request: EvalRequest) -> RequestFeatures:
    """The ranker's view of an evaluation request."""
    return RequestFeatures(
        user_id=request.user_id,
        surface=request.surface,
        locale=request.locale,
        device=request.device,
        ts=request.ts,
        history=tuple(request.history),
    )


class FeatureSource(Protocol):
    """Where a request's aggregates and history come from."""

    def features(self, request: EvalRequest) -> tuple[FeatureView, RequestFeatures]:
        """The aggregates view and request features for ``request``."""


class FrozenFeatures:
    """Aggregates from one ``FeatureState``; history from the request."""

    def __init__(self, state: FeatureState) -> None:
        """Serve every request from ``state``."""
        self.state = state

    def features(self, request: EvalRequest) -> tuple[FeatureView, RequestFeatures]:
        """The frozen state and the request's own history."""
        return self.state, request_features(request)


class ReplayFeatures:
    """Aggregates and history as the online store holds them at each request.

    Events are applied in time order up to each request; a request earlier than the
    last one replays from the start.
    """

    def __init__(self, events: Sequence[dict[str, Any]], history_len: int) -> None:
        """Replay ``events`` (oldest first, positives and impressions)."""
        self.events = events
        self._history_len = history_len
        self.store = self._empty_store()
        self._next = 0
        self._at: datetime | None = None

    def _empty_store(self) -> MemoryFeatureStore:
        """A store with none of the events applied."""
        ref = self.events[0]["ts"] if self.events else 0.0
        return MemoryFeatureStore(ref, self._history_len)

    def _reset(self) -> None:
        """Start over with an empty store."""
        self.store = self._empty_store()
        self._next = 0
        self._at = None

    def features(self, request: EvalRequest) -> tuple[FeatureView, RequestFeatures]:
        """The store at ``request.ts`` (events strictly before it) and its history."""
        if self._at is not None and request.ts < self._at:
            self._reset()
        events = self.events
        while self._next < len(events) and events[self._next]["ts"] < request.ts:
            self.store.apply(events[self._next])
            self._next += 1
        self._at = request.ts
        user = self.store.user(request.user_id)
        rf = RequestFeatures(
            user_id=request.user_id,
            surface=request.surface,
            locale=request.locale,
            device=request.device,
            ts=request.ts,
            history=user.history if user else (),
        )
        return self.store.view(request.ts), rf


def build_codes(events: Sequence[dict[str, Any]], categories: dict[str, str]) -> Codes:
    """Categorical codes from training events and the catalog."""
    return Codes.build(
        {
            "item_category": categories.values(),
            "surface": (e["surface"] for e in events if e.get("surface")),
            "locale": (e["context"]["locale"] for e in events if "locale" in e["context"]),
            "device": (e["context"]["device"] for e in events if "device" in e["context"]),
        }
    )


class CandidateModel(Protocol):
    """A retrieval model that can supply and score the ranker's candidates."""

    def fit(self, events: list[dict[str, Any]], as_of: datetime) -> None:
        """Train on ``events`` before ``as_of``."""

    def candidates(self, request: EvalRequest, n: int) -> list[tuple[str, float]] | None:
        """Top ``n`` (item, score), best first; ``None`` without usable history."""

    def score(self, request: EvalRequest, items: list[str]) -> list[float]:
        """Scores for ``items``; items the model does not know score -inf."""


@dataclass
class GroupedRows:
    """Feature rows grouped by request, for LambdaMART."""

    x: np.ndarray
    y: np.ndarray
    groups: list[int] = field(default_factory=list)

    @classmethod
    def build(
        cls,
        requests: Sequence[EvalRequest],
        retriever: CandidateModel,
        source: FeatureSource,
        codes: Codes,
        categories: dict[str, str],
        n: int,
    ) -> GroupedRows:
        """One group per request with retrieval candidates; label = graded outcome or 0."""
        xs, ys, groups = [], [], []
        for req in requests:
            hits = retriever.candidates(req, n)
            if not hits:
                continue
            gains = req.gains
            cands = [(item, score, rank) for rank, (item, score) in enumerate(hits, start=1)]
            view, rf = source.features(req)
            xs.append(feature_matrix(view, codes, categories, rf, cands))
            ys.append(np.array([gains.get(item, 0) for item, _, _ in cands], dtype=np.float64))
            groups.append(len(cands))
        if not xs:
            return cls(np.empty((0, len(FEATURE_NAMES))), np.empty(0), [])
        return cls(np.vstack(xs), np.concatenate(ys), groups)

    def concat(self, other: GroupedRows) -> GroupedRows:
        """These groups followed by ``other``'s."""
        return GroupedRows(
            np.vstack([self.x, other.x]),
            np.concatenate([self.y, other.y]),
            [*self.groups, *other.groups],
        )

    def select(self, indices: Sequence[int]) -> GroupedRows:
        """The groups at ``indices``, in that order."""
        starts = np.concatenate([[0], np.cumsum(self.groups)])
        rows = [np.arange(starts[i], starts[i + 1]) for i in indices]
        index = np.concatenate(rows) if rows else np.empty(0, dtype=np.int64)
        return GroupedRows(self.x[index], self.y[index], [self.groups[i] for i in indices])


@dataclass
class TrainedRanker:
    """A trained booster with its calibration, drift reference and training diagnostics."""

    booster: lgb.Booster
    calibrator: Calibrator
    diagnostics: dict[str, Any]
    reference: DriftReference


def lgb_params(cfg: RankerConfig) -> dict[str, Any]:
    """LightGBM parameters; single-threaded and deterministic."""
    return {
        "objective": "lambdarank",
        "metric": "ndcg",
        "ndcg_eval_at": [10],
        "label_gain": LABEL_GAIN,
        "lambdarank_truncation_level": cfg.lambdarank_truncation_level,
        "num_leaves": cfg.num_leaves,
        "learning_rate": cfg.learning_rate,
        "min_data_in_leaf": cfg.min_data_in_leaf,
        "feature_fraction": cfg.feature_fraction,
        "lambda_l2": cfg.lambda_l2,
        "feature_fraction_seed": cfg.seed,
        "seed": cfg.seed,
        "deterministic": True,
        "force_row_wise": True,
        "num_threads": 1,
        "verbosity": -1,
    }


def lgb_datasets(train: GroupedRows, valid: GroupedRows) -> tuple[lgb.Dataset, lgb.Dataset]:
    """LightGBM training and validation datasets with the ranker's features and groups."""
    dtrain = lgb.Dataset(
        train.x,
        train.y,
        group=train.groups,
        feature_name=list(FEATURE_NAMES),
        categorical_feature=[FEATURE_NAMES.index(c) for c in CATEGORICAL],
        free_raw_data=False,
    )
    dvalid = lgb.Dataset(
        valid.x, valid.y, group=valid.groups, reference=dtrain, free_raw_data=False
    )
    return dtrain, dvalid


def train_ranker(train: GroupedRows, valid: GroupedRows, cfg: RankerConfig) -> TrainedRanker:
    """Train ``cfg.n_estimators`` trees on ``train``, then fit isotonic calibration and the
    drift reference on ``valid`` (with ``train`` as the older rows for its trend)."""
    dtrain, dvalid = lgb_datasets(train, valid)
    evals: dict[str, Any] = {}
    booster = lgb.train(
        lgb_params(cfg),
        dtrain,
        num_boost_round=cfg.n_estimators,
        valid_sets=[dvalid],
        valid_names=["valid"],
        callbacks=[lgb.record_evaluation(evals)],
    )
    raw = booster.predict(valid.x, num_threads=1)
    iso = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip")
    iso.fit(raw, (valid.y > 0).astype(np.float64))
    calibrator = Calibrator(
        np.asarray(iso.X_thresholds_, dtype=np.float64),
        np.asarray(iso.y_thresholds_, dtype=np.float64),
    )
    booster.free_dataset()
    gain = booster.feature_importance(importance_type="gain")
    contrib = np.asarray(booster.predict(valid.x, pred_contrib=True, num_threads=1))[:, :-1]
    shap = np.abs(contrib).mean(axis=0) if contrib.size else np.zeros(len(FEATURE_NAMES))
    order = np.argsort(-gain, kind="stable")
    diagnostics = {
        "train_groups": len(train.groups),
        "valid_groups": len(valid.groups),
        "trees": booster.current_iteration(),
        "valid_ndcg@10": round(float(evals["valid"]["ndcg@10"][-1]), 6),
        "importance_gain": {FEATURE_NAMES[i]: round(float(gain[i]), 3) for i in order},
        "mean_abs_shap": {FEATURE_NAMES[i]: round(float(shap[i]), 6) for i in order},
    }
    scores = calibrator(np.asarray(raw, dtype=np.float64))
    reference = DriftReference.fit(valid.x, scores, older=train.x)
    return TrainedRanker(booster, calibrator, diagnostics, reference)


def split_by_time(
    requests: Sequence[EvalRequest], fraction: float
) -> tuple[list[EvalRequest], list[EvalRequest]]:
    """Oldest requests for training, the newest ``fraction`` for early stopping and calibration."""
    ordered = sorted(requests, key=lambda r: (r.ts, r.request_id))
    n_valid = max(1, math.ceil(len(ordered) * fraction)) if ordered else 0
    return ordered[: len(ordered) - n_valid], ordered[len(ordered) - n_valid :]


class RankerModel:
    """Retrieval candidates re-ordered by LambdaMART, behind the evaluation interface."""

    def __init__(
        self,
        cfg: EvalConfig,
        catalog: list[str],
        categories: dict[str, str],
        dataset: Dataset,
        fallback: Any,
        *,
        name: str = "ranker",
        candidate_source: str = "two_tower",
    ) -> None:
        """Ranker over ``catalog`` and ``candidate_source`` candidates.

        ``fallback`` serves requests without usable history.
        """
        if candidate_source not in CANDIDATE_SOURCES:
            raise ValueError(f"candidate_source must be one of {CANDIDATE_SOURCES}")
        self.name = name
        self.candidate_source = candidate_source
        self._cfg = cfg
        self._catalog = catalog
        self._categories = categories
        self._dataset = dataset
        self._fallback = fallback
        self.fitted_at: datetime | None = None
        self.retriever: CandidateModel | None = None
        self.state: FeatureState | None = None
        self.source: FeatureSource | None = None
        self.codes = Codes()
        self.trained: TrainedRanker | None = None

    def _candidate_model(self) -> CandidateModel:
        """An unfitted candidate model of this ranker's source, with its configured settings."""
        if self.candidate_source == "als":
            return AlsModel(self._cfg.als, self._fallback)
        return TwoTowerModel(
            self._cfg.two_tower, self._catalog, self._categories, self._fallback, self._cfg.als
        )

    def fit(self, events: list[dict[str, Any]], as_of: datetime) -> None:
        """Train on the window before ``as_of``, then prepare retrieval and state at ``as_of``."""
        self.fitted_at = as_of
        self.fit_ranker(events, as_of)
        self.retriever = self._candidate_model()
        self.retriever.fit(events, as_of)
        self.state = FeatureState.build(events, self._dataset.impressions_before(as_of), as_of)
        if self._cfg.ranker.features == "point_in_time":
            stream = self._dataset.replay_stream()
            self.source = ReplayFeatures(stream, self._cfg.two_tower.history_len)
        else:
            self.source = FrozenFeatures(self.state)

    def fit_ranker(self, events: list[dict[str, Any]], as_of: datetime) -> TrainedRanker:
        """Train the ranker on requests in the window before ``as_of``."""
        train_rows, valid_rows = self.training_rows(events, as_of)
        self.trained = train_ranker(train_rows, valid_rows, self._cfg.ranker)
        return self.trained

    def training_rows(
        self, events: list[dict[str, Any]], as_of: datetime
    ) -> tuple[GroupedRows, GroupedRows]:
        """Training and calibration rows for the window before ``as_of``, oldest first."""
        ds, rcfg = self._dataset, self._cfg.ranker
        b = ds.boundaries
        window_start = as_of - (b.end - b.start) * rcfg.train_window_fraction
        early_events = ds.fit_events(window_start)

        candidate_model = self._candidate_model()
        candidate_model.fit(early_events, window_start)
        settled = as_of - timedelta(hours=self._cfg.labels.window_hours)
        source: FeatureSource
        if rcfg.features == "point_in_time":
            source = ReplayFeatures(ds.replay_before(settled), self._cfg.two_tower.history_len)
        else:
            source = FrozenFeatures(
                FeatureState.build(early_events, ds.impressions_before(window_start), window_start)
            )
        self.codes = build_codes(events, self._categories)

        window = [
            r
            for r in ds.requests_between(window_start, settled, self._cfg.two_tower.history_len)
            if r.gains
        ]
        train_reqs, valid_reqs = split_by_time(window, rcfg.calibration_fraction)
        args = (candidate_model, source, self.codes, self._categories, rcfg.candidates)
        train_rows = GroupedRows.build(train_reqs, *args)
        valid_rows = GroupedRows.build(valid_reqs, *args)
        if not train_rows.groups or not valid_rows.groups:
            raise ValueError(
                f"too few ranker training requests in [{window_start}, {settled}): "
                f"{len(train_rows.groups)} train, {len(valid_rows.groups)} valid"
            )
        return train_rows, valid_rows

    def candidate_rows(
        self, request: EvalRequest, source: FeatureSource | None = None
    ) -> tuple[list[str], np.ndarray, np.ndarray] | None:
        """Candidates in retrieval order, their feature rows and raw scores; features from
        ``source`` or the fitted one. ``None`` without candidates."""
        assert self.retriever is not None and self.source is not None and self.trained is not None
        hits = self.retriever.candidates(request, self._cfg.ranker.candidates)
        if not hits:
            return None
        cands = [(item, score, rank) for rank, (item, score) in enumerate(hits, start=1)]
        view, rf = (source or self.source).features(request)
        x = feature_matrix(view, self.codes, self._categories, rf, cands)
        raw = np.asarray(self.trained.booster.predict(x, num_threads=1), dtype=np.float64)
        return [item for item, _, _ in cands], x, raw

    def scored(self, request: EvalRequest) -> list[tuple[str, float, float]] | None:
        """(item, raw score, calibrated probability) for each candidate, best first."""
        rows = self.candidate_rows(request)
        if rows is None:
            return None
        assert self.trained is not None
        items, _, raw = rows
        probs = self.trained.calibrator(raw)
        order = sorted(range(len(items)), key=lambda i: (-raw[i], i))
        return [(items[i], float(raw[i]), float(probs[i])) for i in order]

    def rank(self, request: EvalRequest, k: int) -> list[str]:
        """Top ``k`` re-ranked candidates; fallback when there is no usable history."""
        scored = self.scored(request)
        if scored is None:
            return self._fallback.rank(request, k)
        return [item for item, _, _ in scored[:k]]

    def score(self, request: EvalRequest, items: list[str]) -> list[float]:
        """Raw ranker scores for ``items`` (e.g. the shown slate)."""
        assert self.retriever is not None and self.source is not None and self.trained is not None
        cosines = self.retriever.score(request, items)
        if not request.history or all(math.isinf(c) for c in cosines):
            return self._fallback.score(request, items)
        hits = self.retriever.candidates(request, self._cfg.ranker.candidates) or []
        ranks = {item: n for n, (item, _) in enumerate(hits, start=1)}
        cap = self._cfg.ranker.candidates + 1
        cands = [
            (item, cos if math.isfinite(cos) else -1.0, ranks.get(item, cap))
            for item, cos in zip(items, cosines, strict=True)
        ]
        view, rf = self.source.features(request)
        x = feature_matrix(view, self.codes, self._categories, rf, cands)
        return [float(v) for v in self.trained.booster.predict(x, num_threads=1)]

    def calibration_pairs(self, request: EvalRequest) -> tuple[list[float], list[int]]:
        """Calibrated probabilities and binary outcomes for the request's candidates."""
        scored = self.scored(request)
        if scored is None:
            return [], []
        gains = request.gains
        return [p for _, _, p in scored], [1 if gains.get(i, 0) > 0 else 0 for i, _, _ in scored]

    def diagnostics(self) -> dict[str, Any]:
        """Training diagnostics: groups, best iteration, importance."""
        return dict(self.trained.diagnostics) if self.trained else {}


class DiversifiedRanker:
    """A ranker's order, diversified by category; shares the fitted ranker it wraps.

    Re-ranking NDCG over the logged slate uses the wrapped ranker's scores.
    """

    def __init__(
        self, base: RankerModel, decay: float, categories: dict[str, str], name: str
    ) -> None:
        """Diversify ``base`` with category ``decay``; report as ``name``."""
        self.base = base
        self.decay = decay
        self.categories = categories
        self.name = name

    def fit(self, events: list[dict[str, Any]], as_of: datetime) -> None:
        """Fit the wrapped ranker unless it has already been fitted at ``as_of``."""
        if self.base.fitted_at != as_of:
            self.base.fit(events, as_of)

    def rank(self, request: EvalRequest, k: int) -> list[str]:
        """Top ``k`` of the wrapped ranker's candidates in diversified order."""
        scored = self.base.scored(request)
        if scored is None:
            return self.base.rank(request, k)
        items = [item for item, _, _ in scored]
        order = diversify(items, [p for _, _, p in scored], self.categories, self.decay, k)
        return [items[i] for i in order[:k]]

    def score(self, request: EvalRequest, items: list[str]) -> list[float]:
        """The wrapped ranker's scores for ``items``."""
        return self.base.score(request, items)
