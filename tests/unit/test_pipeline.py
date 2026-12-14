"""Tests for the ranking pipeline and its fallback reasons."""

from __future__ import annotations

from ranker.common.schemas import RequestContext
from ranker.serving.pipeline import (
    REASON_EMPTY,
    REASON_GLOBAL,
    REASON_NO_HISTORY,
    REASON_PIPELINE_ERROR,
    REASON_RETRIEVAL_ERROR,
    REASON_SHORT_LIST,
    REASON_SURFACE_ONLY,
    REASON_TOPPED_UP,
    RankingPipeline,
)
from ranker.serving.popularity import PopularityStore


def _pipeline(**tables: object) -> RankingPipeline:
    """A pipeline over a store built from the given tables."""
    return RankingPipeline(PopularityStore(version="t", **tables), "m")  # type: ignore[arg-type]


def _run(pipeline: RankingPipeline, surface: str, locale: str, k: int):
    """Recommend ``k`` items for a surface and locale."""
    return pipeline.recommend(RequestContext(surface=surface, locale=locale), k)


def test_specific_bucket_wins_score_ties() -> None:
    """A context item beats a global item with the same score."""
    pipeline = _pipeline(
        global_table=[("i1", 1.0), ("i2", 0.8)],
        by_surface={"home": [("i3", 1.0)]},
    )
    result = _run(pipeline, "home", "fr-FR", 2)
    assert [i.item_id for i in result.items] == ["i3", "i1"]


def test_global_top_up_never_outranks_context_bucket() -> None:
    """Global top-up items always come after the context bucket."""
    pipeline = _pipeline(
        global_table=[(f"g{i}", 1.0 - i * 0.01) for i in range(10)],
        by_surface={"home": [("s1", 1.0), ("s2", 0.2), ("s3", 0.1)]},
    )
    result = _run(pipeline, "home", "xx", 5)
    assert [i.item_id for i in result.items] == ["s1", "s2", "s3", "g0", "g1"]


def test_primary_bucket_is_not_a_fallback() -> None:
    """A full surface+locale result is not degraded."""
    pipeline = _pipeline(
        global_table=[("g1", 1.0)],
        by_surface_locale={"home|en-US": [("a", 1.0), ("b", 0.5)]},
    )
    result = _run(pipeline, "home", "en-US", 2)
    assert result.fallback_reason is None
    assert result.fallback_used is False


def test_fallback_reasons() -> None:
    """Each rung of the ladder reports its own reason."""
    pipeline = _pipeline(
        global_table=[("g1", 1.0), ("g2", 0.5)],
        by_surface={"home": [("s1", 1.0)]},
        by_surface_locale={"home|en-US": [("a", 1.0)]},
    )
    assert _run(pipeline, "home", "en-US", 2).fallback_reason == REASON_TOPPED_UP
    assert _run(pipeline, "home", "de-DE", 1).fallback_reason == REASON_SURFACE_ONLY
    assert _run(pipeline, "search", "de-DE", 2).fallback_reason == REASON_GLOBAL
    assert _run(pipeline, "home", "en-US", 1).fallback_reason is None


def test_short_list_and_empty() -> None:
    """Too few items, or none, are reported as such."""
    short = _pipeline(by_surface_locale={"home|en-US": [("a", 1.0)]})
    assert _run(short, "home", "en-US", 3).fallback_reason == REASON_SHORT_LIST
    empty = _pipeline()
    result = _run(empty, "home", "en-US", 3)
    assert not result.items
    assert result.fallback_reason == REASON_EMPTY


def test_global_fallback_marks_pipeline_error() -> None:
    """The emergency rung is labelled pipeline_error and honours exclusions."""
    pipeline = _pipeline(global_table=[("g1", 1.0), ("g2", 0.5)])
    result = pipeline.global_fallback(5, exclude=["g2"])
    assert [i.item_id for i in result.items] == ["g1"]
    assert result.fallback_reason == REASON_PIPELINE_ERROR


class FakeRetriever:
    """Returns canned hits, ``None`` for unknown users, or raises."""

    name = "two_tower"
    version = "tt-test"
    manifest: dict[str, str] = {}

    def __init__(self, hits: dict[str, list[tuple[str, float]]], fail: bool = False) -> None:
        """Serve ``hits`` per user; raise on every call if ``fail``."""
        self.hits = hits
        self.fail = fail

    @property
    def users(self) -> list[str]:
        """Users with canned hits."""
        return sorted(self.hits)

    def history_items(self, user_id: str) -> list[str]:
        """No stored history."""
        del user_id
        return []

    def display_score(self, score: float) -> float:
        """A cosine as a [0, 1] score."""
        return (score + 1.0) / 2.0

    def retrieve(self, user_id: str, context: RequestContext, n: int, history_items=None):  # type: ignore[no-untyped-def]
        """Canned hits, truncated to ``n``."""
        del context, history_items
        if self.fail:
            raise RuntimeError("index down")
        found = self.hits.get(user_id)
        return None if found is None else found[:n]


def _with_retriever(retriever: FakeRetriever) -> RankingPipeline:
    """Pipeline over a small popularity store plus ``retriever``."""
    store = PopularityStore(
        global_table=[("g1", 1.0), ("g2", 0.5)],
        by_surface_locale={"home|en-US": [("p1", 1.0), ("p2", 0.5)]},
        version="t",
    )
    return RankingPipeline(store, "m", retriever, candidates=10)  # type: ignore[arg-type]


def test_retrieval_is_primary_and_excludes_post_retrieval() -> None:
    """Known users get retrieval candidates by score, with exclusions applied afterwards."""
    pipeline = _with_retriever(FakeRetriever({"u": [("a", 0.9), ("b", 0.8), ("c", 0.1)]}))
    result = pipeline.recommend(RequestContext(surface="home", locale="en-US"), 2, ["a"], "u")
    assert [i.item_id for i in result.items] == ["b", "c"]
    assert all(i.source == "two_tower" for i in result.items)
    assert result.fallback_reason is None
    assert result.bucket == "two_tower"
    assert pipeline.model_version == "tt-test"


def test_short_retrieval_is_topped_up_from_popularity() -> None:
    """Too few retrieval hits are padded from popularity, after the retrieved items."""
    pipeline = _with_retriever(FakeRetriever({"u": [("a", 0.9)]}))
    result = pipeline.recommend(RequestContext(surface="home", locale="en-US"), 3, None, "u")
    assert [i.item_id for i in result.items] == ["a", "p1", "p2"]
    assert result.fallback_reason == REASON_TOPPED_UP


def test_users_without_history_get_popularity() -> None:
    """Users unknown to the retriever are served popularity with ``no_history``."""
    pipeline = _with_retriever(FakeRetriever({}))
    result = pipeline.recommend(RequestContext(surface="home", locale="en-US"), 2, None, "new")
    assert [i.item_id for i in result.items] == ["p1", "p2"]
    assert result.fallback_reason == REASON_NO_HISTORY


def test_retrieval_errors_fall_back_to_popularity() -> None:
    """A failing retriever yields popularity with ``retrieval_error``."""
    pipeline = _with_retriever(FakeRetriever({}, fail=True))
    result = pipeline.recommend(RequestContext(surface="home", locale="en-US"), 2, None, "u")
    assert len(result.items) == 2
    assert result.fallback_reason == REASON_RETRIEVAL_ERROR
