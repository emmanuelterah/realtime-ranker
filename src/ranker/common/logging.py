"""JSON logging, one object per line, written off the request path."""

from __future__ import annotations

import atexit
import copy
import json
import logging
import queue
import sys
from datetime import UTC, datetime
from logging.handlers import QueueHandler, QueueListener
from typing import Any


class _Writer:
    """Holds the background listener so it can be replaced and stopped."""

    def __init__(self) -> None:
        """Start with no listener."""
        self.listener: QueueListener | None = None

    def start(
        self, records: queue.SimpleQueue[logging.LogRecord], handler: logging.Handler
    ) -> None:
        """Replace any running listener with one draining ``records`` into ``handler``."""
        self.stop()
        self.listener = QueueListener(records, handler, respect_handler_level=False)
        self.listener.start()

    def stop(self) -> None:
        """Flush and stop the listener, if running."""
        if self.listener is not None:
            self.listener.stop()
            self.listener = None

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


class _EnqueueHandler(QueueHandler):
    """Queue handler that keeps ``fields`` and ``exc_info`` for the JSON formatter."""

    def prepare(self, record: logging.LogRecord) -> logging.LogRecord:
        """Copy ``record`` with its message merged; formatting happens on the listener thread."""
        record = copy.copy(record)
        record.msg = record.getMessage()
        record.args = None
        return record


def configure_logging(level: str = "INFO") -> logging.Logger:
    """Route all logging, uvicorn's included, through a queue to a JSON writer on stdout."""
    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(JsonFormatter())
    records: queue.SimpleQueue[logging.LogRecord] = queue.SimpleQueue()
    _WRITER.start(records, stream)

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


def get_logger(name: str = "ranker") -> logging.Logger:
    """Return the named logger (``ranker`` by default) without reconfiguring anything."""
    return logging.getLogger(name)


atexit.register(_WRITER.stop)
