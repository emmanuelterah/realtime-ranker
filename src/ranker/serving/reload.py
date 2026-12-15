"""Hot reload: swap in newly published artifacts without a restart.

A background task polls the artifacts' identity on disk (the popularity file's
size and modification time, and each ``LATEST`` pointer). Once a change has held
for one whole interval, so that a publish of several artifacts is complete, a new
pipeline is built in a worker thread, checked, and swapped in with one
assignment; requests already running finish on the pipeline they started with.
A candidate that fails to load, lacks a component the serving pipeline has, or
fails the smoke test is rejected, and the current pipeline keeps serving. With
shadow criteria, a candidate that passes these checks first ranks live requests
in a ``ShadowTrial`` and is swapped in only if the trial passes.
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
from ranker.serving.pipeline import ERROR_REASONS, RankingPipeline
from ranker.serving.shadow import ShadowCriteria, ShadowTrial

Signature = tuple[object, ...]
SMOKE_USERS = 20
SMOKE_K = 10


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
        if result.fallback_reason in ERROR_REASONS:
            return f"user {user}: {result.fallback_reason}"
        if not result.items:
            return f"user {user}: no items"
    return None


class ModelReloader:
    """Polls the artifacts every ``interval_s`` and swaps in a checked new pipeline, after a
    shadow trial if ``shadow`` criteria are given."""

    def __init__(
        self,
        cfg: Settings,
        build: Callable[[], RankingPipeline],
        current: Callable[[], RankingPipeline],
        swap: Callable[[RankingPipeline], None],
        shadow: ShadowCriteria | None = None,
    ) -> None:
        """Build candidates with ``build``, compare with ``current()``, install with
        ``swap``; the artifacts on disk now are taken as the ones serving."""
        self._cfg = cfg
        self._criteria = shadow
        self.trial: ShadowTrial | None = None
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
        was already seen by the previous check; conclude a running shadow trial. Returns
        ``idle``, ``pending``, ``unchanged``, ``shadowing``, ``swapped``, ``rejected`` or
        ``failed``."""
        self.checked_at = time.time()
        signature = await asyncio.to_thread(artifact_signature, self._cfg)
        if self.trial is not None:
            if signature == self.trial.signature:
                return self._conclude(self.trial)
            get_logger().info(
                "shadow trial superseded by a newer publish",
                extra={"fields": {"candidate": self.trial.candidate.model_version}},
            )
            self.trial = None
        if signature in (self._signature, self._rejected):
            self._pending = None
            return "idle"
        if signature != self._pending:
            self._pending = signature
            return "pending"
        return await self._attempt(signature)

    async def _attempt(self, signature: Signature) -> str:
        """Build, check and swap in (or start a shadow trial for) the artifacts published as
        ``signature``."""
        started = time.perf_counter()
        current = self._current()
        try:
            candidate = await asyncio.to_thread(self._build)
            problem = await asyncio.to_thread(self._problem, current, candidate)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            return self._finish("failed", signature, time.perf_counter() - started, repr(exc))
        duration = time.perf_counter() - started
        if problem is not None:
            return self._finish("rejected", signature, duration, problem)
        if versions(candidate) == versions(current):
            return self._finish("unchanged", signature, duration, None)
        if self._criteria is not None:
            self.trial = ShadowTrial(candidate, signature, self._criteria, duration)
            get_logger().info(
                "shadow trial started",
                extra={"fields": {"from": versions(current), "to": versions(candidate)}},
            )
            return self._finish("shadowing", signature, duration, None)
        self._install(current, candidate)
        return self._finish("swapped", signature, duration, None)

    def _conclude(self, trial: ShadowTrial) -> str:
        """Swap in or reject the trial's candidate once it has a verdict."""
        verdict = trial.verdict()
        if verdict is None:
            return "shadowing"
        self.trial = None
        if not verdict.passed:
            return self._finish("rejected", trial.signature, trial.load_s, verdict.reason)
        get_logger().info("shadow trial passed", extra={"fields": {"result": verdict.reason}})
        self._install(self._current(), trial.candidate)
        return self._finish("swapped", trial.signature, trial.load_s, None)

    def _install(self, current: RankingPipeline, candidate: RankingPipeline) -> None:
        """Swap ``candidate`` in for ``current``."""
        self._swap(candidate)
        self.loaded_at = time.time()
        MODEL_LOADED_AT.set(self.loaded_at)
        get_logger().info(
            "models reloaded",
            extra={"fields": {"from": versions(current), "to": versions(candidate)}},
        )

    @staticmethod
    def _problem(current: RankingPipeline, candidate: RankingPipeline) -> str | None:
        """Why ``candidate`` must not replace ``current``; ``None`` if it may."""
        lacking = missing(current, candidate)
        if lacking:
            return f"candidate lacks {', '.join(lacking)}"
        return smoke_test(candidate)

    def _finish(self, result: str, signature: Signature, duration: float, error: str | None) -> str:
        """Record the outcome of an attempt on ``signature`` whose candidate took
        ``duration`` seconds to load and check."""
        self.last_duration_s = duration
        self.last_result, self.last_error = result, error
        RELOADS.labels(result).inc()
        RELOAD_DURATION.set(duration)
        if result == "shadowing":
            self._pending = None
        elif result in ("rejected", "failed"):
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
            "shadow": self.trial.summary() if self.trial else None,
        }

    async def close(self) -> None:
        """Stop polling."""
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
