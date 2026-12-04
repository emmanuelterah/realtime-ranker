"""HTTP API."""

from __future__ import annotations

import hashlib
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from ranker import __version__
from ranker.common.config import Settings
from ranker.common.logging import configure_logging, get_logger
from ranker.common.metrics import (
    CACHE_EVENTS,
    FALLBACK_COUNT,
    FEATURE_SOURCE,
    ITEMS_RETURNED,
    RECOMMEND_LATENCY,
)
from ranker.common.schemas import RankedItem, RecommendRequest, RecommendResponse
from ranker.online.store import UserFeatures
from ranker.ranking import model as ranking_model
from ranker.ranking.model import RankerArtifact, RankerArtifactError
from ranker.retrieval.artifact import ArtifactError, load, resolve
from ranker.retrieval.retriever import Retriever
from ranker.serving.cache import ResultCache, build_cache
from ranker.serving.middleware import ObserveMiddleware
from ranker.serving.online import OnlineFeatures, build_online_features
from ranker.serving.pipeline import (
    REASON_DEADLINE,
    REASON_NO_HISTORY,
    REASON_PIPELINE_ERROR,
    REASON_RANKER_ERROR,
    REASON_RANKER_SKIPPED,
    REASON_RETRIEVAL_ERROR,
    RankingPipeline,
    RecommendResult,
)
from ranker.serving.popularity import PopularityStore

RECOMMEND_PATH = "/v1/recommend"
# Degraded results that must not be cached, so the next request retries ranking.
FALLBACK_NOT_CACHED = frozenset(
    {
        REASON_DEADLINE,
        REASON_PIPELINE_ERROR,
        REASON_RETRIEVAL_ERROR,
        REASON_RANKER_ERROR,
        REASON_RANKER_SKIPPED,
    }
)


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


router = APIRouter()


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    """Load the artifacts and cache; close the cache on shutdown."""
    cfg: Settings = application.state.settings
    store = PopularityStore.load(cfg.popularity_path, allow_missing=cfg.allow_missing_artifact)
    cache = build_cache(cfg)
    retriever = load_retriever(cfg)
    pipeline = RankingPipeline(
        store,
        cfg.model_version,
        retriever,
        cfg.retrieval_candidates,
        load_ranker(cfg, retriever),
    )
    online = build_online_features(cfg, pipeline)
    if online is not None:
        await online.start()
    application.state.pipeline = pipeline
    application.state.online = online
    application.state.cache = cache
    application.state.started_at = time.time()
    if store.loaded:
        get_logger().info(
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
        get_logger().warning(
            "artifact missing; service will be unready",
            extra={"fields": {"path": str(cfg.popularity_path)}},
        )
    try:
        yield
    finally:
        await cache.close()
        if online is not None:
            await online.close()


def load_ranker(cfg: Settings, retriever: Retriever | None) -> RankerArtifact | None:
    """Load the ranker named by ``LATEST`` if it matches ``retriever``; ``None`` otherwise."""
    if retriever is None or not (cfg.ranker_dir / "LATEST").exists():
        get_logger().info("no ranker artifact; serving retrieval order")
        return None
    try:
        ranker = ranking_model.load(
            ranking_model.resolve(cfg.ranker_dir), retrieval_version=retriever.version
        )
    except (RankerArtifactError, OSError, ValueError, KeyError) as exc:
        get_logger().error(
            "ranker artifact rejected; serving retrieval order",
            extra={"fields": {"path": str(cfg.ranker_dir), "error": str(exc)}},
        )
        return None
    get_logger().info("ranker artifact loaded", extra={"fields": {"version": ranker.version}})
    return ranker


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI application."""
    cfg = settings or Settings()
    configure_logging(cfg.log_level)
    application = FastAPI(title="realtime-ranker", version=__version__, lifespan=lifespan)
    application.state.settings = cfg
    application.add_middleware(
        ObserveMiddleware, max_inflight=cfg.max_inflight, shed_paths=(RECOMMEND_PATH,)
    )
    application.include_router(router)
    return application


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness."""
    return {"status": "ok"}


@router.get("/readyz")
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


@router.get("/metrics")
async def metrics() -> Response:
    """Prometheus exposition of every registered metric."""
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@router.get("/v1/model")
async def model_info(request: Request) -> dict[str, Any]:
    """Which model and artifacts are serving, plus the cache backend in use."""
    pipeline: RankingPipeline = request.app.state.pipeline
    retrieval = ranker = None
    if pipeline.retriever:
        manifest = pipeline.retriever.artifact.manifest
        retrieval = {
            k: manifest.get(k)
            for k in ("version", "items", "users", "dim", "snapshot_id", "config_hash")
        }
    if pipeline.ranker:
        manifest = pipeline.ranker.manifest
        ranker = {
            k: manifest.get(k)
            for k in (
                "version",
                "retrieval_version",
                "snapshot_id",
                "config_hash",
                "best_iteration",
                "features",
            )
        }
    return {
        "model_version": pipeline.model_version,
        "artifact_version": pipeline.artifact_version,
        "loaded": pipeline.ready,
        "meta": pipeline.artifact_meta,
        "cache_backend": request.app.state.cache.backend,
        "retrieval": retrieval,
        "ranker": ranker,
        "features": request.app.state.online.info() if request.app.state.online else None,
    }


def _from_cache(cached: dict[str, Any]) -> RecommendResult:
    """Rebuild a result stored by ``_to_cache``."""
    return RecommendResult(
        items=[RankedItem(**row) for row in cached["items"]],
        bucket=cached["bucket"],
        fallback_reason=cached.get("fallback_reason"),
        candidate_count=cached.get("candidate_count", 0),
    )


def _to_cache(result: RecommendResult) -> dict[str, Any]:
    """JSON-safe form of a result."""
    return {
        "items": [i.model_dump() for i in result.items],
        "bucket": result.bucket,
        "fallback_reason": result.fallback_reason,
        "candidate_count": result.candidate_count,
    }


def _rank(
    pipeline: RankingPipeline,
    req: RecommendRequest,
    deadline: float,
    request: Request,
    user: UserFeatures | None,
) -> RecommendResult:
    """Pipeline result, or global popularity if the deadline has passed or the pipeline raises.

    The ranker runs only if at least ``ranker_budget_ms`` of the budget remains.
    """
    remaining_ms = (deadline - time.perf_counter()) * 1000
    if remaining_ms <= 0:
        return pipeline.global_fallback(req.k, req.exclude_items, REASON_DEADLINE)
    cfg: Settings = request.app.state.settings
    request_id = request.state.request_id
    try:
        return pipeline.recommend(
            req.context,
            req.k,
            req.exclude_items,
            req.user_id,
            allow_ranking=remaining_ms >= cfg.ranker_budget_ms,
            user=user,
        )
    except Exception:  # pylint: disable=broad-exception-caught
        get_logger().exception(
            "pipeline failed; serving global popularity",
            extra={"fields": {"request_id": request_id}},
        )
        return pipeline.global_fallback(req.k, req.exclude_items)


@router.post(RECOMMEND_PATH, response_model=RecommendResponse)
async def recommend(
    req: RecommendRequest, request: Request, response: Response
) -> RecommendResponse:
    """Ranked items from cache, else the pipeline; global popularity on error or deadline."""
    cfg: Settings = request.app.state.settings
    pipeline: RankingPipeline = request.app.state.pipeline
    cache: ResultCache = request.app.state.cache
    if not pipeline.ready:
        raise HTTPException(status_code=503, detail="no model artifact loaded")

    started = time.perf_counter()
    deadline = request.state.started + cfg.request_timeout_ms / 1000
    key = _cache_key(req, pipeline.model_version)
    cached = await cache.get(key)
    cache_ms = (time.perf_counter() - started) * 1000
    cache_state = "miss" if cached is None else "hit"
    CACHE_EVENTS.labels(cache_state).inc()

    online: OnlineFeatures | None = request.app.state.online
    feature_source: str | None = None
    features_ms = 0.0
    if cached is not None:
        result = _from_cache(cached)
    else:
        user = None
        if online is not None:
            features_started = time.perf_counter()
            user = await online.user(req.user_id)
            features_ms = (time.perf_counter() - features_started) * 1000
            feature_source = "online" if user else "artifact"
            FEATURE_SOURCE.labels(feature_source).inc()
        result = _rank(pipeline, req, deadline, request, user)
        # With online features a user's history can appear any second, so no_history is transient.
        transient = online is not None and result.fallback_reason == REASON_NO_HISTORY
        if (
            result.fallback_reason not in FALLBACK_NOT_CACHED
            and not transient
            and time.perf_counter() < deadline
        ):
            await cache.set(key, _to_cache(result))

    elapsed_ms = (time.perf_counter() - started) * 1000
    RECOMMEND_LATENCY.observe(elapsed_ms / 1000)
    ITEMS_RETURNED.observe(len(result.items))
    if result.fallback_reason:
        FALLBACK_COUNT.labels(result.fallback_reason).inc()
        response.headers["X-Fallback"] = result.fallback_reason
    response.headers["X-Cache"] = cache_state
    response.headers["X-Bucket"] = result.bucket

    get_logger().info(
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
                "features": feature_source,
                "items": [[i.item_id, i.score] for i in result.items],
                "cache_ms": round(cache_ms, 3),
                "features_ms": round(features_ms, 3),
                "rank_ms": round(elapsed_ms - cache_ms - features_ms, 3),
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


app = create_app()
