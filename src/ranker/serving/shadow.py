"""Shadow scoring: rank sampled live requests with a candidate pipeline before it serves.

The served response is never affected. After each sampled response is sent, the
candidate ranks the same request; the trial records how much the two top-k
lists overlap, both lists' scores, whether the candidate hit an error, and how
long it took. Once enough requests are in, the trial passes or fails on
``ShadowCriteria``.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Any

import numpy as np

from ranker.common.metrics import SHADOW_OVERLAP, SHADOW_REQUESTS
from ranker.common.schemas import RequestContext
from ranker.online.store import UserFeatures
from ranker.ranking.drift import fit_binning, psi
from ranker.serving.pipeline import ERROR_REASONS, RankingPipeline, RecommendResult

Signature = tuple[object, ...]


@dataclass(frozen=True)
class ShadowCriteria:
    """How many requests a trial needs and what the candidate must achieve on them."""

    requests: int
    sample_every: int = 1
    min_overlap: float = 0.5
    max_score_psi: float = 0.25
    max_error_rate: float = 0.0
    max_p99_ms: float = 50.0
    timeout_s: float = 3600.0

    def __post_init__(self) -> None:
        """Reject a trial that could never finish."""
        if self.requests < 1 or self.sample_every < 1 or self.timeout_s <= 0:
            raise ValueError("shadow requests, sample_every and timeout_s must be positive")


@dataclass(frozen=True)
class Verdict:
    """Whether the candidate passed, and why."""

    passed: bool
    reason: str


def quantile(values: list[float], q: float) -> float:
    """The ``q`` quantile of ``values`` (nearest rank); NaN for an empty list."""
    if not values:
        return math.nan
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, math.ceil(q * len(ordered)) - 1)]


class ShadowTrial:
    """A candidate pipeline ranking a sample of live requests next to the serving one."""

    def __init__(
        self,
        candidate: RankingPipeline,
        signature: Signature,
        criteria: ShadowCriteria,
        load_s: float,
    ) -> None:
        """Trial ``candidate`` (published as ``signature``, loaded in ``load_s`` seconds)."""
        self.candidate = candidate
        self.signature = signature
        self.criteria = criteria
        self.load_s = load_s
        self.started_at = time.time()
        self.overlaps: list[float] = []
        self.latencies_ms: list[float] = []
        self.served_scores: list[float] = []
        self.shadow_scores: list[float] = []
        self.errors = 0
        self._offered = 0
        self._taken = 0

    @property
    def requests(self) -> int:
        """Requests the candidate has ranked."""
        return len(self.latencies_ms)

    def wants(self) -> bool:
        """True for one offered request in ``sample_every`` until ``requests`` are taken."""
        if self._taken >= self.criteria.requests:
            return False
        self._offered += 1
        if self._offered % self.criteria.sample_every:
            return False
        self._taken += 1
        return True

    def observe(
        self,
        context: RequestContext,
        k: int,
        exclude: list[str],
        user_id: str | None,
        user: UserFeatures | None,
        served: RecommendResult,
    ) -> None:
        """Rank one request with the candidate and compare it with what was served."""
        started = time.perf_counter()
        try:
            shadow = self.candidate.recommend(context, k, exclude, user_id, user=user)
        except Exception:  # pylint: disable=broad-exception-caught
            shadow = None
        self.latencies_ms.append((time.perf_counter() - started) * 1000)
        SHADOW_REQUESTS.inc()
        if shadow is None or shadow.fallback_reason in ERROR_REASONS:
            self.errors += 1
            return
        served_ids = {i.item_id for i in served.items}
        shared = served_ids & {i.item_id for i in shadow.items}
        self.overlaps.append(len(shared) / max(1, len(served_ids)))
        self.served_scores += [i.score for i in served.items]
        self.shadow_scores += [i.score for i in shadow.items]
        SHADOW_OVERLAP.set(float(np.mean(self.overlaps)))

    def score_psi(self) -> float:
        """PSI of the candidate's scores in deciles of the served scores; NaN without
        scores."""
        if not self.served_scores or not self.shadow_scores:
            return math.nan
        bins = fit_binning(np.asarray(self.served_scores), categorical=False)
        return psi(bins.reference, bins.counts(np.asarray(self.shadow_scores)))

    def summary(self) -> dict[str, Any]:
        """Progress and the measures the verdict uses."""
        return {
            "candidate": self.candidate.model_version,
            "started_at": self.started_at,
            "requests": self.requests,
            "needed": self.criteria.requests,
            "error_rate": round(self.errors / self.requests, 4) if self.requests else None,
            "overlap": round(float(np.mean(self.overlaps)), 4) if self.overlaps else None,
            "score_psi": round(self.score_psi(), 4) if self.shadow_scores else None,
            "p99_ms": round(quantile(self.latencies_ms, 0.99), 3) if self.requests else None,
        }

    def verdict(self, now: float | None = None) -> Verdict | None:
        """The outcome once the trial is full or timed out; ``None`` while it runs."""
        c = self.criteria
        if self.requests < c.requests:
            elapsed = (now if now is not None else time.time()) - self.started_at
            if elapsed < c.timeout_s:
                return None
            return Verdict(False, f"shadow saw {self.requests} of {c.requests} requests")
        s = self.summary()
        failures = []
        if s["error_rate"] > c.max_error_rate:
            failures.append(f"error rate {s['error_rate']} > {c.max_error_rate}")
        if s["overlap"] is None or s["overlap"] < c.min_overlap:
            failures.append(f"overlap {s['overlap']} < {c.min_overlap}")
        if s["score_psi"] is None or not s["score_psi"] <= c.max_score_psi:
            failures.append(f"score PSI {s['score_psi']} > {c.max_score_psi}")
        if s["p99_ms"] > c.max_p99_ms:
            failures.append(f"p99 {s['p99_ms']} ms > {c.max_p99_ms} ms")
        measured = (
            f"overlap {s['overlap']}, score PSI {s['score_psi']}, "
            f"error rate {s['error_rate']}, p99 {s['p99_ms']} ms over {s['requests']} requests"
        )
        if failures:
            return Verdict(False, "; ".join(failures))
        return Verdict(True, measured)
