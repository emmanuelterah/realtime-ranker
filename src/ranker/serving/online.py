"""Online features in serving: a user read per request and a periodic read of item aggregates."""

from __future__ import annotations

import asyncio
import contextlib
import time
from datetime import UTC, datetime
from typing import Any

from ranker.common.breaker import CircuitBreaker
from ranker.common.config import Settings
from ranker.common.logging import get_logger
from ranker.common.metrics import (
    FEATURE_ERRORS,
    FEATURE_NEWEST_EVENT,
    FEATURE_REFRESHED,
    FEATURE_STATE_AGE,
    FEATURE_WRITER_HEARTBEAT,
)
from ranker.online.redis_store import RedisFeatureStore, connect
from ranker.online.store import UserFeatures
from ranker.serving.pipeline import RankingPipeline

REFRESH_TIMEOUT_S = 10.0


class OnlineFeatures:
    """Reads the online store for the pipeline. Every failure falls back to artifact features."""

    def __init__(
        self, store: RedisFeatureStore, pipeline: RankingPipeline, refresh_s: float
    ) -> None:
        """Refresh ``pipeline``'s item aggregates from ``store`` every ``refresh_s`` seconds."""
        self.store = store
        self._pipeline = pipeline
        self._followers: list[RankingPipeline] = []
        self._refresh_s = refresh_s
        self._task: asyncio.Task[None] | None = None
        self.refreshed_at: float | None = None
        self.newest_event: float | None = None
        self.writer_heartbeat: float | None = None

    async def start(self) -> None:
        """Load item aggregates once, then keep refreshing them in the background."""
        await self.refresh()
        self._task = asyncio.create_task(self._loop())

    async def refresh(self) -> bool:
        """Replace the pipeline's item aggregates, the newest event time and the writer
        heartbeat with a fresh read; ``False`` on failure."""
        try:
            now = datetime.now(UTC)
            state = await asyncio.wait_for(self.store.state(now), timeout=REFRESH_TIMEOUT_S)
            newest, beat = await asyncio.wait_for(self.store.freshness(), timeout=REFRESH_TIMEOUT_S)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            FEATURE_ERRORS.labels("state", type(exc).__name__).inc()
            get_logger().warning(
                "item feature refresh failed; keeping current item features",
                extra={"fields": {"error": repr(exc)}},
            )
            return False
        self._pipeline.set_item_state(state)
        for follower in self._followers:
            follower.set_item_state(state)
        self.refreshed_at = time.time()
        FEATURE_STATE_AGE.set(0.0)
        FEATURE_REFRESHED.set(self.refreshed_at)
        if newest is not None:
            self.newest_event = newest
            FEATURE_NEWEST_EVENT.set(newest)
        if beat is not None:
            self.writer_heartbeat = beat
            FEATURE_WRITER_HEARTBEAT.set(beat)
        return True

    async def _loop(self) -> None:
        """Refresh forever; cancelled at shutdown."""
        while True:
            await asyncio.sleep(self._refresh_s)
            await self.refresh()
            if self.refreshed_at is not None:
                FEATURE_STATE_AGE.set(time.time() - self.refreshed_at)

    def attach(self, pipeline: RankingPipeline) -> None:
        """Refresh ``pipeline`` from now on, handing it the current item aggregates."""
        if self._pipeline.item_state is not None:
            pipeline.set_item_state(self._pipeline.item_state)
        self._pipeline = pipeline

    def follow(self, pipelines: list[RankingPipeline]) -> None:
        """Also refresh ``pipelines`` (an experiment's), handing them the current item
        aggregates; an empty list stops."""
        if self._pipeline.item_state is not None:
            for pipeline in pipelines:
                pipeline.set_item_state(self._pipeline.item_state)
        self._followers = list(pipelines)

    async def user(self, user_id: str) -> UserFeatures | None:
        """The user's online features; ``None`` if absent or unavailable."""
        return await self.store.user(user_id)

    def info(self) -> dict[str, Any]:
        """Store reference and refresh status for ``/v1/model``."""
        state = self._pipeline.item_state
        return {
            "backend": "redis",
            "ref": self.store.ref,
            "items": len(state.item_index) if state else 0,
            "refreshed_at": self.refreshed_at,
            "newest_event": self.newest_event,
            "writer_heartbeat": self.writer_heartbeat,
            "breaker": str(self.store.breaker.state),
        }

    async def close(self) -> None:
        """Stop refreshing and close the connection."""
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        with contextlib.suppress(Exception):
            await self.store.close()


def build_online_features(cfg: Settings, pipeline: RankingPipeline) -> OnlineFeatures | None:
    """Online features if a store URL is set and retrieval is loaded; ``None`` otherwise."""
    if not cfg.features_redis_url or pipeline.retriever is None:
        return None
    client = connect(cfg.features_redis_url, cluster=cfg.features_redis_cluster)
    store = RedisFeatureStore(
        client,
        prefix=cfg.features_prefix,
        history_len=cfg.retrieval_history_len,
        timeout_s=cfg.features_timeout_ms / 1000,
        breaker=CircuitBreaker(cfg.breaker_failure_threshold, cfg.breaker_reset_s, name="features"),
    )
    return OnlineFeatures(store, pipeline, cfg.features_refresh_s)
