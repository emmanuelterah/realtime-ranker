from __future__ import annotations

from ranker.common.schemas import RequestContext
from ranker.serving.pipeline import RankingPipeline
from ranker.serving.popularity import PopularityStore


def _ids(pipeline: RankingPipeline, surface: str, locale: str, k: int) -> list[str]:
    items, _ = pipeline.recommend(RequestContext(surface=surface, locale=locale), k)
    return [item.item_id for item in items]


def test_specific_bucket_wins_score_ties() -> None:
    store = PopularityStore(
        global_table=[("i1", 1.0), ("i2", 0.8)],
        by_surface={"home": [("i3", 1.0)]},
        version="t",
    )
    assert _ids(RankingPipeline(store, "m"), "home", "fr-FR", 2) == ["i3", "i1"]


def test_global_top_up_never_outranks_context_bucket() -> None:
    store = PopularityStore(
        global_table=[(f"g{i}", 1.0 - i * 0.01) for i in range(10)],
        by_surface={"home": [("s1", 1.0), ("s2", 0.2), ("s3", 0.1)]},
        version="t",
    )
    assert _ids(RankingPipeline(store, "m"), "home", "xx", 5) == ["s1", "s2", "s3", "g0", "g1"]
