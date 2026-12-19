"""Probation after a swap: compare the new models' live requests with the old models' and
roll back on a breach.

Every freshly ranked request (cache hits are left out, so both sides are comparable)
is recorded with its model version, fallback reason and latency. The last
``baseline_requests`` of the serving version form the baseline at a swap; the new
version's requests are then judged against it until ``probation_s`` has passed.

Handler latency starts when a request reaches the application, so it misses the
time requests wait for an overloaded event loop. ``LoopLag`` measures that wait,
and probation compares it before and after the swap too.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from ranker.common.metrics import LOOP_LAG
from ranker.serving.pipeline import DEGRADED_REASONS, ERROR_REASONS, RankingPipeline
from ranker.serving.shadow import Signature, Verdict, quantile


@dataclass(frozen=True)
class GuardCriteria:
    """How long probation lasts and the guardrails the new models must stay within."""

    probation_s: float = 300.0
    min_requests: int = 500
    max_error_rate: float = 0.01
    max_degraded_increase: float = 0.05
    max_p99_ratio: float = 2.0
    min_p99_ms: float = 50.0
    min_lag_ms: float = 100.0
    lag_after_s: float = 5.0
    baseline_requests: int = 2000

    def __post_init__(self) -> None:
        """Reject guardrails that could never judge anything."""
        if self.probation_s <= 0 or self.min_requests < 1 or self.baseline_requests < 1:
            raise ValueError("probation_s, min_requests and baseline_requests must be positive")


def _tidy(value: float) -> float | None:
    """``value`` rounded to 4 places, or ``None`` for NaN."""
    return None if math.isnan(value) else round(value, 4)


@dataclass
class RequestStats:
    """Fallback reasons and latencies of a set of requests."""

    reasons: list[str | None] = field(default_factory=list)
    latencies_ms: list[float] = field(default_factory=list)

    @property
    def count(self) -> int:
        """Requests recorded."""
        return len(self.latencies_ms)

    def add(self, reason: str | None, latency_ms: float) -> None:
        """Record one request."""
        self.reasons.append(reason)
        self.latencies_ms.append(latency_ms)

    def rate(self, reasons: frozenset[str]) -> float:
        """Share of requests whose fallback reason is in ``reasons``; NaN if empty."""
        if not self.count:
            return math.nan
        return sum(1 for r in self.reasons if r in reasons) / self.count

    def p99(self) -> float:
        """p99 latency in ms; NaN if empty."""
        return quantile(self.latencies_ms, 0.99)

    def summary(self) -> dict[str, Any]:
        """Count, error and degraded rates, and p99, rounded."""
        return {
            "requests": self.count,
            "error_rate": _tidy(self.rate(ERROR_REASONS)),
            "degraded_rate": _tidy(self.rate(DEGRADED_REASONS)),
            "p99_ms": _tidy(self.p99()),
        }


class RecentRequests:
    """The last ``size`` freshly ranked requests, with their model versions."""

    def __init__(self, size: int) -> None:
        """Keep ``size`` requests."""
        self._items: deque[tuple[str, str | None, float]] = deque(maxlen=size)

    def add(self, version: str, reason: str | None, latency_ms: float) -> None:
        """Record one request served by ``version``."""
        self._items.append((version, reason, latency_ms))

    def of(self, version: str) -> RequestStats:
        """Stats of the recorded requests served by ``version``."""
        stats = RequestStats()
        for v, reason, latency in self._items:
            if v == version:
                stats.add(reason, latency)
        return stats


class LoopLag:
    """Samples how late the event loop wakes from a short sleep, the wait a newly arrived
    request has before it is handled."""

    def __init__(self, interval_s: float = 0.05, size: int = 6000) -> None:
        """Sleep ``interval_s`` between samples and keep the last ``size``."""
        self.interval_s = interval_s
        self.samples: deque[tuple[float, float]] = deque(maxlen=size)

    def record(self, at: float, lag_ms: float) -> None:
        """Keep one sample: wall time ``at`` and how late the loop woke."""
        self.samples.append((at, lag_ms))
        LOOP_LAG.observe(lag_ms / 1000)

    async def run(self) -> None:
        """Sample forever; cancelled at shutdown."""
        while True:
            started = time.perf_counter()
            await asyncio.sleep(self.interval_s)
            late = time.perf_counter() - started - self.interval_s
            self.record(time.time(), max(0.0, late) * 1000)

    def since(self, at: float) -> list[float]:
        """Lags of the samples taken at or after wall time ``at``."""
        return [lag for t, lag in self.samples if t >= at]

    def before(self, at: float, count: int) -> list[float]:
        """Lags of the last ``count`` samples taken before wall time ``at``."""
        return [lag for t, lag in self.samples if t < at][-count:]


class Probation:
    """The models just swapped in, on watch, with the ones they replaced kept to roll back to."""

    def __init__(
        self,
        previous: RankingPipeline,
        previous_signature: Signature,
        candidate: RankingPipeline,
        signature: Signature,
        baseline: RequestStats,
        criteria: GuardCriteria,
        *,
        lag: LoopLag | None = None,
    ) -> None:
        """Watch ``candidate`` (published as ``signature``) against ``baseline``, the
        recent requests of ``previous``, and loop lag against its samples before the swap."""
        self.previous = previous
        self.previous_signature = previous_signature
        self.candidate = candidate
        self.signature = signature
        self.baseline = baseline
        self.criteria = criteria
        self.started_at = time.time()
        self.stats = RequestStats()
        self.lag = lag
        self.lag_baseline = lag.before(self.started_at, len(lag.samples)) if lag else []

    def observe(self, version: str, reason: str | None, latency_ms: float) -> None:
        """Record a freshly ranked request if the candidate served it."""
        if version == self.candidate.model_version:
            self.stats.add(reason, latency_ms)

    def lag_breach(self) -> str | None:
        """The loop-lag guardrail, if the lag since the swap is outside it."""
        lags = self.lag.since(self.started_at) if self.lag else []
        if not lags:
            return None
        c = self.criteria
        lag, base_lag = quantile(lags, 0.99), quantile(self.lag_baseline, 0.99)
        limit = max(c.min_lag_ms, 0.0 if math.isnan(base_lag) else c.max_p99_ratio * base_lag)
        return f"loop lag p99 {lag:.1f} ms > {limit:.1f} ms" if lag > limit else None

    def breaches(self) -> list[str]:
        """Guardrails the candidate's requests and the loop lag so far are outside."""
        c, s, b = self.criteria, self.stats, self.baseline
        found = []
        errors = s.rate(ERROR_REASONS)
        if errors > c.max_error_rate:
            found.append(f"error rate {errors:.4f} > {c.max_error_rate}")
        degraded, before = s.rate(DEGRADED_REASONS), b.rate(DEGRADED_REASONS)
        allowed = (0.0 if math.isnan(before) else before) + c.max_degraded_increase
        if degraded > allowed:
            found.append(f"degraded rate {degraded:.4f} > {allowed:.4f}")
        p99, base_p99 = s.p99(), b.p99()
        limit = max(c.min_p99_ms, 0.0 if math.isnan(base_p99) else c.max_p99_ratio * base_p99)
        if p99 > limit:
            found.append(f"p99 {p99:.1f} ms > {limit:.1f} ms")
        lag = self.lag_breach()
        return [*found, lag] if lag else found

    def verdict(self, now: float | None = None) -> Verdict | None:
        """Fail on loop lag from ``lag_after_s`` on, and on any guardrail once
        ``min_requests`` are in; pass once ``probation_s`` has passed; ``None`` meanwhile.

        Lag does not wait for ``min_requests``: an overloaded worker completes few
        requests, which would delay the rollback that relieves it.
        """
        c = self.criteria
        elapsed = (now if now is not None else time.time()) - self.started_at
        if self.stats.count >= c.min_requests:
            found = self.breaches()
            if found:
                return Verdict(False, "; ".join(found))
        elif elapsed >= c.lag_after_s:
            lag = self.lag_breach()
            if lag:
                return Verdict(False, lag)
        if elapsed < c.probation_s:
            return None
        if self.stats.count < c.min_requests:
            return Verdict(
                True, f"probation ended with {self.stats.count} requests, too few to judge"
            )
        return Verdict(True, f"within guardrails over {self.stats.count} requests")

    def summary(self) -> dict[str, Any]:
        """The candidate, the baseline and the candidate's requests so far."""
        lags = self.lag.since(self.started_at) if self.lag else []
        return {
            "candidate": self.candidate.model_version,
            "previous": self.previous.model_version,
            "started_at": self.started_at,
            "baseline": {
                **self.baseline.summary(),
                "loop_lag_p99_ms": _tidy(quantile(self.lag_baseline, 0.99)),
            },
            "current": {**self.stats.summary(), "loop_lag_p99_ms": _tidy(quantile(lags, 0.99))},
        }
