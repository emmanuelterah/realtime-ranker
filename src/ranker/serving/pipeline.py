"""The ranking pipeline seam.

P0 uses popularity as both retriever and ranker. P2 replaces ``_retrieve`` with
a two-tower ANN lookup; P3 replaces ``_rank`` with a LightGBM scorer. The API
and response contract do not change.

Every result says whether it was degraded and why (DESIGN.md §8.3). In P0 the
"full pipeline" is the most specific popularity bucket (surface + locale);
anything broader is a fallback and is counted as one.
"""

from __future__ import annotations

from dataclasses import dataclass

from ranker.common.schemas import RankedItem, RequestContext
from ranker.serving.popularity import PopularityStore

# Fallback reasons. Stable strings: they are metric labels and alert keys.
REASON_TOPPED_UP = "topped_up"  # primary bucket too short, padded from broader ones
REASON_SURFACE_ONLY = "surface_only"
REASON_LOCALE_ONLY = "locale_only"
REASON_GLOBAL = "global"
REASON_SHORT_LIST = "short_list"  # fewer than k items available at all
REASON_EMPTY = "empty"
REASON_PIPELINE_ERROR = "pipeline_error"

_TIER_REASON = {1: REASON_SURFACE_ONLY, 2: REASON_LOCALE_ONLY, 3: REASON_GLOBAL}


@dataclass(frozen=True, slots=True)
class Candidate:
    """An item proposed by retrieval, with its score, source and fallback tier."""

    item_id: str
    score: float
    source: str
    tier: int = 0


@dataclass(frozen=True, slots=True)
class RecommendResult:
    """What the pipeline returns: ranked items, the bucket used, and why it degraded."""

    items: list[RankedItem]
    bucket: str
    fallback_reason: str | None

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
    """Retrieve then rank. The seam that P2 and P3 replace, behind a fixed contract."""

    def __init__(self, store: PopularityStore, model_version: str) -> None:
        """Serve from ``store`` and label responses with ``model_version``."""
        self._store = store
        self.model_version = model_version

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
    ) -> RecommendResult:
        """Rank up to ``k`` items for ``context``, skipping ``exclude``."""
        candidates, bucket = self._retrieve(context, k, exclude or [])
        ranked = self._rank(candidates, k)
        return RecommendResult(ranked, bucket, fallback_reason(candidates, k))

    def global_fallback(self, k: int, exclude: list[str] | None = None) -> RecommendResult:
        """Last rung of the ladder: static global popularity, no context."""
        items, bucket = self._store.global_only(k, exclude or [])
        candidates = [Candidate(i.item_id, i.score, "popularity", 3) for i in items]
        reason = REASON_PIPELINE_ERROR if candidates else REASON_EMPTY
        return RecommendResult(self._rank(candidates, k), bucket, reason)

    def _retrieve(
        self, context: RequestContext, k: int, exclude: list[str]
    ) -> tuple[list[Candidate], str]:
        """Candidates from the popularity store, in fallback-ladder order."""
        items, bucket = self._store.recommend(context.surface, context.locale, k, exclude)
        return [Candidate(i.item_id, i.score, "popularity", i.tier) for i in items], bucket

    def _rank(self, candidates: list[Candidate], k: int) -> list[RankedItem]:
        """Order by tier then score, keep ``k``, and clamp scores into [0, 1]."""
        # Respect the fallback ladder: a more specific bucket always outranks a
        # broader one, because scores are normalised per bucket.
        ordered = sorted(candidates, key=lambda c: (c.tier, -c.score, c.item_id))[:k]
        return [
            RankedItem(
                item_id=c.item_id,
                score=round(max(0.0, min(1.0, c.score)), 6),
                rank=idx,
                source=c.source,
            )
            for idx, c in enumerate(ordered, start=1)
        ]
