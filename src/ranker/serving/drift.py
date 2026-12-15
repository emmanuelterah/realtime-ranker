"""Live drift of the ranker's inputs and scores, exported as PSI gauges."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from ranker.common.metrics import DRIFT_WINDOWS, FEATURE_PSI, SCORE_PSI
from ranker.ranking.drift import SCORE, ClosedWindow, DriftReference, DriftWindows, worst


class DriftMonitor:
    """Sampled ranked requests in consecutive time windows; each window that closes with
    enough requests sets the PSI gauges."""

    def __init__(
        self,
        reference: DriftReference,
        window_s: float,
        min_requests: int = 1,
        sample_every: int = 1,
    ) -> None:
        """Windows of ``window_s`` seconds, kept if they hold ``min_requests`` sampled requests;
        one request in ``sample_every`` is sampled."""
        self.windows = DriftWindows(reference, window_s, min_requests, sample_every)
        self.last: ClosedWindow | None = None

    @property
    def reference(self) -> DriftReference:
        """The training reference."""
        return self.windows.reference

    def observe(self, x: np.ndarray, scores: np.ndarray, at: float) -> None:
        """Count one ranked request's feature rows and calibrated scores at epoch seconds
        ``at``."""
        closed = self.windows.observe(x, scores, at)
        if closed is None:
            return
        trending = self.reference.trending
        for name, value in closed.psi.items():
            if name != SCORE and not math.isnan(value):
                FEATURE_PSI.labels(name, "trending" if name in trending else "stable").set(value)
        if not math.isnan(closed.psi[SCORE]):
            SCORE_PSI.set(closed.psi[SCORE])
        DRIFT_WINDOWS.inc()
        self.last = closed

    def info(self) -> dict[str, Any]:
        """Window settings, trending features, progress and the last window's headline PSI
        (over stable features) for ``/v1/model``."""
        w = self.windows
        last = None
        if self.last is not None:
            feature, value = worst(self.last.psi, self.reference.stable)
            last = {
                "start": self.last.start,
                "end": self.last.end,
                "requests": self.last.requests,
                "score_psi": round(self.last.psi[SCORE], 4),
                "max_feature": feature,
                "max_feature_psi": round(value, 4),
            }
        return {
            "window_s": w.window_s,
            "min_requests": w.min_requests,
            "sample_every": w.sample_every,
            "trending": sorted(self.reference.trending),
            "windows": w.closed,
            "dropped": w.dropped,
            "requests_in_window": w.current.requests,
            "last": last,
        }
