"""JSON logging, one object per line, written off the request path."""

from __future__ import annotations

import atexit
import copy
import json
import logging
import os
import queue
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from logging.handlers import QueueHandler, QueueListener
from pathlib import Path
from typing import IO, Any

OPEN_SUFFIX = ".jsonl.part"
DONE_SUFFIX = ".jsonl"


class _Writer:
    """Holds the background listener so it can be replaced and stopped."""

    def __init__(self) -> None:
        """Start with no listener."""
        self.listener: QueueListener | None = None
        self.handlers: tuple[logging.Handler, ...] = ()

    def start(
        self, records: queue.SimpleQueue[logging.LogRecord], *handlers: logging.Handler
    ) -> None:
        """Replace any running listener with one draining ``records`` into ``handlers``."""
        self.stop()
        self.handlers = handlers
        self.listener = QueueListener(records, *handlers, respect_handler_level=False)
        self.listener.start()

    def stop(self) -> None:
        """Flush and stop the listener, if running, then close its handlers."""
        if self.listener is not None:
            self.listener.stop()
            self.listener = None
        for handler in self.handlers:
            handler.close()
        self.handlers = ()

    def flush(self) -> None:
        """Write out every queued record, keeping the listener running."""
        if self.listener is not None:
            self.listener.stop()
            self.listener.start()


_WRITER = _Writer()


class JsonFormatter(logging.Formatter):
    """Formats each log record as one JSON object per line."""

    def format(self, record: logging.LogRecord) -> str:
        """Render ``record`` as JSON, merging ``extra={"fields": {...}}`` into the top level."""
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            payload.update(fields)
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str, separators=(",", ":"))


_STREAM_ATTR = "_ranker_stdout"


class _StdoutHandler(logging.Handler):
    """Writes formatted records to the stdout bound when they were logged, never closing it.

    The listener writes on a background thread, so resolving ``sys.stdout`` at emit
    time would send a record queued under one capture (such as pytest's) to whatever
    stream happens to be current later, including between capture phases. Binding the
    stream on the logging thread keeps each record on the stream that was active when
    it was logged; a raw handler makes the stream ownership explicit.
    """

    def __init__(self) -> None:
        """Format records as JSON lines."""
        super().__init__()
        self.setFormatter(JsonFormatter())

    def emit(self, record: logging.LogRecord) -> None:
        """Write ``record`` to the stdout bound when it was logged as one line."""
        try:
            stream = getattr(record, _STREAM_ATTR, sys.stdout)
            stream.write(self.format(record) + "\n")
            stream.flush()
        except Exception:  # pylint: disable=broad-exception-caught
            self.handleError(record)


class _EnqueueHandler(QueueHandler):
    """Queue handler that keeps ``fields`` and ``exc_info`` for the JSON formatter."""

    def prepare(self, record: logging.LogRecord) -> logging.LogRecord:
        """Copy ``record`` with its message merged and current stdout bound; formatting
        happens on the listener thread."""
        record = copy.copy(record)
        record.msg = record.getMessage()
        record.args = None
        setattr(record, _STREAM_ATTR, sys.stdout)
        return record


class SegmentHandler(logging.Handler):
    """Writes ``recommend`` records as JSON lines to segment files in a directory.

    A segment is written as ``<name>-<UTC start>-<n>.jsonl.part`` and renamed to ``.jsonl``
    once it is ``max_age_s`` old or ``max_bytes`` long, when the next record arrives, or
    when the handler closes. Only finished segments are shipped.
    """

    def __init__(
        self,
        directory: Path,
        name: str,
        *,
        max_age_s: float = 300.0,
        max_bytes: int = 64 * 1024 * 1024,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Write under ``directory`` with ``name`` as the file prefix; finish segments left
        open by an earlier process with that prefix."""
        super().__init__()
        self.setFormatter(JsonFormatter())
        self.addFilter(lambda record: record.getMessage() == "recommend")
        self._dir = directory
        self._name = name
        self._max_age = max_age_s
        self._max_bytes = max_bytes
        self._clock = clock
        self._file: IO[str] | None = None
        self._path: Path | None = None
        self._opened = 0.0
        self._size = 0
        self._count = 0
        self._closed = False
        directory.mkdir(parents=True, exist_ok=True)
        for stale in sorted(directory.glob(f"{name}-*{OPEN_SUFFIX}")):
            os.replace(stale, stale.with_name(stale.name.removesuffix(OPEN_SUFFIX) + DONE_SUFFIX))

    def emit(self, record: logging.LogRecord) -> None:
        """Append ``record`` to the open segment, finishing it first if it is due; drops it
        once the handler is closed."""
        if self._closed:
            return
        try:
            line = self.format(record) + "\n"
            now = self._clock()
            if self._file is not None and (
                now - self._opened >= self._max_age or self._size >= self._max_bytes
            ):
                self._finish()
            if self._file is None:
                self._open(now)
            assert self._file is not None
            self._file.write(line)
            self._size += len(line.encode("utf-8"))
        except Exception:  # pylint: disable=broad-exception-caught
            self.handleError(record)

    def close(self) -> None:
        """Finish the open segment, if any; later records are dropped."""
        self.acquire()
        try:
            self._closed = True
            self._finish()
        finally:
            self.release()
            super().close()

    def _open(self, now: float) -> None:
        """Start a segment named for ``now`` and this handler's count of segments."""
        stamp = datetime.fromtimestamp(now, UTC).strftime("%Y%m%dT%H%M%S%fZ")
        self._path = self._dir / f"{self._name}-{stamp}-{self._count:06d}{OPEN_SUFFIX}"
        self._count += 1
        self._file = self._path.open("a", encoding="utf-8")
        self._opened, self._size = now, 0

    def _finish(self) -> None:
        """Close the open segment and rename it as finished."""
        if self._file is None or self._path is None:
            return
        self._file.close()
        os.replace(
            self._path,
            self._path.with_name(self._path.name.removesuffix(OPEN_SUFFIX) + DONE_SUFFIX),
        )
        self._file, self._path = None, None


def configure_logging(
    level: str = "INFO", segments: logging.Handler | None = None
) -> logging.Logger:
    """Route all logging, uvicorn's included, through a queue to a JSON writer on stdout,
    and to ``segments`` if given."""
    reset_logging()
    stream = _StdoutHandler()
    records: queue.SimpleQueue[logging.LogRecord] = queue.SimpleQueue()
    _WRITER.start(records, stream, *([segments] if segments is not None else []))

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(_EnqueueHandler(records))
    root.setLevel(level.upper())

    for name in ("uvicorn", "uvicorn.access", "uvicorn.error"):
        lg = logging.getLogger(name)
        lg.handlers.clear()
        lg.propagate = True

    return logging.getLogger("ranker")


def flush_logging() -> None:
    """Write out every queued record."""
    _WRITER.flush()


def reset_logging() -> None:
    """Stop the background writer and remove the queue handler ``configure_logging``
    installed. The shared stdout stream is left open; calling this at shutdown or
    between tests releases the listener and its handlers."""
    _WRITER.stop()
    root = logging.getLogger()
    for handler in list(root.handlers):
        if isinstance(handler, _EnqueueHandler):
            root.removeHandler(handler)


def get_logger(name: str = "ranker") -> logging.Logger:
    """Return the named logger (``ranker`` by default) without reconfiguring anything."""
    return logging.getLogger(name)


atexit.register(_WRITER.stop)
