"""HTTP API."""

from __future__ import annotations

import hashlib
import time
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
)
from ranker.common.schemas import RankedItem, RecommendRequest, RecommendResponse
from ranker.retrieval.artifact import ArtifactError, load, resolve
from ranker.retrieval.retriever import Retriever
from ranker.serving.cache import ResultCache, build_cache
from ranker.serving.middleware import ObserveMiddleware
from ranker.serving.pipeline import (
    REASON_DEADLINE,
    REASON_PIPELINE_ERROR,
    REASON_RETRIEVAL_ERROR,
    RankingPipeline,
    RecommendResult,
)
from ranker.serving.popularity import PopularityStore

RECOMMEND_PATH = "/v1/recommend"
# Degraded results that must not be cached, so the next request retries ranking.
FALLBACK_NOT_CACHED = frozenset({REASON_DEADLINE, REASON_PIPELINE_ERROR, REASON_RETRIEVAL_ERROR})


def _cache_key(req: RecommendRequest, model_version: str) -> str:
    """Result-cache key for a request and model version."""
    excluded = ",".join(sorted(req.exclude_items))
    payload = (
        f"{req.user_id}|{req.context.surface}|{req.context.locale}|"
        f"{req.k}|{excluded}|{model_version}"
    )
    return "ranker:rec:" + hashlib.sha1(payload.encode("utf-8")).hexdigest()


def hash_user(user_id: str, salt: str) -> str:
    """Salted, truncated SHA-256 of ``user_id`` for logs."""
    return hashlib.sha256(f"{salt}:{user_id}".encode()).hexdigest()[:16]


def load_retriever(cfg: Settings) -> Retriever | None:
    """Load the retrieval artifact named by ``LATEST``; ``None`` if absent or invalid."""
    if not (cfg.retrieval_dir / "LATEST").exists():
        get_logger().info("no retrieval artifact; serving popularity only")
        return None
    try:
        artifact = load(resolve(cfg.retrieval_dir), ef_search=cfg.retrieval_ef_search)
    except (ArtifactError, OSError, ValueError, KeyError) as exc:
        get_logger().error(
            "retrieval artifact rejected; serving popularity only",
            extra={"fields": {"path": str(cfg.retrieval_dir), "error": str(exc)}},
        )
        return None
    get_logger().info(
        "retrieval artifact loaded",
        extra={"fields": {"version": artifact.version, "items": len(artifact.item_ids)}},
    )
    return Retriever(artifact, cfg.retrieval_history_len)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI application."""
    cfg = settings or Settings()
    configure_logging(cfg.log_level)
    log = get_logger()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        """Load the artifact and cache; close the cache on shutdown."""
        store = PopularityStore.load(cfg.popularity_path, allow_missing=cfg.allow_missing_artifact)
        cache = build_cache(cfg)

        app.state.settings = cfg
        app.state.pipeline = RankingPipeline(
            store, cfg.model_version, load_retriever(cfg), cfg.retrieval_candidates
        )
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

    app.add_middleware(
        ObserveMiddleware, max_inflight=cfg.max_inflight, shed_paths=(RECOMMEND_PATH,)
    )

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        """Liveness."""
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz(request: Request, response: Response) -> dict[str, Any]:
        """Readiness: 503 until an artifact is loaded."""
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
            "retrieval": (
                {
                    k: pipeline.retriever.artifact.manifest.get(k)
                    for k in ("version", "items", "users", "dim", "snapshot_id", "config_hash")
                }
                if pipeline.retriever
                else None
            ),
        }

    @app.post(RECOMMEND_PATH, response_model=RecommendResponse)
    async def recommend(
        req: RecommendRequest, request: Request, response: Response
    ) -> RecommendResponse:
        """Ranked items from cache, else the pipeline; global popularity on error or deadline."""
        pipeline: RankingPipeline = request.app.state.pipeline
        cache: ResultCache = request.app.state.cache

        if not pipeline.ready:
            raise HTTPException(status_code=503, detail="no model artifact loaded")

        started = time.perf_counter()
        deadline = request.state.started + cfg.request_timeout_ms / 1000
        key = _cache_key(req, pipeline.model_version)
        cached = await cache.get(key)
        cache_ms = (time.perf_counter() - started) * 1000

        result: RecommendResult
        if cached is not None:
            CACHE_EVENTS.labels("hit").inc()
            result = RecommendResult(
                items=[RankedItem(**row) for row in cached["items"]],
                bucket=cached["bucket"],
                fallback_reason=cached.get("fallback_reason"),
                candidate_count=cached.get("candidate_count", 0),
            )
            cache_state = "hit"
        else:
            CACHE_EVENTS.labels("miss").inc()
            cache_state = "miss"
            if time.perf_counter() >= deadline:
                result = pipeline.global_fallback(req.k, req.exclude_items, REASON_DEADLINE)
            else:
                try:
                    result = pipeline.recommend(req.context, req.k, req.exclude_items, req.user_id)
                except Exception:
                    log.exception(
                        "pipeline failed; serving global popularity",
                        extra={"fields": {"request_id": request.state.request_id}},
                    )
                    result = pipeline.global_fallback(req.k, req.exclude_items)
            if result.fallback_reason not in FALLBACK_NOT_CACHED and time.perf_counter() < deadline:
                await cache.set(
                    key,
                    {
                        "items": [i.model_dump() for i in result.items],
                        "bucket": result.bucket,
                        "fallback_reason": result.fallback_reason,
                        "candidate_count": result.candidate_count,
                    },
                )

        elapsed_ms = (time.perf_counter() - started) * 1000
        rank_ms = elapsed_ms - cache_ms
        RECOMMEND_LATENCY.observe(elapsed_ms / 1000)
        ITEMS_RETURNED.observe(len(result.items))
        if result.fallback_reason:
            FALLBACK_COUNT.labels(result.fallback_reason).inc()
            response.headers["X-Fallback"] = result.fallback_reason

        response.headers["X-Cache"] = cache_state
        response.headers["X-Bucket"] = result.bucket

        log.info(
            "recommend",
            extra={
                "fields": {
                    "request_id": request.state.request_id,
                    "user_hash": hash_user(req.user_id, cfg.log_user_salt),
                    "surface": req.context.surface,
                    "device": req.context.device,
                    "locale": req.context.locale,
                    "model_version": pipeline.model_version,
                    "bucket": result.bucket,
                    "candidate_count": result.candidate_count,
                    "fallback_used": result.fallback_used,
                    "fallback_reason": result.fallback_reason,
                    "cache": cache_state,
                    "items": [[i.item_id, i.score] for i in result.items],
                    "cache_ms": round(cache_ms, 3),
                    "rank_ms": round(rank_ms, 3),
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
