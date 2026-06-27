# 0002. FastAPI with pure ASGI middleware

**Status:** Accepted

## Context

The service needs typed request validation, an async event loop for cache and
network calls, OpenAPI documentation, and a test client. It also has a tight
latency budget, so per-request framework overhead matters.

## Decision

FastAPI on uvicorn, with Pydantic models for every request and response and
`extra="forbid"` so unknown fields fail with 422.

Cross-cutting concerns (request id, timing, HTTP metrics, load shedding) live
in one plain ASGI middleware class rather than in FastAPI's
`@app.middleware("http")` decorator. The decorator wraps each request in
additional tasks and memory streams. Replacing it, together with moving
logging off the request path, took median latency from about 3.8 ms to
3.0 ms in my measurements.

## Alternatives considered

- **Flask or Django.** Synchronous by default; the async Redis client and the
  deadline logic fit an event loop naturally.
- **Starlette alone.** Lighter, but I would have rebuilt validation and
  OpenAPI generation by hand.
- **gRPC.** Faster serialisation, but harder to call from a browser or `curl`
  and unnecessary at this payload size.

## Consequences

- Validation errors and the API schema come for free and stay in sync with
  the code.
- The middleware handles raw ASGI messages, so it is more code than the
  decorator version and needs its own tests for headers, status codes and
  shedding.
- One worker is single-threaded. Throughput scales by adding workers or
  replicas, not threads.
