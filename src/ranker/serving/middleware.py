"""ASGI middleware: request ids, timing, HTTP metrics and load shedding."""

from __future__ import annotations

import json
import re
import time
import uuid
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ranker.common.logging import get_logger
from ranker.common.metrics import REQUEST_COUNT, REQUEST_LATENCY, SHED_COUNT

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


def request_id_from(header: str | None) -> str:
    """Return the client's ``X-Request-ID`` if it has a safe shape, else a fresh id."""
    if header and _REQUEST_ID_RE.fullmatch(header):
        return header
    return f"req_{uuid.uuid4().hex}"


def _header(scope: Scope, name: bytes) -> str | None:
    """Value of request header ``name`` (lower-case bytes), or ``None``."""
    for key, value in scope.get("headers", ()):
        if key == name:
            return str(value.decode("latin-1"))
    return None


def _route_label(scope: Scope) -> str:
    """Matched route template, for metric labels."""
    path = getattr(scope.get("route"), "path", None)
    return str(path) if path else "unmatched"


class ObserveMiddleware:
    """Sets ``request_id`` and ``started`` in request state, adds headers, records metrics.

    Requests to ``shed_paths`` beyond ``max_inflight`` concurrent get a 429.
    """

    def __init__(
        self, app: ASGIApp, *, max_inflight: int, shed_paths: tuple[str, ...] = ()
    ) -> None:
        """Wrap ``app``."""
        self.app = app
        self.max_inflight = max_inflight
        self.shed_paths = shed_paths
        self.inflight = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Handle one ASGI connection."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        request_id = request_id_from(_header(scope, b"x-request-id"))
        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        state["started"] = started
        path = scope["path"]
        status = {"code": 500}

        async def send_wrapper(message: Message) -> None:
            """Add tracing headers to the response start."""
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                headers = list(message.get("headers", []))
                elapsed_ms = (time.perf_counter() - started) * 1000
                headers.append((b"x-request-id", request_id.encode("latin-1")))
                headers.append((b"x-latency-ms", f"{elapsed_ms:.2f}".encode("latin-1")))
                message = {**message, "headers": headers}
            await send(message)

        if path in self.shed_paths and self.inflight >= self.max_inflight:
            SHED_COUNT.inc()
            await self._overloaded(send_wrapper)
            self._record(scope, status["code"], started, path)
            return

        tracked = path in self.shed_paths
        if tracked:
            self.inflight += 1
        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            get_logger().exception(
                "unhandled error", extra={"fields": {"request_id": request_id, "path": path}}
            )
            status["code"] = 500
            raise
        finally:
            if tracked:
                self.inflight -= 1
            self._record(scope, status["code"], started, path)

    @staticmethod
    async def _overloaded(send: Send) -> None:
        """Send a 429 with ``Retry-After: 1``."""
        body = json.dumps({"detail": "overloaded"}).encode()
        headers: list[Any] = [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode()),
            (b"retry-after", b"1"),
        ]
        await send({"type": "http.response.start", "status": 429, "headers": headers})
        await send({"type": "http.response.body", "body": body})

    @staticmethod
    def _record(scope: Scope, status: int, started: float, path: str) -> None:
        """Record request count and latency, except for ``/metrics``."""
        if path == "/metrics":
            return
        endpoint = _route_label(scope)
        REQUEST_COUNT.labels(endpoint=endpoint, status=str(status)).inc()
        REQUEST_LATENCY.labels(endpoint=endpoint).observe(time.perf_counter() - started)
