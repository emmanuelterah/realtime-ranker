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

_listener: QueueListener | None = None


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


def _stop_listener() -> None:
    """Flush and stop the background log writer, if running."""
    global _listener
    if _listener is not None:
        _listener.stop()
        _listener = None


def configure_logging(level: str = "INFO") -> logging.Logger:
    """Route all logging, uvicorn's included, through a queue to a JSON writer on stdout."""
    global _listener
    _stop_listener()

    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(JsonFormatter())
    records: queue.SimpleQueue[logging.LogRecord] = queue.SimpleQueue()
    _listener = QueueListener(records, stream, respect_handler_level=False)
    _listener.start()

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
    """Write out every queued record. Restarts the writer afterwards."""
    if _listener is not None:
        _listener.stop()
        _listener.start()


def get_logger(name: str = "ranker") -> logging.Logger:
    """Return the named logger (``ranker`` by default) without reconfiguring anything."""
    return logging.getLogger(name)


atexit.register(_stop_listener)
