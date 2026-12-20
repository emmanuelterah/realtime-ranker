"""Always-valid confidence sequences for an A/B difference, and sizing a sequential plan.

An estimate d with standard error se carries information I = 1 / se**2. Robbins' normal
mixture bounds the whole path of the estimate at once: with probability at least
1 - alpha, at every look,

    |d - true difference| <= sqrt((I + rho) * log((I + rho) / (rho * alpha**2))) / I

so a plan can be checked as often as wanted without raising its error rate. ``rho``
sets where the sequence is tightest; a plan picks it for its maximum information. At
I = x * rho the radius is se * c, with c = sqrt((1 + 1/x) * (log(1 + x) + log(1/alpha**2))),
minimized over x, against 1.96 * se for a single look at alpha = 0.05.
"""

from __future__ import annotations

import math
from statistics import NormalDist

ALPHA = 0.05


def radius(se: float, rho: float, alpha: float = ALPHA) -> float:
    """Half-width of the confidence sequence for an estimate with standard error ``se``."""
    if se <= 0 or rho <= 0:
        raise ValueError("se and rho must be positive")
    info = 1.0 / se**2
    return math.sqrt((info + rho) * math.log((info + rho) / (rho * alpha**2))) / info


def _width(x: float, alpha: float) -> float:
    """The radius in standard errors at information ``x * rho``."""
    return math.sqrt((1 + 1 / x) * (math.log(1 + x) + math.log(1 / alpha**2)))


def tightest(alpha: float = ALPHA) -> tuple[float, float]:
    """The ratio x = I / rho that minimizes the radius in standard errors, and that width,
    by golden-section search over log x."""
    lo, hi = math.log(0.1), math.log(1_000.0)
    golden = (math.sqrt(5) - 1) / 2
    for _ in range(100):
        a, b = hi - golden * (hi - lo), lo + golden * (hi - lo)
        if _width(math.exp(a), alpha) < _width(math.exp(b), alpha):
            hi = b
        else:
            lo = a
    x = math.exp((lo + hi) / 2)
    return x, _width(x, alpha)


def sequential_size(
    baseline: float,
    margin: float,
    share: float,
    deff: float,
    power: float = 0.8,
    control: float | None = None,
    *,
    alpha: float = ALPHA,
) -> tuple[int, float]:
    """The maximum lists in both arms and the ``rho`` of a sequential non-inferiority plan.

    At the maximum, the sequence is tightest and an equal candidate's lower bound clears
    -margin with probability ``power``: se * (c + z_power) = margin.
    """
    x, width = tightest(alpha)
    info = ((width + NormalDist().inv_cdf(power)) / margin) ** 2
    control = 1 - share if control is None else control
    total = share + control
    per_list = baseline * (1 - baseline) * deff * (total / share + total / control)
    return math.ceil(info * per_list), info / x
