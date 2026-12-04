"""Tests for reading online features in serving: fail-open reads and item refresh."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
import redis.asyncio as aioredis

from ranker.common.breaker import BreakerState, CircuitBreaker
from ranker.common.schemas import RequestContext
from ranker.online.redis_store import RedisFeatureStore
from ranker.online.store import MemoryFeatureStore, UserFeatures, UserOverlay
from ranker.ranking import model as ranking_model
from ranker.ranking.features import RequestFeatures
from ranker.retrieval.artifact import load, resolve
from ranker.retrieval.retriever import Retriever
from ranker.serving.online import OnlineFeatures
from ranker.serving.pipeline import RANKER_BUCKET, RankingPipeline
from ranker.serving.popularity import PopularityStore

NOW = datetime(2026, 6, 1, 12, tzinfo=UTC)
CONTEXT = RequestContext(surface="home_feed", locale="en-US", device="ios")


def _dead_store() -> RedisFeatureStore:
    """A store pointed at a closed port."""
    client = aioredis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.05)
    breaker = CircuitBreaker(failure_threshold=2, reset_after_s=60, name="features-test")
    return RedisFeatureStore(client, timeout_s=0.2, breaker=breaker)


@pytest.fixture(name="pipeline")
def fixture_pipeline(artifact_path: Path, retrieval_dir: Path, ranker_dir: Path) -> RankingPipeline:
    """A pipeline with popularity, retrieval and the ranker loaded."""
    retriever = Retriever(load(resolve(retrieval_dir)), 20)
    ranker = ranking_model.load(ranking_model.resolve(ranker_dir), retriever.version)
    return RankingPipeline(PopularityStore.load(artifact_path), "m", retriever, 20, ranker)


@pytest.mark.asyncio
async def test_unreachable_store_fails_open_and_opens_the_breaker() -> None:
    """User reads return ``None`` and stop being attempted once the breaker opens."""
    store = _dead_store()
    try:
        assert await store.user("u1") is None
        assert await store.user("u1") is None
        assert store.breaker.state is BreakerState.OPEN
        assert await store.user("u1") is None
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_failed_refresh_keeps_artifact_features(pipeline: RankingPipeline) -> None:
    """A refresh that cannot reach Redis leaves the pipeline on artifact item features."""
    online = OnlineFeatures(_dead_store(), pipeline, refresh_s=60)
    try:
        assert await online.refresh() is False
        assert pipeline.item_state is None
        assert online.info()["items"] == 0
    finally:
        await online.close()


def test_online_history_reaches_users_unknown_to_the_artifact(pipeline: RankingPipeline) -> None:
    """A user absent from the artifact is retrieved and ranked from online history."""
    assert pipeline.recommend(CONTEXT, 5, user_id="brand-new", now=NOW).fallback_reason == (
        "no_history"
    )
    retriever = pipeline.retriever
    assert retriever is not None
    history = tuple(retriever.history_items("u_000001"))
    user = UserFeatures(history, 7, NOW.timestamp() - 3600)
    result = pipeline.recommend(CONTEXT, 5, user_id="brand-new", now=NOW, user=user)
    assert result.bucket == RANKER_BUCKET and result.fallback_reason is None


def test_online_features_score_like_the_artifact_would(pipeline: RankingPipeline) -> None:
    """With online item state and user features, serving scores equal direct scoring."""
    ranker, retriever = pipeline.ranker, pipeline.retriever
    assert ranker is not None and retriever is not None
    store = MemoryFeatureStore(ranker.state.as_of - 86_400)
    for n, item in enumerate(sorted(ranker.state.item_index)[:30]):
        store.apply(
            {"event_id": f"x{n}", "event_type": "view", "user_id": "w", "item_id": item}
            | {"ts": ranker.state.as_of - n * 600}
        )
    pipeline.set_item_state(store.state(NOW))
    user = UserFeatures(tuple(retriever.history_items("u_000001")), 3, NOW.timestamp() - 60)
    result = pipeline.recommend(CONTEXT, 10, user_id="u_000001", now=NOW, user=user)

    hits = retriever.retrieve("u_000001", CONTEXT, 20, user.history)
    assert hits is not None
    cands = [(item, score, rank) for rank, (item, score) in enumerate(hits, start=1)]
    request = RequestFeatures("u_000001", "home_feed", "en-US", "ios", NOW, user.history)
    raw = ranker.raw_scores(request, cands, UserOverlay(store.state(NOW), 3, user.last))
    expected = [cands[i][0] for i in sorted(range(len(cands)), key=lambda i: (-raw[i], i))][:10]
    assert [i.item_id for i in result.items] == expected
