"""Serving canaries: a pipeline for each combination of candidate arms a user can be in.

``CanaryController`` reads the spec (``ranker.common.canary``) at ``canary_path`` at
start-up and then on every check. A changed spec is acted on once it has held for one
whole interval, like a publish: a pipeline is built for every combination of candidate
experiments, at most one per layer, with their pinned versions and parameters, in a
worker thread; each is checked like a reload candidate, and all are installed together.
A removed spec stops every experiment. A malformed spec, or any pipeline that fails
its checks, also stops them, so every user is served by the control pipeline.

When an experiment leaves the spec because it was promoted (the ``LATEST`` pointers
already name its versions), the running experiments keep serving until hot reload
has swapped the control pipeline to those versions, so its candidate users never fall
back to the old models in between. An experiment whose pinned versions the control
pipeline already serves, with no parameters, no longer assigns arms.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ranker.common.canary import CANDIDATE, CanaryError, CanarySpec, Experiments, read_spec
from ranker.common.logging import get_logger
from ranker.common.metrics import CANARY_CHANGES, CANARY_INFO
from ranker.serving.pipeline import RankingPipeline
from ranker.serving.reload import artifact_identity, missing, smoke_test, versions

# Checks a promotion may wait for hot reload before the experiments stop anyway.
PROMOTION_CHECKS = 10
COMPONENT = {
    "retrieval": "retrieval",
    "als": "retrieval",
    "ranker": "ranker",
    "ranker_als": "ranker",
}

Variant = tuple[str, ...]
Build = Callable[[Mapping[str, str], Mapping[str, float], dict[Any, Any]], RankingPipeline]


def served_by(control: RankingPipeline, experiment: CanarySpec) -> bool:
    """True if ``experiment`` sets no parameters and ``control`` serves all its versions."""
    if experiment.params:
        return False
    have = artifact_identity(control)
    return all(have.get(kind) == version for kind, version in experiment.versions.items())


@dataclass
class Canary:
    """Running experiments and the pipeline for each combination of candidate arms."""

    experiments: Experiments
    pipelines: dict[Variant, RankingPipeline]
    started_at: float = field(default_factory=time.time)

    def route(
        self, user_id: str, control: RankingPipeline
    ) -> tuple[RankingPipeline, Variant, dict[str, str]]:
        """The pipeline that serves ``user_id``, its variant and the user's arms."""
        arms = self.experiments.assign(user_id)
        for experiment in self.experiments.items:
            if experiment.name in arms and served_by(control, experiment):
                del arms[experiment.name]
        variant = tuple(e.name for e in self.experiments.items if arms.get(e.name) == CANDIDATE)
        if not variant:
            return control, variant, arms
        return self.pipelines.get(variant, control), variant, arms

    def info(self) -> dict[str, Any]:
        """The experiments and each variant's versions, for ``/v1/model``."""
        return {
            **self.experiments.to_json(),
            "started_at": self.started_at,
            "variants": {
                "+".join(variant): {
                    "model_version": pipeline.model_version,
                    "components": versions(pipeline),
                }
                for variant, pipeline in self.pipelines.items()
            },
        }


def candidate_problem(
    control: RankingPipeline,
    candidate: RankingPipeline,
    pins: Mapping[str, str],
    sets_params: bool,
) -> str | None:
    """Why ``candidate`` must not serve an arm beside ``control``; ``None`` if it may."""
    lacking = missing(control, candidate)
    if lacking:
        return f"candidate lacks {', '.join(lacking)}"
    served = artifact_identity(candidate)
    unserved = [
        f"{kind} {version}" for kind, version in pins.items() if served.get(kind) != version
    ]
    if unserved:
        return f"candidate does not serve pinned {', '.join(unserved)}"
    if not sets_params and artifact_identity(candidate) == artifact_identity(control):
        return "candidate serves the same versions as control"
    return smoke_test(candidate)


def _read(path: Path) -> str | None:
    """The spec file's text; ``None`` if it cannot be read."""
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


class CanaryController:
    """Starts, updates and stops the experiments as the spec file changes."""

    def __init__(
        self,
        path: Path,
        build: Build,
        control: Callable[[], RankingPipeline],
        install: Callable[[Canary | None], None],
        *,
        interval_s: float,
        promoted: Callable[[CanarySpec], bool] = lambda spec: False,
    ) -> None:
        """Watch ``path`` every ``interval_s`` seconds (0: only at start-up), build each
        variant with ``build(pins, params, cache)`` (``cache`` shares loaded artifacts
        across one spec's variants), check them against ``control()`` and serve them
        through ``install``; ``promoted(experiment)`` tells whether the ``LATEST`` pointers
        name the experiment's versions."""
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
            try:
                await self.check()
            except Exception as exc:  # pylint: disable=broad-exception-caught
                self.last_result, self.last_error = "failed", repr(exc)
                CANARY_CHANGES.labels("failed").inc()
                get_logger().exception("canary check failed")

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
        result = await asyncio.to_thread(self._act, raw)
        if result == "failed":
            self._pending = (raw,)
        return result

    def _act(self, raw: str | None) -> str:
        """Start, update or stop the experiments for the spec text ``raw``."""
        error: str | None = None
        spec: Experiments | None = None
        try:
            spec = read_spec(self._path) if raw is not None else None
        except CanaryError as exc:
            error = str(exc)
        if self._promoting(spec):
            return "promoting"
        self._promotion_checks = 0
        if error is not None:
            self._acted = raw
            return self._stop("rejected", error)
        if spec is None:
            self._acted = raw
            return self._stop("stopped", None) if self.canary else "idle"
        result = self._start(spec)
        if result != "failed":
            self._acted = raw
        return result

    def _start(self, spec: Experiments) -> str:
        """Build, check and serve a pipeline for every variant of ``spec``."""
        pipelines: dict[Variant, RankingPipeline] = {}
        cache: dict[Any, Any] = {}
        control = self._control()
        for variant in spec.variants():
            if not variant:
                continue
            pins, params = spec.overrides(variant)
            try:
                candidate = self._build(pins, params, cache)
                problem = candidate_problem(control, candidate, pins, bool(params))
            except Exception as exc:  # pylint: disable=broad-exception-caught
                return self._stop("failed", f"{'+'.join(variant)}: {exc!r}")
            if problem is not None:
                return self._stop("rejected", f"{'+'.join(variant)}: {problem}")
            pipelines[variant] = candidate
        result = "updated" if self.canary else "started"
        self.canary = Canary(spec, pipelines)
        self._record(result, None)
        get_logger().info(
            "canary changed", extra={"fields": {"result": result, **self.canary.info()}}
        )
        return result

    def _promoting(self, spec: Experiments | None) -> bool:
        """True while an experiment that ``spec`` drops was promoted and waits for hot
        reload to serve its versions, for at most ``PROMOTION_CHECKS`` checks."""
        if self.canary is None:
            return False
        control = self._control()
        waiting = [
            e
            for e in self.canary.experiments.items
            if (spec is None or spec.get(e.name) is None)
            and not e.params
            and self._promoted(e)
            and not served_by(control, e)
        ]
        if not waiting:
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
            for experiment in self.canary.experiments.items:
                for kind, version in experiment.versions.items():
                    CANARY_INFO.labels(experiment.name, kind, version).set(experiment.share)
                for param, value in experiment.params.items():
                    CANARY_INFO.labels(experiment.name, f"param:{param}", f"{value:g}").set(
                        experiment.share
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
