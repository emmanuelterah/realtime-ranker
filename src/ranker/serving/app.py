"""HTTP API."""

from __future__ import annotations

import asyncio
import hashlib
import socket
import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, FastAPI, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from ranker import __version__
from ranker.common.canary import FAMILY, CanarySpec
from ranker.common.config import Settings
from ranker.common.logging import SegmentHandler, configure_logging, flush_logging, get_logger
from ranker.common.metrics import (
    ARTIFACT_DATA_TIME,
    CACHE_EVENTS,
    CANARY_LATENCY,
    CANARY_REQUESTS,
    FALLBACK_COUNT,
    FEATURE_SOURCE,
    ITEMS_RETURNED,
    MODEL_INFO,
    RECOMMEND_LATENCY,
)
from ranker.common.schemas import RankedItem, RecommendRequest, RecommendResponse
from ranker.online.store import UserFeatures
from ranker.ranking import model as ranking_model
from ranker.ranking.model import RankerArtifact, RankerArtifactError
from ranker.retrieval import als
from ranker.retrieval.artifact import ArtifactError, load, resolve
from ranker.retrieval.retriever import CandidateRetriever, Retriever
from ranker.serving.cache import ResultCache, build_cache
from ranker.serving.canary import Canary, CanaryController, Variant
from ranker.serving.drift import DriftMonitor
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
from ranker.serving.probation import GuardCriteria
from ranker.serving.reload import ModelReloader, pointer, versions
from ranker.serving.shadow import ShadowCriteria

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


def _cache_key(req: RecommendRequest, serving_identity: str) -> str:
    """Result-cache key for a request and everything about the serving pipeline that can
    change the returned list."""
    excluded = ",".join(sorted(req.exclude_items))
    payload = (
        f"{req.user_id}|{req.context.surface}|{req.context.locale}|{req.context.device}|"
        f"{req.k}|{excluded}|{serving_identity}"
    )
    return "ranker:rec:" + hashlib.sha1(payload.encode("utf-8")).hexdigest()


def _serving_identity(pipeline: RankingPipeline, variant: Variant) -> str:
    """The loaded artifacts, parameters and variant that determine a served list."""
    retriever = pipeline.retriever
    ranker = pipeline.ranker
    return "|".join(
        (
            pipeline.model_version,
            pipeline.artifact_version if pipeline.ready else "",
            f"{retriever.name}:{retriever.version}" if retriever else "",
            ranker.version if ranker else "",
            f"{pipeline.category_decay:.17g}",
            str(pipeline.candidates),
            "+".join(variant),
        )
    )


def hash_user(user_id: str, salt: str) -> str:
    """Salted, truncated SHA-256 of ``user_id`` for logs."""
    return hashlib.sha256(f"{salt}:{user_id}".encode()).hexdigest()[:16]


def _load_source(
    cfg: Settings, source: str, version: str | None = None
) -> CandidateRetriever | None:
    """The ``source`` retriever from its artifact root, at ``version`` if given, else at
    ``LATEST``; ``None`` if absent or invalid."""
    root = cfg.als_dir if source == "als" else cfg.retrieval_dir
    if version is None and not (root / "LATEST").exists():
        get_logger().info("no candidate artifact", extra={"fields": {"source": source}})
        return None
    try:
        retriever: CandidateRetriever
        if source == "als":
            directory = root / version if version else als.resolve(root)
            retriever = als.AlsRetriever(als.load(directory), cfg.retrieval_history_len)
        else:
            directory = root / version if version else resolve(root)
            artifact = load(directory, ef_search=cfg.retrieval_ef_search)
            retriever = Retriever(artifact, cfg.retrieval_history_len)
    except (ArtifactError, OSError, ValueError, KeyError) as exc:
        get_logger().error(
            "candidate artifact rejected",
            extra={"fields": {"source": source, "path": str(root), "error": str(exc)}},
        )
        return None
    get_logger().info(
        "candidate artifact loaded",
        extra={"fields": {"source": source, "version": retriever.version}},
    )
    return retriever


def load_retriever(
    cfg: Settings, pins: Mapping[str, str] | None = None
) -> CandidateRetriever | None:
    """The candidate source selected by ``pins``: a pinned retriever kind loads only that
    source at its pinned version; a pinned ranker kind selects its source at ``LATEST``;
    with no artifact pin, the configured source then the other one. A pinned artifact that
    fails to load returns ``None``: pins never fall back to another source. ``None`` means
    popularity only."""
    pins = pins or {}
    retrievers = [kind for kind in ("retrieval", "als") if kind in pins]
    rankers = [kind for kind in ("ranker", "ranker_als") if kind in pins]
    families = {FAMILY[kind] for kind in pins if kind in FAMILY}
    if len(retrievers) > 1 or len(rankers) > 1 or len(families) > 1:
        get_logger().error(
            "invalid candidate artifact pins; serving popularity only",
            extra={"fields": {"pins": dict(pins)}},
        )
        return None
    if retrievers:
        kind = retrievers[0]
        source = "als" if kind == "als" else "two_tower"
        return _load_source(cfg, source, pins[kind])
    if rankers:
        kind = rankers[0]
        source = "als" if kind == "ranker_als" else "two_tower"
        return _load_source(cfg, source)
    preferred = cfg.candidate_source
    for source in (preferred, "als" if preferred == "two_tower" else "two_tower"):
        retriever = _load_source(cfg, source)
        if retriever is not None:
            if source != preferred:
                get_logger().warning(
                    "serving the fallback candidate source",
                    extra={"fields": {"configured": preferred, "serving": source}},
                )
            return retriever
    get_logger().info("no candidate artifact; serving popularity only")
    return None


def build_drift(cfg: Settings, ranker: RankerArtifact | None) -> DriftMonitor | None:
    """A drift monitor for ``ranker`` if it carries a reference and ``drift_window_s`` > 0."""
    if ranker is None or ranker.drift is None or cfg.drift_window_s <= 0:
        return None
    return DriftMonitor(
        ranker.drift, cfg.drift_window_s, cfg.drift_min_requests, cfg.drift_sample_every
    )


def _timestamp(value: object) -> float | None:
    """Epoch seconds of an ISO 8601 string (naive means UTC); ``None`` if absent or invalid."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).timestamp()


def record_data_times(pipeline: RankingPipeline) -> dict[str, float]:
    """Set the artifact data-time gauge for each loaded artifact and return the values."""
    times = {
        "popularity": _timestamp(pipeline.artifact_meta.get("as_of")),
        "retrieval": (
            _timestamp(pipeline.retriever.manifest.get("trained_through"))
            if pipeline.retriever
            else None
        ),
        "ranker": (
            _timestamp(pipeline.ranker.manifest.get("trained_through")) if pipeline.ranker else None
        ),
    }
    present = {name: ts for name, ts in times.items() if ts is not None}
    for name, ts in present.items():
        ARTIFACT_DATA_TIME.labels(name).set(ts)
    return present


router = APIRouter()


def build_pipeline(cfg: Settings, pins: Mapping[str, str] | None = None) -> RankingPipeline:
    """A pipeline over the artifacts on disk now, with the versions in ``pins`` in place of
    ``LATEST``, without a drift monitor."""
    pins = pins or {}
    store = PopularityStore.load(cfg.popularity_path, allow_missing=cfg.allow_missing_artifact)
    retriever = load_retriever(cfg, pins)
    ranker_kind = "ranker_als" if retriever is not None and retriever.name == "als" else "ranker"
    return RankingPipeline(
        store,
        cfg.model_version,
        retriever,
        cfg.retrieval_candidates,
        load_ranker(cfg, retriever, pins.get(ranker_kind)),
        category_decay=cfg.category_decay,
    )


def build_variant(
    cfg: Settings,
    pins: Mapping[str, str],
    params: Mapping[str, float],
    cache: dict[Any, Any],
) -> RankingPipeline:
    """A pipeline for an experiment variant: ``pins`` in place of ``LATEST`` and ``params``
    in place of settings, sharing artifacts loaded for other variants through ``cache``."""
    if "popularity" not in cache:
        cache["popularity"] = PopularityStore.load(
            cfg.popularity_path, allow_missing=cfg.allow_missing_artifact
        )
    pin_key = tuple(sorted(pins.items()))
    key = ("retriever", pin_key)
    if key not in cache:
        cache[key] = load_retriever(cfg, pins)
    retriever = cache[key]
    ranker_kind = "ranker_als" if retriever is not None and retriever.name == "als" else "ranker"
    ranker_key = ("ranker", key, pin_key)
    if ranker_key not in cache:
        cache[ranker_key] = load_ranker(cfg, retriever, pins.get(ranker_kind))
    decay = params.get("category_decay", cfg.category_decay)
    return RankingPipeline(
        cache["popularity"],
        cfg.model_version,
        retriever,
        int(params.get("retrieval_candidates", cfg.retrieval_candidates)),
        cache[ranker_key],
        category_decay=decay,
    )


def shadow_criteria(cfg: Settings) -> ShadowCriteria | None:
    """The shadow trial a reloaded candidate must pass; ``None`` if ``shadow_requests`` is 0."""
    if cfg.shadow_requests <= 0:
        return None
    return ShadowCriteria(
        requests=cfg.shadow_requests,
        sample_every=cfg.shadow_sample_every,
        min_overlap=cfg.shadow_min_overlap,
        max_score_psi=cfg.shadow_max_score_psi,
        max_error_rate=cfg.shadow_max_error_rate,
        max_p99_ms=cfg.shadow_max_p99_ms,
        timeout_s=cfg.shadow_timeout_s,
    )


def guard_criteria(cfg: Settings) -> GuardCriteria | None:
    """The probation swapped-in models serve under; ``None`` if ``rollback_probation_s`` is 0."""
    if cfg.rollback_probation_s <= 0:
        return None
    return GuardCriteria(
        probation_s=cfg.rollback_probation_s,
        min_requests=cfg.rollback_min_requests,
        max_error_rate=cfg.rollback_max_error_rate,
        max_degraded_increase=cfg.rollback_max_degraded_increase,
        max_p99_ratio=cfg.rollback_max_p99_ratio,
        min_p99_ms=cfg.rollback_min_p99_ms,
        min_lag_ms=cfg.rollback_min_lag_ms,
        lag_after_s=cfg.rollback_lag_after_s,
        baseline_requests=cfg.rollback_baseline_requests,
    )


def install(application: FastAPI, pipeline: RankingPipeline) -> None:
    """Make ``pipeline`` the one requests use: attach its drift monitor and the online
    features, record its data times and versions, then swap it in."""
    cfg: Settings = application.state.settings
    pipeline.drift = build_drift(cfg, pipeline.ranker)
    record_data_times(pipeline)
    MODEL_INFO.clear()
    for component, version in versions(pipeline).items():
        if version is not None:
            MODEL_INFO.labels(component, version).set(1)
    online: OnlineFeatures | None = application.state.online
    if online is not None:
        online.attach(pipeline)
    application.state.pipeline = pipeline


def promoted(cfg: Settings, spec: CanarySpec) -> bool:
    """True if every version the experiment ``spec`` pins is what its root's ``LATEST``
    names."""
    roots = {
        "retrieval": cfg.retrieval_dir,
        "als": cfg.als_dir,
        "ranker": cfg.ranker_dir,
        "ranker_als": cfg.als_ranker_dir,
    }
    return all(pointer(roots[kind]) == version for kind, version in spec.versions.items())


def install_canary(application: FastAPI, canary: Canary | None) -> None:
    """Serve ``canary``'s variants (``None``: no experiments), keeping their item features
    current."""
    online: OnlineFeatures | None = application.state.online
    if online is not None:
        online.follow(list(canary.pipelines.values()) if canary else [])
    application.state.canary = canary


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    """Load the artifacts and cache, start feature refresh and hot reload; stop them, close
    the cache and finish the open request-log segment on shutdown."""
    cfg: Settings = application.state.settings
    cache = build_cache(cfg)
    application.state.online = None
    install(application, build_pipeline(cfg))
    pipeline: RankingPipeline = application.state.pipeline
    store = pipeline.store
    online = build_online_features(cfg, pipeline)
    if online is not None:
        await online.start()
    application.state.online = online
    application.state.canary = None
    canaries = CanaryController(
        cfg.canary_path,
        lambda pins, params, cache: build_variant(cfg, pins, params, cache),
        lambda: application.state.pipeline,
        lambda canary: install_canary(application, canary),
        interval_s=cfg.reload_interval_s,
        promoted=lambda spec: promoted(cfg, spec),
    )
    await asyncio.to_thread(canaries.load_now)
    canaries.start()
    application.state.canaries = canaries
    reloader = None
    if cfg.reload_interval_s > 0:
        reloader = ModelReloader(
            cfg,
            lambda: build_pipeline(cfg),
            lambda: application.state.pipeline,
            lambda candidate: install(application, candidate),
            shadow_criteria(cfg),
            guard_criteria(cfg),
        )
        reloader.start()
    application.state.reloader = reloader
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
        await canaries.close()
        if reloader is not None:
            await reloader.close()
        await cache.close()
        if online is not None:
            await online.close()
        segments = application.state.segments
        if segments is not None:
            flush_logging()
            segments.close()


def load_ranker(
    cfg: Settings, retriever: CandidateRetriever | None, version: str | None = None
) -> RankerArtifact | None:
    """Load the ranker for ``retriever``'s source, at ``version`` if given, else at
    ``LATEST``, if it was trained on that source and version; ``None`` otherwise."""
    if retriever is None:
        return None
    root = cfg.als_ranker_dir if retriever.name == "als" else cfg.ranker_dir
    if version is None and not (root / "LATEST").exists():
        get_logger().info("no ranker artifact; serving retrieval order")
        return None
    try:
        ranker = ranking_model.load(
            root / version if version else ranking_model.resolve(root),
            retrieval_version=retriever.version,
            source=retriever.name,
        )
    except (RankerArtifactError, OSError, ValueError, KeyError) as exc:
        get_logger().error(
            "ranker artifact rejected; serving retrieval order",
            extra={"fields": {"path": str(root), "error": str(exc)}},
        )
        return None
    get_logger().info("ranker artifact loaded", extra={"fields": {"version": ranker.version}})
    return ranker


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI application."""
    cfg = settings or Settings()
    segments = (
        SegmentHandler(
            Path(cfg.serve_log_dir),
            socket.gethostname(),
            max_age_s=cfg.serve_log_segment_s,
            max_bytes=cfg.serve_log_segment_bytes,
        )
        if cfg.serve_log_dir
        else None
    )
    configure_logging(cfg.log_level, segments)
    application = FastAPI(title="realtime-ranker", version=__version__, lifespan=lifespan)
    application.state.settings = cfg
    application.state.segments = segments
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
        manifest = pipeline.retriever.manifest
        retrieval = {
            "source": pipeline.retriever.name,
            "configured_source": request.app.state.settings.candidate_source,
            **{
                k: manifest.get(k)
                for k in (
                    "version",
                    "items",
                    "users",
                    "dim",
                    "factors",
                    "snapshot_id",
                    "trained_through",
                )
            },
            "config_hash": manifest.get("config_hash"),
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
                "trees",
                "features",
                "trained_through",
            )
        }
        ranker["candidate_source"] = ranking_model.candidate_source(manifest)
        ranker["category_decay"] = pipeline.category_decay
        ranker["drift"] = pipeline.drift.info() if pipeline.drift else None
    return {
        "model_version": pipeline.model_version,
        "artifact_version": pipeline.artifact_version,
        "loaded": pipeline.ready,
        "meta": pipeline.artifact_meta,
        "cache_backend": request.app.state.cache.backend,
        "retrieval": retrieval,
        "ranker": ranker,
        "features": request.app.state.online.info() if request.app.state.online else None,
        "reload": request.app.state.reloader.info() if request.app.state.reloader else None,
        "canary": request.app.state.canaries.info(),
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


def _arm(request: Request, user_id: str) -> tuple[RankingPipeline, Variant, dict[str, str]]:
    """The pipeline that serves ``user_id``, the variant (the experiments whose candidate
    arm it is in; empty for control) and its arm in each experiment. Raises 503 if no
    model is loaded."""
    pipeline: RankingPipeline = request.app.state.pipeline
    if not pipeline.ready:
        raise HTTPException(status_code=503, detail="no model artifact loaded")
    canary: Canary | None = request.app.state.canary
    if canary is None:
        return pipeline, (), {}
    return canary.route(user_id, pipeline)


def _count_arms(
    arms: dict[str, str], result: RecommendResult, elapsed_ms: float, response: Response
) -> None:
    """Count a request in each experiment it is in, and name its arms in a header."""
    for experiment, arm in arms.items():
        CANARY_REQUESTS.labels(experiment, arm, result.fallback_reason or "none").inc()
        CANARY_LATENCY.labels(experiment, arm).observe(elapsed_ms / 1000)
    response.headers["X-Arm"] = ",".join(f"{e}={a}" for e, a in sorted(arms.items()))


@router.post(RECOMMEND_PATH, response_model=RecommendResponse)
async def recommend(
    req: RecommendRequest, request: Request, response: Response, background: BackgroundTasks
) -> RecommendResponse:
    """Ranked items from cache, else the pipeline; global popularity on error or deadline.

    While experiments run, a user in candidate arms is served by that variant's pipeline.
    A freshly ranked, undegraded control response may also be ranked by a shadow candidate
    after it is sent; every freshly ranked control one is recorded for reload probation.
    """
    cfg: Settings = request.app.state.settings
    cache: ResultCache = request.app.state.cache
    reloader: ModelReloader | None = request.app.state.reloader
    pipeline, variant, arms = _arm(request, req.user_id)

    started = time.perf_counter()
    deadline = request.state.started + cfg.request_timeout_ms / 1000
    key = _cache_key(req, _serving_identity(pipeline, variant))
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
        trial = reloader.trial if reloader and not variant else None
        if (
            trial is not None
            and result.fallback_reason not in FALLBACK_NOT_CACHED
            and trial.wants()
        ):
            background.add_task(
                trial.observe, req.context, req.k, req.exclude_items, req.user_id, user, result
            )

    elapsed_ms = (time.perf_counter() - started) * 1000
    RECOMMEND_LATENCY.observe(elapsed_ms / 1000)
    if cached is None and reloader is not None and not variant:
        reloader.observe(pipeline.model_version, result.fallback_reason, elapsed_ms)
    if arms:
        _count_arms(arms, result, elapsed_ms, response)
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
                "arms": arms or None,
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
