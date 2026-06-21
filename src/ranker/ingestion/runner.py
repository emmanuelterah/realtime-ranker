"""The ingestion loop.

    poll -> parse/validate -> dedupe -> buffer
         -> (batch full or batch age exceeded or source exhausted)
         -> write offline store + flush dead letters -> commit source

The commit happens strictly after both writes. That ordering is the whole of
the at-least-once guarantee, and the batch file naming in ``OfflineStore``
makes a replayed batch overwrite itself rather than duplicate.
"""

from __future__ import annotations

import signal
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import FrameType

from ranker.common.logging import get_logger
from ranker.common.metrics import INGEST_BATCHES, INGEST_EVENTS, INGEST_LAG
from ranker.ingestion.dead_letter import DeadLetterSink
from ranker.ingestion.sources import Message, Source
from ranker.ingestion.validate import DUPLICATE, Deduplicator, Rejection, Validator
from ranker.offline.store import OfflineStore, StoredEvent


@dataclass
class IngestStats:
    """Counters for one ingestion run."""

    received: int = 0
    accepted: int = 0
    duplicates: int = 0
    rejected: Counter[str] = field(default_factory=Counter)
    batches: int = 0
    files_written: int = 0

    def summary(self) -> dict[str, object]:
        """The counters as a plain, JSON-friendly dict."""
        return {
            "received": self.received,
            "accepted": self.accepted,
            "duplicates": self.duplicates,
            "rejected": dict(sorted(self.rejected.items())),
            "batches": self.batches,
            "files_written": self.files_written,
        }


class IngestionRunner:
    """Drives a source through validation into the offline store.

    See the module docstring for the ordering that makes it at-least-once.
    """

    def __init__(
        self,
        source: Source,
        store: OfflineStore,
        validator: Validator,
        dead_letter: DeadLetterSink,
        *,
        batch_size: int = 5_000,
        max_batch_age_s: float = 5.0,
        poll_timeout_s: float = 1.0,
        deduplicator: Deduplicator | None = None,
    ) -> None:
        """Wire the runner together.

        A batch is flushed when it reaches ``batch_size`` messages or is older than
        ``max_batch_age_s``, whichever comes first.
        """
        self._source = source
        self._store = store
        self._validator = validator
        self._dead_letter = dead_letter
        self._batch_size = batch_size
        self._max_age = max_batch_age_s
        self._poll_timeout = poll_timeout_s
        self._dedupe = deduplicator or Deduplicator()
        self._stop = False
        self.stats = IngestStats()

    def request_stop(self, *_: object) -> None:
        """Ask the loop to stop; the current batch is flushed before it exits."""
        self._stop = True

    def install_signal_handlers(self) -> None:
        """Turn SIGINT and SIGTERM into a graceful stop."""

        def handler(signum: int, frame: FrameType | None) -> None:
            """Signal handler: request a graceful stop."""
            self.request_stop()

        signal.signal(signal.SIGINT, handler)
        signal.signal(signal.SIGTERM, handler)

    def run(
        self, *, idle_timeout_s: float | None = None, max_messages: int | None = None
    ) -> IngestStats:
        """Consume until the source is exhausted, idle, or ``max_messages`` is reached.

        ``idle_timeout_s`` ends a streaming run after that many seconds without a
        message; ``None`` runs until stopped. Returns the run's statistics.
        """
        log = get_logger()
        pending_messages: list[Message] = []
        pending_events: list[StoredEvent] = []
        batch_started = time.monotonic()
        last_message = time.monotonic()

        try:
            while not self._stop:
                budget = self._batch_size - len(pending_messages)
                if max_messages is not None:
                    budget = min(budget, max_messages - self.stats.received)
                messages = (
                    self._source.poll(max(budget, 0), self._poll_timeout) if budget > 0 else []
                )
                now = time.monotonic()
                if messages:
                    last_message = now
                    if not pending_messages:
                        batch_started = now
                for message in messages:
                    self._handle(message, pending_events)
                pending_messages.extend(messages)

                done = (
                    self._source.exhausted
                    or (max_messages is not None and self.stats.received >= max_messages)
                    or (idle_timeout_s is not None and now - last_message >= idle_timeout_s)
                )
                due = len(pending_messages) >= self._batch_size or (
                    pending_messages and now - batch_started >= self._max_age
                )
                if due or (done and pending_messages):
                    self._flush(pending_messages, pending_events)
                    pending_messages, pending_events = [], []
                if done:
                    break
            if pending_messages:  # graceful stop: flush what we have
                self._flush(pending_messages, pending_events)
        finally:
            self._dead_letter.close()
            self._source.close()

        log.info("ingestion finished", extra={"fields": self.stats.summary()})
        return self.stats

    def _handle(self, message: Message, accepted: list[StoredEvent]) -> None:
        """Validate and deduplicate one message, routing it to the batch or the dead letters."""
        self.stats.received += 1
        result = self._validator.parse(message.value)
        if isinstance(result, Rejection):
            self.stats.rejected[result.reason] += 1
            INGEST_EVENTS.labels(result.reason).inc()
            self._dead_letter.add(message, result)
            return
        if self._dedupe.seen(result.event_id):
            self.stats.duplicates += 1
            INGEST_EVENTS.labels(DUPLICATE).inc()
            return
        self.stats.accepted += 1
        INGEST_EVENTS.labels("accepted").inc()
        INGEST_LAG.observe(max(0.0, (datetime.now(UTC) - result.ts).total_seconds()))
        accepted.append(StoredEvent(result, message.source))

    def _flush(self, messages: list[Message], events: list[StoredEvent]) -> None:
        """Write the batch, flush dead letters, then commit the source, in that order."""
        written = self._store.write(events)
        self._dead_letter.flush()
        self._source.commit(messages)  # strictly after the durable writes
        self.stats.batches += 1
        self.stats.files_written += len(written)
        INGEST_BATCHES.inc()
