"""Train the ranker on a whole snapshot and write the serving artifact.

    python -m ranker.training.build_ranker --root data/offline --config configs/ranking.yaml

The retrieval artifact under ``--retrieval`` must come from the same snapshot
and two-tower settings; the ranker is tied to its version.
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
from ranker.retrieval import artifact as retrieval_artifact
from ranker.retrieval.retriever import Retriever
from ranker.training.baselines import PopularityModel
from ranker.training.config import EvalConfig, fingerprint
from ranker.training.dataset import build_dataset
from ranker.training.ranker import RankerModel, build_codes

ROUND_TRIP_USERS = 50


def round_trip_check(saved: RankerArtifact, loaded: RankerArtifact, retriever: Retriever) -> float:
    """Max abs score difference between the in-memory and reloaded ranker on sample users."""
    users = sorted(retriever.artifact.histories.users)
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
    parser.add_argument("--retrieval", type=Path, default=Path("artifacts/retrieval"))
    parser.add_argument("--out", type=Path, default=Path("artifacts/ranker"))
    args = parser.parse_args(argv)

    cfg = EvalConfig.load(args.config)
    snapshot_dir = resolve_snapshot(args.root, args.snapshot)
    manifest = verify_snapshot(snapshot_dir)
    retrieval = retrieval_artifact.load(retrieval_artifact.resolve(args.retrieval))
    if retrieval.manifest.get("snapshot_id") != manifest.snapshot_id:
        raise SystemExit(
            f"retrieval artifact {retrieval.version} was built from another snapshot; "
            "run build_retrieval first"
        )
    if retrieval.manifest.get("two_tower_hash") != fingerprint(cfg.two_tower):
        raise SystemExit(
            f"retrieval artifact {retrieval.version} was trained with other two-tower "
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
    )
    trained = model.fit_ranker(events, cutoff)
    artifact = RankerArtifact(
        version=f"ranker-{manifest.snapshot_id[:8]}-{cfg.hash[:8]}",
        booster=trained.booster,
        calibrator=trained.calibrator,
        state=FeatureState.build(events, dataset.impressions_before(cutoff), cutoff),
        codes=build_codes(events, categories),
        categories=categories,
        manifest={
            "snapshot_id": manifest.snapshot_id,
            "config_hash": cfg.hash,
            "retrieval_version": retrieval.version,
            "trained_through": end.isoformat(),
            "best_iteration": trained.diagnostics["best_iteration"],
            "features": cfg.ranker.features,
            "diagnostics": trained.diagnostics,
        },
    )
    directory = artifact.save(args.out)
    loaded = load(directory, retrieval_version=retrieval.version)
    worst = round_trip_check(artifact, loaded, Retriever(retrieval, cfg.two_tower.history_len))
    print(f"wrote {directory}")
    print(f"  version          {loaded.version}")
    print(f"  retrieval        {retrieval.version}")
    print(f"  best iteration   {trained.diagnostics['best_iteration']}")
    print(f"  valid NDCG@10    {trained.diagnostics['valid_ndcg@10']}")
    print(f"  round trip       {worst:.1e}")


if __name__ == "__main__":
    main()
