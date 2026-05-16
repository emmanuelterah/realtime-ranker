"""HTTP API.

Endpoints:
    GET  /healthz      liveness
    GET  /readyz       readiness (503 until an artifact is loaded)
    GET  /metrics      Prometheus
    GET  /v1/model     model + artifact metadata
    POST /v1/recommend ranking

Every response carries ``X-Request-ID``, ``X-Latency-Ms`` and ``X-Cache``.
"""

from __future__ import annotations

import hashlib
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
    ITEMS_RETURNED,
    RECOMMEND_LATENCY,
    REQUEST_COUNT,
    REQUEST_LATENCY,
)
from ranker.common.schemas import RankedItem, RecommendRequest, RecommendResponse
from ranker.serving.cache import ResultCache, build_cache
from ranker.serving.pipeline import RankingPipeline
from ranker.serving.popularity import PopularityStore


def _route_label(request: Request) -> str:
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    return str(path) if path else "unmatched"


def _cache_key(req: RecommendRequest, model_version: str) -> str:
    excluded = ",".join(sorted(req.exclude_items))
    payload = (
        f"{req.user_id}|{req.context.surface}|{req.context.locale}|"
        f"{req.k}|{excluded}|{model_version}"
    )
    return "ranker:rec:" + hashlib.sha1(payload.encode("utf-8")).hexdigest()


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or Settings()
    configure_logging(cfg.log_level)
    log = get_logger()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        store = PopularityStore.load(
            cfg.popularity_path, allow_missing=cfg.allow_missing_artifact
        )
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
        yield

    app = FastAPI(title="realtime-ranker", version=__version__, lifespan=lifespan)

    @app.middleware("http")
    async def observe(request: Request, call_next):
        request_id = request.headers.get("X-Request-ID") or f"req_{uuid.uuid4().hex}"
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
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz(request: Request, response: Response) -> dict[str, Any]:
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
        return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/v1/model")
    async def model_info(request: Request) -> dict[str, Any]:
        pipeline: RankingPipeline = request.app.state.pipeline
        store = pipeline._store
        return {
            "model_version": pipeline.model_version,
            "artifact_version": store.version,
            "loaded": store.loaded,
            "meta": store.meta,
        }

    @app.post("/v1/recommend", response_model=RecommendResponse)
    async def recommend(
        req: RecommendRequest, request: Request, response: Response
    ) -> RecommendResponse:
        pipeline: RankingPipeline = request.app.state.pipeline
        cache: ResultCache = request.app.state.cache

        if not pipeline.ready:
            raise HTTPException(status_code=503, detail="no model artifact loaded")

        started = time.perf_counter()
        key = _cache_key(req, pipeline.model_version)
        cached = cache.get(key)

        if cached is not None:
            CACHE_EVENTS.labels("hit").inc()
            items = [RankedItem(**row) for row in cached["items"]]
            bucket = cached["bucket"]
            cache_state = "hit"
        else:
            CACHE_EVENTS.labels("miss").inc()
            items, bucket = pipeline.recommend(req.context, req.k, req.exclude_items)
            cache.set(key, {"items": [i.model_dump() for i in items], "bucket": bucket})
            cache_state = "miss"

        elapsed_ms = (time.perf_counter() - started) * 1000
        RECOMMEND_LATENCY.observe(elapsed_ms / 1000)
        ITEMS_RETURNED.observe(len(items))

        response.headers["X-Cache"] = cache_state
        response.headers["X-Bucket"] = bucket

        return RecommendResponse(
            request_id=request.state.request_id,
            model_version=pipeline.model_version,
            items=items,
            fallback_used=bucket == "empty",
            latency_ms=round(elapsed_ms, 3),
        )

    return app


app = create_app()
