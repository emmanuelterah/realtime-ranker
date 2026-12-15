"""Population stability of the ranker's inputs and scores against a training reference.

For reference proportions ``r`` and live proportions ``l`` over the same bins,
both floored at ``MIN_SHARE``::

    PSI = sum((l - r) * ln(l / r))
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from ranker.ranking.features import CATEGORICAL, FEATURE_NAMES

N_BINS = 10
MIN_SHARE = 1e-4
# Categorical codes below this reference share are pooled into one "other" bin.
MIN_CATEGORY_SHARE = 0.01
# A feature whose older training rows already differ from the reference by more than
# this PSI drifts by construction (it trends with time) and is reported as trending.
TREND_PSI = 0.25
SCORE = "score"


@dataclass(frozen=True)
class Binning:
    """Bins for one column and the reference share of each.

    Numeric: ``edges`` are ascending inner edges, bin ``i`` holds
    ``edges[i-1] <= v < edges[i]``. Categorical: ``edges`` are the kept codes,
    ascending, and a last bin holds every other code.
    """

    edges: np.ndarray
    categorical: bool
    reference: np.ndarray

    @property
    def n_bins(self) -> int:
        """Number of bins."""
        return len(self.edges) + 1

    def bins(self, values: np.ndarray) -> np.ndarray:
        """Bin index of each value."""
        if not self.categorical:
            return np.searchsorted(self.edges, values, side="right")
        if self.edges.size == 0:
            return np.zeros(len(values), dtype=np.int64)
        index = np.minimum(np.searchsorted(self.edges, values), len(self.edges) - 1)
        return np.where(self.edges[index] == values, index, len(self.edges))

    def counts(self, values: np.ndarray) -> np.ndarray:
        """Number of values in each bin."""
        return np.bincount(self.bins(values), minlength=self.n_bins)

    def to_json(self) -> dict[str, Any]:
        """JSON-safe form."""
        return {
            "edges": self.edges.tolist(),
            "categorical": self.categorical,
            "reference": self.reference.tolist(),
        }

    @classmethod
    def from_json(cls, raw: Mapping[str, Any]) -> Binning:
        """Inverse of ``to_json``."""
        return cls(
            np.asarray(raw["edges"], dtype=np.float64),
            bool(raw["categorical"]),
            np.asarray(raw["reference"], dtype=np.float64),
        )


def fit_binning(values: np.ndarray, categorical: bool) -> Binning:
    """Decile bins (numeric) or frequent codes (categorical) of ``values``, with their shares."""
    values = np.asarray(values, dtype=np.float64)
    if categorical:
        codes, counts = np.unique(values, return_counts=True)
        edges = codes[counts >= MIN_CATEGORY_SHARE * len(values)]
    else:
        quantiles = np.quantile(values, np.linspace(0, 1, N_BINS + 1)[1:-1])
        edges = np.unique(quantiles)
    empty = Binning(edges, categorical, np.empty(0))
    counts = empty.counts(values)
    return Binning(edges, categorical, counts / max(1, int(counts.sum())))


def psi(reference: np.ndarray, counts: np.ndarray) -> float:
    """PSI of live bin ``counts`` against ``reference`` shares; NaN when there are no counts."""
    total = counts.sum()
    if total == 0:
        return math.nan
    live = np.maximum(counts / total, MIN_SHARE)
    ref = np.maximum(reference, MIN_SHARE)
    return float(np.sum((live - ref) * np.log(live / ref)))


@dataclass(frozen=True)
class DriftReference:
    """Training-time bins for every ranker feature (in ``FEATURE_NAMES`` order) and the
    calibrated score, and each feature's PSI between older training rows and the reference
    (``trend``)."""

    features: tuple[Binning, ...]
    score: Binning
    rows: int
    trend: tuple[float, ...]

    @classmethod
    def fit(cls, x: np.ndarray, scores: np.ndarray, older: np.ndarray) -> DriftReference:
        """Bins from feature rows ``x`` and their calibrated ``scores``; ``trend`` from
        ``older`` rows of the same features."""
        features = tuple(
            fit_binning(x[:, j], name in CATEGORICAL) for j, name in enumerate(FEATURE_NAMES)
        )
        trend = tuple(psi(b.reference, b.counts(older[:, j])) for j, b in enumerate(features))
        return cls(features, fit_binning(scores, False), int(x.shape[0]), trend)

    @property
    def trending(self) -> frozenset[str]:
        """Features whose ``trend`` exceeds ``TREND_PSI`` (NaN counts as trending)."""
        return frozenset(
            name
            for name, value in zip(FEATURE_NAMES, self.trend, strict=True)
            if not value <= TREND_PSI
        )

    @property
    def stable(self) -> tuple[str, ...]:
        """Features that are not trending, in ``FEATURE_NAMES`` order."""
        return tuple(n for n in FEATURE_NAMES if n not in self.trending)

    def to_json(self) -> dict[str, Any]:
        """JSON-safe form, features keyed by name."""
        return {
            "rows": self.rows,
            "features": {
                name: b.to_json() for name, b in zip(FEATURE_NAMES, self.features, strict=True)
            },
            SCORE: self.score.to_json(),
            "trend": {
                name: (None if math.isnan(v) else v)
                for name, v in zip(FEATURE_NAMES, self.trend, strict=True)
            },
        }

    @classmethod
    def from_json(cls, raw: Mapping[str, Any]) -> DriftReference:
        """Inverse of ``to_json``; raises ``KeyError`` if a feature is missing."""
        return cls(
            tuple(Binning.from_json(raw["features"][name]) for name in FEATURE_NAMES),
            Binning.from_json(raw[SCORE]),
            int(raw["rows"]),
            tuple(
                math.nan if raw["trend"][n] is None else float(raw["trend"][n])
                for n in FEATURE_NAMES
            ),
        )


class DriftWindow:
    """Live bin counts accumulated against a ``DriftReference``."""

    def __init__(self, reference: DriftReference) -> None:
        """Start empty."""
        self.reference = reference
        self.requests = 0
        self.rows = 0
        self._features = [np.zeros(b.n_bins, dtype=np.int64) for b in reference.features]
        self._score = np.zeros(reference.score.n_bins, dtype=np.int64)

    def add(self, x: np.ndarray, scores: np.ndarray) -> None:
        """Count one request's feature rows ``x`` and calibrated ``scores``."""
        for j, binning in enumerate(self.reference.features):
            self._features[j] += binning.counts(x[:, j])
        self._score += self.reference.score.counts(scores)
        self.requests += 1
        self.rows += int(x.shape[0])

    def psi(self) -> dict[str, float]:
        """PSI of each feature by name, and of the score under ``SCORE``."""
        out = {
            name: psi(b.reference, counts)
            for name, b, counts in zip(
                FEATURE_NAMES, self.reference.features, self._features, strict=True
            )
        }
        out[SCORE] = psi(self.reference.score.reference, self._score)
        return out


@dataclass(frozen=True)
class ClosedWindow:
    """PSI over one completed window, with its bounds (epoch seconds) and size."""

    start: float
    end: float
    requests: int
    rows: int
    psi: dict[str, float]


class DriftWindows:
    """Consecutive windows of ``window_s`` seconds over sampled observations.

    A window opens at its first observation and closes when an observation arrives
    ``window_s`` or more after that; it yields PSI if it holds at least ``min_requests``
    requests and is dropped otherwise.
    """

    def __init__(
        self,
        reference: DriftReference,
        window_s: float,
        min_requests: int = 1,
        sample_every: int = 1,
    ) -> None:
        """Compare against ``reference``; observe one request in ``sample_every``."""
        if window_s <= 0 or min_requests < 1 or sample_every < 1:
            raise ValueError("window_s must be positive, min_requests and sample_every >= 1")
        self.reference = reference
        self.window_s = window_s
        self.min_requests = min_requests
        self.sample_every = sample_every
        self.closed = 0
        self.dropped = 0
        self.current = DriftWindow(reference)
        self._start: float | None = None
        self._last = 0.0
        self._seen = 0

    def observe(self, x: np.ndarray, scores: np.ndarray, at: float) -> ClosedWindow | None:
        """Count one request's rows and scores at epoch seconds ``at`` if sampled; the window
        this closes, if it closes one with enough requests."""
        self._seen += 1
        if self._seen % self.sample_every:
            return None
        closed = None
        if self._start is not None and at - self._start >= self.window_s:
            closed = self._close()
        if self._start is None:
            self._start = at
        self.current.add(x, scores)
        self._last = at
        return closed

    def _close(self) -> ClosedWindow | None:
        """End the current window; its PSI if it has ``min_requests`` requests."""
        window, start = self.current, self._start
        assert start is not None
        self.current, self._start = DriftWindow(self.reference), None
        if window.requests < self.min_requests:
            self.dropped += 1
            return None
        self.closed += 1
        return ClosedWindow(start, self._last, window.requests, window.rows, window.psi())


def worst(values: Mapping[str, float], names: Sequence[str] = FEATURE_NAMES) -> tuple[str, float]:
    """The feature among ``names`` with the highest PSI, and that PSI; ``("", nan)`` for no
    names."""
    if not names:
        return "", math.nan
    name = max(names, key=lambda n: -math.inf if math.isnan(values[n]) else values[n])
    return name, values[name]
