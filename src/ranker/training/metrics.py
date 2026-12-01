"""Ranking metrics."""

from __future__ import annotations

import math
import random
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence


def dcg(gains: Sequence[float]) -> float:
    """Discounted cumulative gain: sum of (2^g - 1) / log2(i + 2)."""
    return sum((2.0**g - 1.0) / math.log2(i + 2) for i, g in enumerate(gains))


def ndcg_at_k(ranked: Sequence[str], gains: Mapping[str, int], k: int) -> float:
    """DCG of the top ``k`` divided by the ideal DCG; 0.0 when nothing is relevant."""
    ideal = dcg(sorted(gains.values(), reverse=True)[:k])
    if ideal == 0:
        return 0.0
    return dcg([gains.get(item, 0) for item in ranked[:k]]) / ideal


def recall_at_k(ranked: Sequence[str], gains: Mapping[str, int], k: int) -> float:
    """Fraction of relevant items that appear in the top ``k``."""
    relevant = {item for item, g in gains.items() if g > 0}
    if not relevant:
        return 0.0
    return len(relevant.intersection(ranked[:k])) / len(relevant)


def hit_rate_at_k(ranked: Sequence[str], gains: Mapping[str, int], k: int) -> float:
    """1.0 if any relevant item is in the top ``k``, else 0.0."""
    return 1.0 if any(gains.get(item, 0) > 0 for item in ranked[:k]) else 0.0


def mrr(ranked: Sequence[str], gains: Mapping[str, int]) -> float:
    """Reciprocal rank of the first relevant item; 0.0 if there is none."""
    for i, item in enumerate(ranked):
        if gains.get(item, 0) > 0:
            return 1.0 / (i + 1)
    return 0.0


def category_entropy(items: Iterable[str], category: Mapping[str, str]) -> float:
    """Shannon entropy, in bits, of the categories of ``items``."""
    counts = Counter(category[i] for i in items if i in category)
    total = sum(counts.values())
    if total == 0:
        return 0.0
    return -sum((c / total) * math.log2(c / total) for c in counts.values())


def bootstrap_ci(
    values: Sequence[float],
    *,
    samples: int,
    seed: int,
    alpha: float = 0.05,
    stat: Callable[[Sequence[float]], float] | None = None,
) -> tuple[float, float]:
    """Percentile bootstrap over requests. Deterministic for a given seed."""
    if not values or samples <= 0:
        return (0.0, 0.0)
    fn = stat or (lambda xs: sum(xs) / len(xs))
    rng = random.Random(seed)
    n = len(values)
    estimates = sorted(fn([values[rng.randrange(n)] for _ in range(n)]) for _ in range(samples))
    lo = estimates[int((alpha / 2) * (samples - 1))]
    hi = estimates[int((1 - alpha / 2) * (samples - 1))]
    return (lo, hi)


def expected_calibration_error(
    probs: Sequence[float], labels: Sequence[int], bins: int = 10
) -> float:
    """ECE: sum over equal-width probability bins of (bin share) x |mean label - mean prob|."""
    if not probs:
        return 0.0
    totals = [[0, 0.0, 0.0] for _ in range(bins)]
    for p, y in zip(probs, labels, strict=True):
        b = min(int(p * bins), bins - 1)
        totals[b][0] += 1
        totals[b][1] += p
        totals[b][2] += y
    n = len(probs)
    return sum(c / n * abs(sy / c - sp / c) for c, sp, sy in totals if c)


def paired_lift_ci(
    model: Sequence[float],
    baseline: Sequence[float],
    *,
    samples: int,
    seed: int,
    alpha: float = 0.05,
) -> tuple[float, float]:
    """Bootstrap interval of ``mean(model) / mean(baseline) - 1`` over paired requests."""
    n = len(model)
    if n == 0 or n != len(baseline) or samples <= 0:
        return (0.0, 0.0)
    rng = random.Random(seed)
    lifts = []
    for _ in range(samples):
        idx = [rng.randrange(n) for _ in range(n)]
        base = sum(baseline[i] for i in idx)
        lifts.append(sum(model[i] for i in idx) / base - 1.0 if base else 0.0)
    lifts.sort()
    return (lifts[int((alpha / 2) * (samples - 1))], lifts[int((1 - alpha / 2) * (samples - 1))])
