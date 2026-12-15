"""Hot reload: swap in newly published artifacts without a restart.

A background task polls the artifacts' identity on disk (the popularity file's
size and modification time, and each ``LATEST`` pointer). Once a change has held
for one whole interval, so that a publish of several artifacts is complete, a new
pipeline is built in a worker thread, checked, and swapped in with one
assignment; requests already running finish on the pipeline they started with.
A candidate that fails to load, lacks a component the serving pipeline has, or
fails the smoke test is rejected, and the current pipeline keeps serving.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ranker.common.artifacts import LATEST
from ranker.common.config import Settings
from ranker.common.logging import get_logger
from ranker.common.metrics import MODEL_LOADED_AT, RELOAD_DURATION, RELOADS
from ranker.common.schemas import RequestContext
from ranker.serving.pipeline import (
    REASON_PIPELINE_ERROR,
    REASON_RANKER_ERROR,
    REASON_RETRIEVAL_ERROR,
    RankingPipeline,
)

Signature = tuple[object, ...]
SMOKE_USERS = 20
SMOKE_K = 10
SMOKE_FAILURES = frozenset({REASON_RANKER_ERROR, REASON_RETRIEVAL_ERROR, REASON_PIPELINE_ERROR})


def _stat(path: Path) -> tuple[int, int] | None:
    """(modification time in ns, size) of ``path``; ``None`` if it cannot be read."""
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_mtime_ns, stat.st_size


def _pointer(root: Path) -> str | None:
    """The version named by ``root/LATEST``; ``None`` if absent."""
    try:
        return (root / LATEST).read_text(encoding="utf-8").strip()
    except OSError:
        return None


def artifact_signature(cfg: Settings) -> Signature:
    """What identifies the configured artifacts on disk."""
    return (
        _stat(cfg.popularity_path),
        _pointer(cfg.retrieval_dir),
        _pointer(cfg.als_dir),
        _pointer(cfg.ranker_dir),
        _pointer(cfg.als_ranker_dir),
    )


def versions(pipeline: RankingPipeline) -> dict[str, str | None]:
    """Version of each component a pipeline serves; ``None`` for one it lacks."""
    return {
        "popularity": pipeline.artifact_version if pipeline.ready else None,
        "retrieval": pipeline.retriever.version if pipeline.retriever else None,
        "ranker": pipeline.ranker.version if pipeline.ranker else None,
    }


def missing(current: RankingPipeline, candidate: RankingPipeline) -> list[str]:
    """Components ``current`` serves that ``candidate`` lacks."""
    have = versions(candidate)
    return [name for name, version in versions(current).items() if version and not have[name]]


def smoke_test(pipeline: RankingPipeline) -> str | None:
    """Rank a sample of known users (or one popularity request without retrieval); the
    first problem found, or ``None``."""
    context = RequestContext()
    now = datetime.now(UTC)
    retriever = pipeline.retriever
    users = retriever.users[:SMOKE_USERS] if retriever else [None]
    for user in users:
        result = pipeline.recommend(context, SMOKE_K, user_id=user, now=now)
        if result.fallback_reason in SMOKE_FAILURES:
            return f"user {user}: {result.fallback_reason}"
        if not result.items:
            return f"user {user}: no items"
    return None


class ModelReloader:
    """Polls the artifacts every ``interval_s`` and swaps in a checked new pipeline."""

    def __init__(
        self,
        cfg: Settings,
        build: Callable[[], RankingPipeline],
        current: Callable[[], RankingPipeline],
        swap: Callable[[RankingPipeline], None],
    ) -> None:
        """Build candidates with ``build``, compare with ``current()``, install with
        ``swap``; the artifacts on disk now are taken as the ones serving."""
        self._cfg = cfg
        self._build = build
        self._current = current
        self._swap = swap
        self._signature = artifact_signature(cfg)
        self._rejected: Signature | None = None
        self._pending: Signature | None = None
        self._task: asyncio.Task[None] | None = None
        self.loaded_at = time.time()
        self.checked_at: float | None = None
        self.last_result: str | None = None
        self.last_error: str | None = None
        self.last_duration_s: float | None = None
        MODEL_LOADED_AT.set(self.loaded_at)

    def start(self) -> None:
        """Start polling in the background."""
        self._task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        """Check forever; cancelled at shutdown."""
        while True:
            await asyncio.sleep(self._cfg.reload_interval_s)
            await self.check()

    async def check(self) -> str:
        """Reload if the artifacts changed since the last load or rejection and the change
        was already seen by the previous check. Returns ``idle``, ``pending``,
        ``unchanged``, ``swapped``, ``rejected`` or ``failed``."""
        self.checked_at = time.time()
        signature = await asyncio.to_thread(artifact_signature, self._cfg)
        if signature in (self._signature, self._rejected):
            self._pending = None
            return "idle"
        if signature != self._pending:
            self._pending = signature
            return "pending"
        started = time.perf_counter()
        current = self._current()
        try:
            candidate = await asyncio.to_thread(self._build)
            problem = await asyncio.to_thread(self._problem, current, candidate)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            return self._finish("failed", signature, started, repr(exc))
        if problem is not None:
            return self._finish("rejected", signature, started, problem)
        if versions(candidate) == versions(current):
            return self._finish("unchanged", signature, started, None)
        self._swap(candidate)
        self.loaded_at = time.time()
        MODEL_LOADED_AT.set(self.loaded_at)
        get_logger().info(
            "models reloaded",
            extra={"fields": {"from": versions(current), "to": versions(candidate)}},
        )
        return self._finish("swapped", signature, started, None)

    @staticmethod
    def _problem(current: RankingPipeline, candidate: RankingPipeline) -> str | None:
        """Why ``candidate`` must not replace ``current``; ``None`` if it may."""
        lacking = missing(current, candidate)
        if lacking:
            return f"candidate lacks {', '.join(lacking)}"
        return smoke_test(candidate)

    def _finish(self, result: str, signature: Signature, started: float, error: str | None) -> str:
        """Record the outcome of an attempt on ``signature``."""
        self.last_duration_s = time.perf_counter() - started
        self.last_result, self.last_error = result, error
        RELOADS.labels(result).inc()
        RELOAD_DURATION.set(self.last_duration_s)
        if result in ("rejected", "failed"):
            self._rejected = signature
            get_logger().error(
                "model reload refused; keeping the serving models",
                extra={"fields": {"result": result, "error": error}},
            )
        else:
            self._signature, self._rejected = signature, None
        return result

    def info(self) -> dict[str, Any]:
        """Settings and the last attempt, for ``/v1/model``."""
        return {
            "interval_s": self._cfg.reload_interval_s,
            "loaded_at": self.loaded_at,
            "checked_at": self.checked_at,
            "last_result": self.last_result,
            "last_error": self.last_error,
            "last_duration_s": self.last_duration_s,
        }

    async def close(self) -> None:
        """Stop polling."""
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
