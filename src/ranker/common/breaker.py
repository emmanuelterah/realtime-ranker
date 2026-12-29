"""Consecutive-failure circuit breaker, shared by the Redis clients."""

from __future__ import annotations

import time
from collections.abc import Callable
from enum import StrEnum

from ranker.common.logging import get_logger
from ranker.common.metrics import CACHE_BREAKER_STATE


class BreakerState(StrEnum):
    """Circuit breaker states."""

    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


_STATE_VALUE = {BreakerState.CLOSED: 0, BreakerState.HALF_OPEN: 1, BreakerState.OPEN: 2}


class CircuitBreaker:
    """Consecutive-failure circuit breaker."""

    def __init__(
        self,
        failure_threshold: int = 5,
        reset_after_s: float = 10.0,
        clock: Callable[[], float] = time.monotonic,
        name: str = "redis",
    ) -> None:
        """Open after ``failure_threshold`` consecutive failures; probe after ``reset_after_s``."""
        self._threshold = failure_threshold
        self._reset_after = reset_after_s
        self._clock = clock
        self._name = name
        self._failures = 0
        self._opened_at = 0.0
        self._probe_in_flight = False
        self.state = BreakerState.CLOSED
        self._publish()

    def allow(self) -> bool:
        """Whether a call may proceed now. In half-open, only one probe at a time."""
        if self.state is BreakerState.CLOSED:
            return True
        if self.state is BreakerState.OPEN:
            if self._clock() - self._opened_at < self._reset_after:
                return False
            self._transition(BreakerState.HALF_OPEN)
        if self._probe_in_flight:
            return False
        self._probe_in_flight = True
        return True

    def record_success(self) -> None:
        """Reset the failure count and close the breaker."""
        self._failures = 0
        self._probe_in_flight = False
        if self.state is not BreakerState.CLOSED:
            self._transition(BreakerState.CLOSED)

    def record_failure(self) -> None:
        """Count a failure; open the breaker at the threshold or on a failed probe."""
        self._failures += 1
        self._probe_in_flight = False
        if self.state is BreakerState.HALF_OPEN or self._failures >= self._threshold:
            self._opened_at = self._clock()
            if self.state is not BreakerState.OPEN:
                self._transition(BreakerState.OPEN)

    def release(self) -> None:
        """Release a half-open probe slot without recording success or failure."""
        self._probe_in_flight = False

    def _transition(self, state: BreakerState) -> None:
        """Change state, logging the transition and updating the gauge."""
        previous, self.state = self.state, state
        get_logger().warning(
            "circuit breaker transition",
            extra={"fields": {"breaker": self._name, "from": previous, "to": state}},
        )
        self._publish()

    def _publish(self) -> None:
        """Export the current state to the ``ranker_cache_breaker_state`` gauge."""
        CACHE_BREAKER_STATE.labels(self._name).set(_STATE_VALUE[self.state])
