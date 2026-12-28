"""Retrieve-then-rank pipeline with fallback reporting."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime

from ranker.common.logging import get_logger
from ranker.common.schemas import RankedItem, RequestContext
from ranker.online.store import UserFeatures, UserOverlay
from ranker.ranking.diversity import diversify
from ranker.ranking.features import FeatureState, FeatureView, RequestFeatures
from ranker.ranking.model import RankerArtifact
from ranker.retrieval.retriever import CandidateRetriever
from ranker.serving.drift import DriftMonitor
from ranker.serving.popularity import PopularityStore

# Fallback reasons (metric labels).
REASON_TOPPED_UP = "topped_up"
REASON_SURFACE_ONLY = "surface_only"
REASON_LOCALE_ONLY = "locale_only"
REASON_GLOBAL = "global"
REASON_SHORT_LIST = "short_list"
REASON_EMPTY = "empty"
REASON_PIPELINE_ERROR = "pipeline_error"
REASON_DEADLINE = "deadline_exceeded"
REASON_NO_HISTORY = "no_history"
REASON_RETRIEVAL_ERROR = "retrieval_error"
REASON_RANKER_ERROR = "ranker_error"
REASON_RANKER_SKIPPED = "ranker_skipped"

RANKER_BUCKET = "ranker"
# Reasons that mean a component raised, as opposed to a deliberate fallback.
ERROR_REASONS = frozenset({REASON_RANKER_ERROR, REASON_RETRIEVAL_ERROR, REASON_PIPELINE_ERROR})
# Reasons that mean the request ran out of time for a stage, not that anything raised.
DEGRADED_REASONS = frozenset({REASON_DEADLINE, REASON_RANKER_SKIPPED})

_TIER_REASON = {1: REASON_SURFACE_ONLY, 2: REASON_LOCALE_ONLY, 3: REASON_GLOBAL}


@dataclass(frozen=True, slots=True)
class Candidate:
    """An item proposed by retrieval, with its score, source and fallback tier."""

    item_id: str
    score: float
    source: str
    tier: int = 0
    position: int = 0


@dataclass(frozen=True, slots=True)
class RecommendResult:
    """Ranked items, the bucket used, and the fallback reason."""

    items: list[RankedItem]
    bucket: str
    fallback_reason: str | None
    candidate_count: int = 0

    @property
    def fallback_used(self) -> bool:
        """True if the result came from anything but the primary path."""
        return self.fallback_reason is not None


def fallback_reason(candidates: list[Candidate], k: int) -> str | None:
    """Classify a candidate list into a fallback reason, or ``None`` if it is not degraded."""
    if not candidates:
        return REASON_EMPTY
    first_tier = candidates[0].tier
    if first_tier > 0:
        return _TIER_REASON.get(first_tier, REASON_GLOBAL)
    if any(c.tier > 0 for c in candidates):
        return REASON_TOPPED_UP
    if len(candidates) < k:
        return REASON_SHORT_LIST
    return None


class RankingPipeline:
    """Retrieve, then rank."""

    def __init__(
        self,
        store: PopularityStore,
        model_version: str,
        retriever: CandidateRetriever | None = None,
        candidates: int = 100,
        ranker: RankerArtifact | None = None,
        *,
        category_decay: float | None = None,
        drift: DriftMonitor | None = None,
    ) -> None:
        """Serve from ``retriever`` (re-ranked by ``ranker`` if given), else from ``store``.

        The ranker's order is diversified by ``category_decay``, or if that is ``None``
        by the decay recorded in the ranker's manifest (1.0, off, if absent). Every ranked
        request's features and scores go to ``drift`` if given.
        """
        if category_decay is not None and not 0.0 < category_decay <= 1.0:
            raise ValueError("category_decay must be in (0, 1]")
        self._store = store
        self._retriever = retriever
        self._candidates = candidates
        self._ranker = ranker if retriever else None
        self._decay_override = category_decay
        self.drift = drift if self._ranker else None
        self._item_state: FeatureState | None = None
        if self._ranker:
            self.model_version = self._ranker.version
        else:
            self.model_version = retriever.version if retriever else model_version

    @property
    def store(self) -> PopularityStore:
        """The popularity store."""
        return self._store

    @property
    def ranker(self) -> RankerArtifact | None:
        """The loaded ranker, if any."""
        return self._ranker

    @property
    def candidates(self) -> int:
        """How many candidates retrieval asks for before exclusions."""
        return self._candidates

    @property
    def category_decay(self) -> float:
        """The decay diversifying the ranker's order; 1.0 means off."""
        if self._decay_override is not None:
            return self._decay_override
        if self._ranker is None:
            return 1.0
        return float(self._ranker.manifest.get("category_decay", 1.0))

    @property
    def item_state(self) -> FeatureState | None:
        """Item aggregates read from the online store, if any have been loaded."""
        return self._item_state

    def set_item_state(self, state: FeatureState) -> None:
        """Use ``state`` for item features from now on."""
        self._item_state = state

    @property
    def retriever(self) -> CandidateRetriever | None:
        """The loaded retriever, if any."""
        return self._retriever

    @property
    def ready(self) -> bool:
        """True once an artifact is loaded."""
        return self._store.loaded

    @property
    def artifact_version(self) -> str:
        """Version string of the loaded artifact."""
        return self._store.version

    @property
    def artifact_meta(self) -> dict[str, object]:
        """A copy of the loaded artifact's metadata."""
        return dict(self._store.meta)

    def recommend(
        self,
        context: RequestContext,
        k: int,
        exclude: list[str] | None = None,
        user_id: str | None = None,
        *,
        allow_ranking: bool = True,
        now: datetime | None = None,
        user: UserFeatures | None = None,
    ) -> RecommendResult:
        """Rank up to ``k`` items for ``user_id`` in ``context``, skipping ``exclude``.

        With a retriever, users without stored history get popularity with
        ``no_history``, and retrieval errors get popularity with ``retrieval_error``.
        With a ranker, candidates are re-ordered unless ``allow_ranking`` is false
        (``ranker_skipped``) or the ranker raises (``ranker_error``); either way
        retrieval order is served. ``user`` holds online features; without it,
        history and user aggregates come from the artifacts.
        """
        excluded = exclude or []
        if self._retriever is None or user_id is None:
            return self._popularity(context, k, excluded)
        try:
            hits = self._retriever.retrieve(
                user_id,
                context,
                self._candidates + len(excluded),
                user.history if user else None,
            )
        except Exception:  # pylint: disable=broad-exception-caught
            get_logger().exception("retrieval failed; serving popularity")
            return replace(
                self._popularity(context, k, excluded), fallback_reason=REASON_RETRIEVAL_ERROR
            )
        if hits is None:
            return replace(
                self._popularity(context, k, excluded), fallback_reason=REASON_NO_HISTORY
            )

        skip = set(excluded)
        retrieved = [
            (item, score, rank)
            for rank, (item, score) in enumerate(hits, start=1)
            if item not in skip
        ]
        candidates, bucket, forced = self._order(
            user_id, context, retrieved, allow_ranking, now or datetime.now(UTC), user, depth=k
        )
        if len(candidates) < k:
            fill, _ = self._store.recommend(
                context.surface,
                context.locale,
                k - len(candidates),
                [*excluded, *(c.item_id for c in candidates)],
            )
            candidates += [Candidate(i.item_id, i.score, "popularity", 1 + i.tier) for i in fill]
        ranked = self._rank(candidates, k)
        return RecommendResult(
            ranked, bucket, forced or fallback_reason(candidates, k), len(candidates)
        )

    def _order(
        self,
        user_id: str,
        context: RequestContext,
        retrieved: list[tuple[str, float, int]],
        allow_ranking: bool,
        now: datetime,
        user: UserFeatures | None,
        *,
        depth: int,
    ) -> tuple[list[Candidate], str, str | None]:
        """Candidates in serving order, the bucket name, and a forced fallback reason if any.

        Ranked order is diversified over the first ``depth`` positions.
        """
        assert self._retriever is not None
        source = self._retriever.name
        by_retrieval = [
            Candidate(item, self._retriever.display_score(score), source, 0)
            for item, score, _ in retrieved
        ]
        if self._ranker is None or not retrieved:
            return by_retrieval, source, None
        if not allow_ranking:
            return by_retrieval, source, REASON_RANKER_SKIPPED
        try:
            request = RequestFeatures(
                user_id=user_id,
                surface=context.surface,
                locale=context.locale,
                device=context.device,
                ts=now,
                history=user.history if user else tuple(self._retriever.history_items(user_id)),
            )
            x = self._ranker.features(request, retrieved, self._view(user_id, user))
            raw = self._ranker.predict(x)
            probs = self._ranker.calibrator(raw)
        except Exception:  # pylint: disable=broad-exception-caught
            get_logger().exception("ranker failed; serving retrieval order")
            return by_retrieval, source, REASON_RANKER_ERROR
        if self.drift is not None:
            try:
                self.drift.observe(x, probs, now.timestamp())
            except Exception:  # pylint: disable=broad-exception-caught
                get_logger().exception("drift monitor failed; ranking unaffected")
        order = sorted(range(len(retrieved)), key=lambda i: (-raw[i], i))
        decay = self.category_decay
        if decay < 1.0:
            picks = diversify(
                [retrieved[i][0] for i in order],
                [float(probs[i]) for i in order],
                self._ranker.categories,
                decay,
                depth,
            )
            order = [order[j] for j in picks]
        ranked = [
            Candidate(retrieved[i][0], float(probs[i]), RANKER_BUCKET, 0, position)
            for position, i in enumerate(order, start=1)
        ]
        return ranked, RANKER_BUCKET, None

    def _view(self, user_id: str, user: UserFeatures | None) -> FeatureView:
        """Item aggregates from the online store if loaded, else the artifact; user aggregates
        from ``user`` if given, else the artifact."""
        assert self._ranker is not None
        frozen = self._ranker.state
        total, last = (user.total, user.last) if user else frozen.user(user_id)
        return UserOverlay(self._item_state or frozen, total, last)

    def _popularity(self, context: RequestContext, k: int, exclude: list[str]) -> RecommendResult:
        """Popularity ranking for ``context``."""
        candidates, bucket = self._retrieve(context, k, exclude)
        ranked = self._rank(candidates, k)
        return RecommendResult(ranked, bucket, fallback_reason(candidates, k), len(candidates))

    def global_fallback(
        self, k: int, exclude: list[str] | None = None, reason: str = REASON_PIPELINE_ERROR
    ) -> RecommendResult:
        """Global popularity without context."""
        items, bucket = self._store.global_only(k, exclude or [])
        candidates = [Candidate(i.item_id, i.score, "popularity", 3) for i in items]
        return RecommendResult(
            self._rank(candidates, k),
            bucket,
            reason if candidates else REASON_EMPTY,
            len(candidates),
        )

    def _retrieve(
        self, context: RequestContext, k: int, exclude: list[str]
    ) -> tuple[list[Candidate], str]:
        """Candidates from the popularity store, in fallback-ladder order."""
        items, bucket = self._store.recommend(context.surface, context.locale, k, exclude)
        return [Candidate(i.item_id, i.score, "popularity", i.tier) for i in items], bucket

    def _rank(self, candidates: list[Candidate], k: int) -> list[RankedItem]:
        """Order by tier, ranker position, then score; keep ``k``; clamp scores into [0, 1]."""
        ordered = sorted(candidates, key=lambda c: (c.tier, c.position, -c.score, c.item_id))[:k]
        return [
            RankedItem(
                item_id=c.item_id,
                score=round(max(0.0, min(1.0, c.score)), 6),
                rank=idx,
                source=c.source,
            )
            for idx, c in enumerate(ordered, start=1)
        ]
