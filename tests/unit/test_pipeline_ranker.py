"""Tests for re-ranking retrieval candidates in the serving pipeline."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest

from ranker.common.schemas import RequestContext
from ranker.ranking import model as ranking_model
from ranker.ranking.diversity import diversify
from ranker.ranking.features import RequestFeatures
from ranker.retrieval.artifact import load, resolve
from ranker.retrieval.retriever import Retriever
from ranker.serving.drift import DriftMonitor
from ranker.serving.pipeline import (
    RANKER_BUCKET,
    REASON_RANKER_ERROR,
    REASON_RANKER_SKIPPED,
    RankingPipeline,
)
from ranker.serving.popularity import PopularityStore

NOW = datetime(2026, 6, 1, 12, tzinfo=UTC)
CONTEXT = RequestContext(surface="home_feed", locale="en-US", device="ios")
USER = "u_000001"


@pytest.fixture(name="parts")
def fixture_parts(
    artifact_path: Path, retrieval_dir: Path, ranker_dir: Path
) -> tuple[PopularityStore, Retriever, ranking_model.RankerArtifact]:
    """Popularity store, retriever and ranker loaded from the session artifacts."""
    store = PopularityStore.load(artifact_path)
    retriever = Retriever(load(resolve(retrieval_dir)), 20)
    ranker = ranking_model.load(ranking_model.resolve(ranker_dir), retriever.version)
    return store, retriever, ranker


def _pipeline(parts, ranker=True) -> RankingPipeline:  # type: ignore[no-untyped-def]
    """A pipeline over ``parts``, with or without the ranker."""
    store, retriever, artifact = parts
    return RankingPipeline(store, "m", retriever, 20, artifact if ranker else None)


def test_ranker_order_matches_direct_scoring(parts) -> None:  # type: ignore[no-untyped-def]
    """Serving order equals the artifact's own ranking of the same candidates."""
    _, retriever, artifact = parts
    result = _pipeline(parts).recommend(CONTEXT, 10, user_id=USER, now=NOW)
    assert result.bucket == RANKER_BUCKET and result.fallback_reason is None
    hits = retriever.retrieve(USER, CONTEXT, 20)
    cands = [(item, score, rank) for rank, (item, score) in enumerate(hits, start=1)]
    request = RequestFeatures(
        USER, "home_feed", "en-US", "ios", NOW, tuple(retriever.history_items(USER))
    )
    raw = artifact.raw_scores(request, cands)
    expected = [cands[i][0] for i in sorted(range(len(cands)), key=lambda i: (-raw[i], i))][:10]
    assert [i.item_id for i in result.items] == expected
    probs = dict(zip((c[0] for c in cands), artifact.calibrator(raw), strict=True))
    assert [i.score for i in result.items] == [round(float(probs[i]), 6) for i in expected]
    assert {i.source for i in result.items} == {RANKER_BUCKET}


def test_model_version_is_the_rankers(parts) -> None:  # type: ignore[no-untyped-def]
    """With a ranker loaded, responses carry its version."""
    assert _pipeline(parts).model_version == "ranker-test"
    assert _pipeline(parts, ranker=False).model_version == "two_tower-test"


def test_skipped_ranking_serves_retrieval_order(parts) -> None:  # type: ignore[no-untyped-def]
    """Without time to rank, retrieval order is served and reported."""
    skipped = _pipeline(parts).recommend(CONTEXT, 10, user_id=USER, allow_ranking=False)
    plain = _pipeline(parts, ranker=False).recommend(CONTEXT, 10, user_id=USER)
    assert skipped.fallback_reason == REASON_RANKER_SKIPPED
    assert [i.item_id for i in skipped.items] == [i.item_id for i in plain.items]


def test_ranker_error_serves_retrieval_order(parts) -> None:  # type: ignore[no-untyped-def]
    """A failing ranker degrades to retrieval order with ``ranker_error``."""
    store, retriever, artifact = parts
    broken = ranking_model.RankerArtifact(
        artifact.version,
        artifact.booster,
        artifact.calibrator,
        None,  # type: ignore[arg-type]
        artifact.codes,
        artifact.categories,
        artifact.manifest,
    )
    result = RankingPipeline(store, "m", retriever, 20, broken).recommend(CONTEXT, 10, user_id=USER)
    plain = _pipeline(parts, ranker=False).recommend(CONTEXT, 10, user_id=USER)
    assert result.fallback_reason == REASON_RANKER_ERROR
    assert [i.item_id for i in result.items] == [i.item_id for i in plain.items]


def test_exclusions_never_reach_the_ranker(parts) -> None:  # type: ignore[no-untyped-def]
    """Excluded items are dropped before ranking."""
    first = _pipeline(parts).recommend(CONTEXT, 5, user_id=USER, now=NOW)
    banned = [i.item_id for i in first.items[:2]]
    again = _pipeline(parts).recommend(CONTEXT, 5, exclude=banned, user_id=USER, now=NOW)
    assert not set(banned) & {i.item_id for i in again.items}


def test_unknown_user_is_not_ranked(parts) -> None:  # type: ignore[no-untyped-def]
    """No history means popularity, not the ranker."""
    result = _pipeline(parts).recommend(CONTEXT, 5, user_id="brand-new")
    assert result.fallback_reason == "no_history"
    assert np.all([i.source == "popularity" for i in result.items])


def test_ranker_order_is_diversified_by_the_decay(parts) -> None:  # type: ignore[no-untyped-def]
    """With a decay, serving order is the ranker's order passed through ``diversify``."""
    store, retriever, artifact = parts
    plain = _pipeline(parts).recommend(CONTEXT, 20, user_id=USER, now=NOW)
    items = [i.item_id for i in plain.items]
    categories = {item: f"c{n % 2}" for n, item in enumerate(items)}
    diverse_artifact = replace(artifact, categories=categories)
    pipeline = RankingPipeline(store, "m", retriever, 20, diverse_artifact, category_decay=0.3)
    assert pipeline.category_decay == 0.3
    result = pipeline.recommend(CONTEXT, 10, user_id=USER, now=NOW)
    plain10 = _pipeline((store, retriever, diverse_artifact)).recommend(
        CONTEXT, 10, user_id=USER, now=NOW
    )
    order = diversify(
        [i.item_id for i in plain10.items], [i.score for i in plain10.items], categories, 0.3, 10
    )
    assert [i.item_id for i in result.items] == [plain10.items[j].item_id for j in order]
    assert sorted(i.item_id for i in result.items) == sorted(i.item_id for i in plain10.items)
    assert result.fallback_reason is None


def test_decay_comes_from_the_manifest_unless_overridden(parts) -> None:  # type: ignore[no-untyped-def]
    """The ranker's recorded decay is used by default; an override wins; bad values fail."""
    store, retriever, artifact = parts
    assert _pipeline(parts).category_decay == 1.0
    tuned = replace(artifact, manifest={**artifact.manifest, "category_decay": 0.8})
    assert RankingPipeline(store, "m", retriever, 20, tuned).category_decay == 0.8
    overridden = RankingPipeline(store, "m", retriever, 20, tuned, category_decay=1.0)
    assert overridden.category_decay == 1.0
    with pytest.raises(ValueError, match="category_decay"):
        RankingPipeline(store, "m", retriever, 20, tuned, category_decay=0.0)


class _BrokenMonitor(DriftMonitor):
    """A monitor whose every observation raises."""

    def observe(self, x: np.ndarray, scores: np.ndarray, at: float) -> None:
        """Raise."""
        del x, scores, at
        raise RuntimeError("monitor broke")


def test_ranked_requests_feed_the_drift_monitor(parts) -> None:  # type: ignore[no-untyped-def]
    """Each ranked request adds its candidates' rows; popularity fallbacks add nothing."""
    store, retriever, artifact = parts
    assert artifact.drift is not None
    monitor = DriftMonitor(artifact.drift, window_s=3600)
    pipeline = RankingPipeline(store, "m", retriever, 20, artifact, drift=monitor)
    result = pipeline.recommend(CONTEXT, 10, user_id=USER, now=NOW)
    pipeline.recommend(CONTEXT, 10, user_id="brand-new", now=NOW)
    info = monitor.info()
    assert info["requests_in_window"] == 1
    assert result.candidate_count == 20


def test_a_failing_drift_monitor_does_not_change_the_ranking(parts) -> None:  # type: ignore[no-untyped-def]
    """Ranking with a monitor that raises serves exactly the unmonitored order."""
    store, retriever, artifact = parts
    broken = _BrokenMonitor(artifact.drift, window_s=1)
    pipeline = RankingPipeline(store, "m", retriever, 20, artifact, drift=broken)
    monitored = pipeline.recommend(CONTEXT, 10, user_id=USER, now=NOW)
    plain = _pipeline(parts).recommend(CONTEXT, 10, user_id=USER, now=NOW)
    assert monitored == plain
