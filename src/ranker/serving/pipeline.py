"""The ranking pipeline seam.

P0 uses popularity as both retriever and ranker. P2 replaces ``_retrieve`` with
a two-tower ANN lookup; P3 replaces ``_rank`` with a LightGBM scorer. The API
and response contract do not change.
"""

from __future__ import annotations

from dataclasses import dataclass

from ranker.common.schemas import RankedItem, RequestContext
from ranker.serving.popularity import PopularityStore


@dataclass(frozen=True, slots=True)
class Candidate:
    item_id: str
    score: float
    source: str
    tier: int = 0


class RankingPipeline:
    def __init__(self, store: PopularityStore, model_version: str) -> None:
        self._store = store
        self.model_version = model_version

    @property
    def ready(self) -> bool:
        return self._store.loaded

    def recommend(
        self,
        context: RequestContext,
        k: int,
        exclude: list[str] | None = None,
    ) -> tuple[list[RankedItem], str]:
        candidates, bucket = self._retrieve(context, k, exclude or [])
        return self._rank(candidates, k), bucket

    def _retrieve(
        self, context: RequestContext, k: int, exclude: list[str]
    ) -> tuple[list[Candidate], str]:
        items, bucket = self._store.recommend(context.surface, context.locale, k, exclude)
        return [Candidate(i.item_id, i.score, "popularity", i.tier) for i in items], bucket

    def _rank(self, candidates: list[Candidate], k: int) -> list[RankedItem]:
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
