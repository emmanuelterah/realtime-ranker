"""JSON logging: one line per event, greppable and ingestible."""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any


class JsonFormatter(logging.Formatter):
    """Formats each log record as one JSON object per line."""

    def format(self, record: logging.LogRecord) -> str:
        """Render ``record`` as compact JSON.

        Structured fields passed as ``extra={"fields": {...}}`` are merged into the
        top level, and exception tracebacks go under ``exc``.
        """
        payload: dict[str, Any] = {
            "ts": datetime.now(UTC).isoformat(),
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


def configure_logging(level: str = "INFO") -> logging.Logger:
    """Route all logging, uvicorn's included, through a single JSON handler on stdout.

    Returns the ``ranker`` logger.
    """
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level.upper())

    # Uvicorn keeps its own handlers; route them through ours.
    for name in ("uvicorn", "uvicorn.access", "uvicorn.error"):
        lg = logging.getLogger(name)
        lg.handlers.clear()
        lg.propagate = True

    return logging.getLogger("ranker")


def get_logger(name: str = "ranker") -> logging.Logger:
    """Return the named logger (``ranker`` by default) without reconfiguring anything."""
    return logging.getLogger(name)
