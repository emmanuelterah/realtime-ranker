"""Train the ranker on a whole snapshot and write the serving artifact.

    python -m ranker.training.build_ranker --root data/offline --config configs/ranking.yaml

``--source`` picks the candidate model (two-tower or ALS). Its artifact under
``--retrieval`` must come from the same snapshot and model settings; the ranker
is tied to its source and version.
"""

from __future__ import annotations

import argparse
import dataclasses
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np

from ranker.common.schemas import RequestContext
from ranker.data.catalog import load_categories
from ranker.offline.snapshot import resolve_snapshot, verify_snapshot
from ranker.ranking.features import FeatureState, RequestFeatures
from ranker.ranking.model import RankerArtifact, load
from ranker.retrieval import als
from ranker.retrieval import artifact as retrieval_artifact
from ranker.retrieval.retriever import CandidateRetriever, Retriever
from ranker.training.baselines import PopularityModel
from ranker.training.config import EvalConfig, fingerprint
from ranker.training.dataset import build_dataset
from ranker.training.ranker import CANDIDATE_SOURCES, RankerModel, build_codes

ROUND_TRIP_USERS = 50


def round_trip_check(
    saved: RankerArtifact, loaded: RankerArtifact, retriever: CandidateRetriever
) -> float:
    """Max abs score difference between the in-memory and reloaded ranker on sample users."""
    users = retriever.users
    rng = random.Random(0)
    worst = 0.0
    when = datetime.fromtimestamp(saved.state.as_of, UTC)
    for user in rng.sample(users, min(ROUND_TRIP_USERS, len(users))):
        hits = retriever.retrieve(user, RequestContext(), 100) or []
        cands = [(i, s, r) for r, (i, s) in enumerate(hits, start=1)]
        req = RequestFeatures(
            user,
            "home_feed",
            "en-US",
            "mobile",
            when,
            tuple(retriever.history_items(user)),
        )
        a, b = saved.raw_scores(req, cands), loaded.raw_scores(req, cands)
        if a.size:
            worst = max(worst, float(np.abs(a - b).max()))
    if worst > 1e-9:
        raise SystemExit(f"ranker round trip changed scores: max abs diff {worst:.2e}")
    return worst


def main(argv: list[str] | None = None) -> None:
    """CLI: train on the snapshot, write the artifact, and verify it reloads identically."""
    parser = argparse.ArgumentParser(description="Build the ranker artifact")
    parser.add_argument("--root", type=Path, default=Path("data/offline"))
    parser.add_argument("--snapshot", default=None)
    parser.add_argument("--config", type=Path, default=Path("configs/ranking.yaml"))
    parser.add_argument("--catalog", type=Path, default=Path("data/catalog.json"))
    parser.add_argument("--source", choices=CANDIDATE_SOURCES, default="two_tower")
    parser.add_argument(
        "--retrieval",
        type=Path,
        default=None,
        help="candidate artifact root (default: artifacts/retrieval, or artifacts/als)",
    )
    parser.add_argument("--out", type=Path, default=Path("artifacts/ranker"))
    args = parser.parse_args(argv)

    cfg = EvalConfig.load(args.config)
    snapshot_dir = resolve_snapshot(args.root, args.snapshot)
    manifest = verify_snapshot(snapshot_dir)
    history_len = cfg.two_tower.history_len
    retriever: CandidateRetriever
    if args.source == "als":
        root = args.retrieval or Path("artifacts/als")
        retriever = als.AlsRetriever(als.load(als.resolve(root)), history_len)
        hash_key, settings_hash, builder = "als_hash", fingerprint(cfg.als), "build_als"
    else:
        root = args.retrieval or Path("artifacts/retrieval")
        tt = retrieval_artifact.load(retrieval_artifact.resolve(root))
        retriever = Retriever(tt, history_len)
        hash_key, settings_hash = "two_tower_hash", fingerprint(cfg.two_tower)
        builder = "build_retrieval"
    if retriever.manifest.get("snapshot_id") != manifest.snapshot_id:
        raise SystemExit(
            f"candidate artifact {retriever.version} was built from another snapshot; "
            f"run {builder} first"
        )
    if retriever.manifest.get(hash_key) != settings_hash:
        raise SystemExit(
            f"candidate artifact {retriever.version} was trained with other {args.source} "
            f"settings than {args.config}; the ranker would learn on different candidates"
        )

    # Production artifact: no users are held out.
    build_cfg = dataclasses.replace(
        cfg, splits=dataclasses.replace(cfg.splits, cold_user_fraction=0.0)
    )
    dataset = build_dataset(snapshot_dir, build_cfg)
    end = dataset.con.sql("SELECT max(ts) FROM ev").fetchall()[0][0]
    cutoff = end + timedelta(microseconds=1)
    events = dataset.fit_events(cutoff)

    categories = load_categories(args.catalog)

    model = RankerModel(
        build_cfg,
        dataset.catalog(),
        categories,
        dataset,
        PopularityModel(build_cfg, use_context=True),
        candidate_source=args.source,
    )
    trained = model.fit_ranker(events, cutoff)
    artifact = RankerArtifact(
        version=f"{'ranker_als' if args.source == 'als' else 'ranker'}-"
        f"{manifest.snapshot_id[:8]}-{cfg.hash[:8]}",
        booster=trained.booster,
        calibrator=trained.calibrator,
        state=FeatureState.build(events, dataset.impressions_before(cutoff), cutoff),
        codes=build_codes(events, categories),
        categories=categories,
        manifest={
            "snapshot_id": manifest.snapshot_id,
            "config_hash": cfg.hash,
            "candidate_source": args.source,
            "category_decay": cfg.diversity.decay_for(args.source) if cfg.diversity else 1.0,
            "retrieval_version": retriever.version,
            "trained_through": end.isoformat(),
            "trees": trained.diagnostics["trees"],
            "features": cfg.ranker.features,
            "diagnostics": trained.diagnostics,
        },
        drift=trained.reference,
    )
    directory = artifact.save(args.out)
    loaded = load(directory, retrieval_version=retriever.version, source=args.source)
    worst = round_trip_check(artifact, loaded, retriever)
    print(f"wrote {directory}")
    print(f"  version          {loaded.version}")
    print(f"  candidates       {args.source} {retriever.version}")
    print(f"  trees            {trained.diagnostics['trees']}")
    print(f"  valid NDCG@10    {trained.diagnostics['valid_ndcg@10']}")
    print(f"  round trip       {worst:.1e}")


if __name__ == "__main__":
    main()
