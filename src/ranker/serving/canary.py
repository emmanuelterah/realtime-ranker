"""Serving a canary: a second pipeline for the users a canary spec assigns to it.

``CanaryController`` reads the spec at ``canary_path`` at start-up and then on every
check. A changed spec is acted on once it has held for one whole interval, like a
publish: the candidate pipeline is built with the spec's pinned versions in a worker
thread, checked like a reload candidate, and installed; a removed spec stops the canary.
A malformed spec or a candidate that fails its checks also stops it, so every user is
served by the control pipeline. When the spec is removed by a promotion (the ``LATEST``
pointers already name its versions), the canary keeps serving until hot reload has
swapped the control pipeline to those versions, so candidate users never fall back to
the old models in between.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ranker.common.canary import CanaryError, CanarySpec, read_spec
from ranker.common.logging import get_logger
from ranker.common.metrics import CANARY_CHANGES, CANARY_INFO
from ranker.serving.pipeline import RankingPipeline
from ranker.serving.reload import missing, smoke_test, versions

# Checks a promotion may wait for hot reload before the canary stops anyway.
PROMOTION_CHECKS = 10


@dataclass
class Canary:
    """A running experiment and the pipeline that serves its candidate arm."""

    spec: CanarySpec
    pipeline: RankingPipeline
    started_at: float = field(default_factory=time.time)

    def arm(self, user_id: str) -> str:
        """The arm ``user_id`` is in."""
        return self.spec.arm(user_id)

    def info(self) -> dict[str, Any]:
        """The experiment and the candidate's versions, for ``/v1/model``."""
        return {
            **self.spec.to_json(),
            "started_at": self.started_at,
            "model_version": self.pipeline.model_version,
            "components": versions(self.pipeline),
        }


def candidate_problem(control: RankingPipeline, candidate: RankingPipeline) -> str | None:
    """Why ``candidate`` must not serve a canary arm beside ``control``; ``None`` if it may."""
    lacking = missing(control, candidate)
    if lacking:
        return f"candidate lacks {', '.join(lacking)}"
    if versions(candidate) == versions(control):
        return "candidate serves the same versions as control"
    return smoke_test(candidate)


def _read(path: Path) -> str | None:
    """The spec file's text; ``None`` if it cannot be read."""
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


class CanaryController:
    """Starts, updates and stops the canary as the spec file changes."""

    def __init__(
        self,
        path: Path,
        build: Callable[[Mapping[str, str]], RankingPipeline],
        control: Callable[[], RankingPipeline],
        install: Callable[[Canary | None], None],
        *,
        interval_s: float,
        promoted: Callable[[CanarySpec], bool] = lambda spec: False,
    ) -> None:
        """Watch ``path`` every ``interval_s`` seconds (0: only at start-up), build candidates
        with ``build(pins)``, check them against ``control()`` and serve them through
        ``install``; ``promoted(spec)`` tells whether the ``LATEST`` pointers name the spec's
        versions."""
        self._path = path
        self._build = build
        self._control = control
        self._install = install
        self._interval_s = interval_s
        self._promoted = promoted
        self._promotion_checks = 0
        self._acted: str | None = None
        # The spec text seen by the last check, wrapped so that "no file" can be pending.
        self._pending: tuple[str | None] | None = None
        self._task: asyncio.Task[None] | None = None
        self.canary: Canary | None = None
        self.last_result: str | None = None
        self.last_error: str | None = None

    def load_now(self) -> str:
        """Act on the spec on disk now, without waiting for it to settle."""
        raw = _read(self._path)
        return self._act(raw)

    def start(self) -> None:
        """Check the spec in the background, unless the interval is 0."""
        if self._interval_s > 0:
            self._task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        """Check forever; cancelled at shutdown."""
        while True:
            await asyncio.sleep(self._interval_s)
            await self.check()

    async def check(self) -> str:
        """Act on a spec change seen by the previous check too. Returns ``idle``,
        ``pending`` or the result of acting."""
        raw = await asyncio.to_thread(_read, self._path)
        if raw == self._acted:
            self._pending = None
            return "idle"
        if (raw,) != self._pending:
            self._pending = (raw,)
            return "pending"
        self._pending = None
        return await asyncio.to_thread(self._act, raw)

    def _act(self, raw: str | None) -> str:
        """Start, update or stop the canary for the spec text ``raw``."""
        if raw is None and self._promoting():
            return "promoting"
        self._promotion_checks = 0
        self._acted = raw
        try:
            spec = read_spec(self._path) if raw is not None else None
        except CanaryError as exc:
            return self._stop("rejected", str(exc))
        if spec is None:
            return self._stop("stopped", None) if self.canary else "idle"
        return self._start(spec)

    def _start(self, spec: CanarySpec) -> str:
        """Build, check and serve the candidate ``spec`` pins."""
        try:
            candidate = self._build(spec.versions)
            problem = candidate_problem(self._control(), candidate)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            return self._stop("failed", repr(exc))
        if problem is not None:
            return self._stop("rejected", problem)
        result = "updated" if self.canary else "started"
        self.canary = Canary(spec, candidate)
        self._record(result, None)
        get_logger().info(
            "canary changed", extra={"fields": {"result": result, **self.canary.info()}}
        )
        return result

    def _promoting(self) -> bool:
        """True while a promotion of the running canary waits for hot reload, for at most
        ``PROMOTION_CHECKS`` checks."""
        canary = self.canary
        if canary is None or not self._promoted(canary.spec):
            return False
        if versions(self._control()) == versions(canary.pipeline):
            return False
        self._promotion_checks += 1
        return self._promotion_checks <= PROMOTION_CHECKS

    def _stop(self, result: str, error: str | None) -> str:
        """Serve every user from control, recording why."""
        self.canary = None
        self._record(result, error)
        log = get_logger().error if error else get_logger().info
        log("canary changed", extra={"fields": {"result": result, "error": error}})
        return result

    def _record(self, result: str, error: str | None) -> None:
        """Install the current canary and update the metrics."""
        self._install(self.canary)
        self.last_result, self.last_error = result, error
        CANARY_CHANGES.labels(result).inc()
        CANARY_INFO.clear()
        if self.canary is not None:
            for component, version in versions(self.canary.pipeline).items():
                if version is not None:
                    CANARY_INFO.labels(self.canary.spec.name, component, version).set(
                        self.canary.spec.share
                    )

    def info(self) -> dict[str, Any]:
        """The running canary and the last change, for ``/v1/model``."""
        return {
            "path": str(self._path),
            "running": self.canary.info() if self.canary else None,
            "last_result": self.last_result,
            "last_error": self.last_error,
        }

    async def close(self) -> None:
        """Stop checking."""
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
