"""HTTP API.

Endpoints:
    GET  /healthz      liveness
    GET  /readyz       readiness (503 until an artifact is loaded)
    GET  /metrics      Prometheus
    GET  /v1/model     model + artifact metadata
    POST /v1/recommend ranking

Every response carries ``X-Request-ID`` and ``X-Latency-Ms``; recommendations
also carry ``X-Cache``, ``X-Bucket`` and, when degraded, ``X-Fallback``.
"""

from __future__ import annotations

import hashlib
import re
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from ranker import __version__
from ranker.common.config import Settings
from ranker.common.logging import configure_logging, get_logger
from ranker.common.metrics import (
    CACHE_EVENTS,
    FALLBACK_COUNT,
    ITEMS_RETURNED,
    RECOMMEND_LATENCY,
    REQUEST_COUNT,
    REQUEST_LATENCY,
)
from ranker.common.schemas import RankedItem, RecommendRequest, RecommendResponse
from ranker.serving.cache import ResultCache, build_cache
from ranker.serving.pipeline import RankingPipeline, RecommendResult
from ranker.serving.popularity import PopularityStore

# Client-supplied request ids are echoed into responses and logs, so only a
# conservative shape is trusted; anything else is replaced.
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


def _request_id(header: str | None) -> str:
    """Return the client's ``X-Request-ID`` if it has a safe shape, else a fresh id."""
    if header and _REQUEST_ID_RE.fullmatch(header):
        return header
    return f"req_{uuid.uuid4().hex}"


def _route_label(request: Request) -> str:
    """The matched route template (e.g. ``/v1/recommend``), for low-cardinality metric labels."""
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    return str(path) if path else "unmatched"


def _cache_key(req: RecommendRequest, model_version: str) -> str:
    """Result-cache key for a request under a given model version.

    Includes everything that changes the response, so a model promotion (new
    ``model_version``) invalidates old entries naturally.
    """
    excluded = ",".join(sorted(req.exclude_items))
    payload = (
        f"{req.user_id}|{req.context.surface}|{req.context.locale}|"
        f"{req.k}|{excluded}|{model_version}"
    )
    return "ranker:rec:" + hashlib.sha1(payload.encode("utf-8")).hexdigest()


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI application.

    ``settings`` defaults to environment configuration; tests pass their own.
    The artifact and cache are created in the lifespan handler, not at import.
    """
    cfg = settings or Settings()
    configure_logging(cfg.log_level)
    log = get_logger()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        """Load the popularity artifact and cache on startup; close the cache on shutdown."""
        store = PopularityStore.load(cfg.popularity_path, allow_missing=cfg.allow_missing_artifact)
        cache = build_cache(cfg)

        app.state.settings = cfg
        app.state.pipeline = RankingPipeline(store, cfg.model_version)
        app.state.cache = cache
        app.state.started_at = time.time()

        if store.loaded:
            log.info(
                "artifact loaded",
                extra={
                    "fields": {
                        "version": store.version,
                        "path": str(cfg.popularity_path),
                        "items": store.item_count,
                    }
                },
            )
        else:
            log.warning(
                "artifact missing; service will be unready",
                extra={"fields": {"path": str(cfg.popularity_path)}},
            )
        try:
            yield
        finally:
            await cache.close()

    app = FastAPI(title="realtime-ranker", version=__version__, lifespan=lifespan)

    @app.middleware("http")
    async def observe(request: Request, call_next):
        """Middleware: assign a request id, time the request, and record HTTP metrics."""
        request_id = _request_id(request.headers.get("X-Request-ID"))
        request.state.request_id = request_id
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            elapsed = time.perf_counter() - started
            REQUEST_COUNT.labels(endpoint=_route_label(request), status="500").inc()
            REQUEST_LATENCY.labels(endpoint=_route_label(request)).observe(elapsed)
            log.exception(
                "unhandled error",
                extra={"fields": {"request_id": request_id, "path": request.url.path}},
            )
            raise

        elapsed = time.perf_counter() - started
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Latency-Ms"] = f"{elapsed * 1000:.2f}"
        if request.url.path != "/metrics":
            REQUEST_COUNT.labels(
                endpoint=_route_label(request), status=str(response.status_code)
            ).inc()
            REQUEST_LATENCY.labels(endpoint=_route_label(request)).observe(elapsed)
        return response

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        """Liveness: 200 whenever the process can serve HTTP."""
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz(request: Request, response: Response) -> dict[str, Any]:
        """Readiness: 200 once an artifact is loaded, 503 with a reason before that."""
        pipeline: RankingPipeline = request.app.state.pipeline
        if not pipeline.ready:
            response.status_code = 503
            return {"status": "not_ready", "reason": "artifact not loaded"}
        return {
            "status": "ready",
            "model_version": pipeline.model_version,
            "uptime_s": round(time.time() - request.app.state.started_at, 1),
        }

    @app.get("/metrics")
    async def metrics() -> Response:
        """Prometheus exposition of every registered metric."""
        return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/v1/model")
    async def model_info(request: Request) -> dict[str, Any]:
        """Which model and artifact are serving, plus the cache backend in use."""
        pipeline: RankingPipeline = request.app.state.pipeline
        return {
            "model_version": pipeline.model_version,
            "artifact_version": pipeline.artifact_version,
            "loaded": pipeline.ready,
            "meta": pipeline.artifact_meta,
            "cache_backend": request.app.state.cache.backend,
        }

    @app.post("/v1/recommend", response_model=RecommendResponse)
    async def recommend(
        req: RecommendRequest, request: Request, response: Response
    ) -> RecommendResponse:
        """Return ranked recommendations for a user in a context.

        Order of operations: cache lookup, then the ranking pipeline, then the global
        popularity rung if the pipeline raises. Every response is logged for the
        feedback loop, and degraded ones carry ``fallback_reason``.
        """
        pipeline: RankingPipeline = request.app.state.pipeline
        cache: ResultCache = request.app.state.cache

        if not pipeline.ready:
            raise HTTPException(status_code=503, detail="no model artifact loaded")

        started = time.perf_counter()
        key = _cache_key(req, pipeline.model_version)
        cached = await cache.get(key)

        result: RecommendResult
        if cached is not None:
            CACHE_EVENTS.labels("hit").inc()
            result = RecommendResult(
                items=[RankedItem(**row) for row in cached["items"]],
                bucket=cached["bucket"],
                fallback_reason=cached.get("fallback_reason"),
            )
            cache_state = "hit"
        else:
            CACHE_EVENTS.labels("miss").inc()
            cache_state = "miss"
            try:
                result = pipeline.recommend(req.context, req.k, req.exclude_items)
            except Exception:
                # Bottom rung of the ladder: never fail a request we can answer.
                log.exception(
                    "pipeline failed; serving global popularity",
                    extra={"fields": {"request_id": request.state.request_id}},
                )
                result = pipeline.global_fallback(req.k, req.exclude_items)
            else:
                await cache.set(
                    key,
                    {
                        "items": [i.model_dump() for i in result.items],
                        "bucket": result.bucket,
                        "fallback_reason": result.fallback_reason,
                    },
                )

        elapsed_ms = (time.perf_counter() - started) * 1000
        RECOMMEND_LATENCY.observe(elapsed_ms / 1000)
        ITEMS_RETURNED.observe(len(result.items))
        if result.fallback_reason:
            FALLBACK_COUNT.labels(result.fallback_reason).inc()
            response.headers["X-Fallback"] = result.fallback_reason

        response.headers["X-Cache"] = cache_state
        response.headers["X-Bucket"] = result.bucket

        # The feedback log (DESIGN.md F7): every response, joinable to
        # impressions by request_id.
        log.info(
            "recommend",
            extra={
                "fields": {
                    "request_id": request.state.request_id,
                    "user_id": req.user_id,
                    "surface": req.context.surface,
                    "locale": req.context.locale,
                    "model_version": pipeline.model_version,
                    "bucket": result.bucket,
                    "fallback_reason": result.fallback_reason,
                    "cache": cache_state,
                    "items": [i.item_id for i in result.items],
                    "latency_ms": round(elapsed_ms, 3),
                }
            },
        )

        return RecommendResponse(
            request_id=request.state.request_id,
            model_version=pipeline.model_version,
            items=result.items,
            fallback_used=result.fallback_used,
            fallback_reason=result.fallback_reason,
            latency_ms=round(elapsed_ms, 3),
        )

    return app


app = create_app()
