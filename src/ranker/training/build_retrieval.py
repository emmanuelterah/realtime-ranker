"""Train the two-tower model on a whole snapshot and write the serving artifact.

python -m ranker.training.build_retrieval --root data/offline --config configs/retrieval.yaml
"""

from __future__ import annotations

import argparse
import json
from datetime import timedelta
from pathlib import Path

import numpy as np
import torch

from ranker.offline.snapshot import resolve_snapshot, verify_snapshot
from ranker.retrieval.artifact import RetrievalArtifact, load
from ranker.training.config import EvalConfig
from ranker.training.dataset import build_dataset
from ranker.training.two_tower import TrainResult, to_artifact, train

PARITY_TOLERANCE = 1e-5


def check_parity(result: TrainResult, artifact: RetrievalArtifact, samples: int = 256) -> float:
    """Max abs difference between torch and NumPy user vectors; raises above tolerance."""
    rng = np.random.default_rng(0)
    v = result.vocabs
    worst = 0.0
    for _ in range(samples):
        n = int(rng.integers(0, 6))
        history = [int(i) for i in rng.integers(1, len(v.items), n)] if len(v.items) > 1 else []
        s, lo, d = (int(rng.integers(0, len(x))) for x in (v.surfaces, v.locales, v.devices))
        padded = torch.zeros((1, max(len(history), 1)), dtype=torch.int64)
        padded[0, : len(history)] = torch.tensor(history, dtype=torch.int64)
        with torch.no_grad():
            expected = result.net.users(
                padded, torch.tensor([s]), torch.tensor([lo]), torch.tensor([d])
            ).numpy()[0]
        names = [None, *v.surfaces.tokens], [None, *v.locales.tokens], [None, *v.devices.tokens]
        actual = artifact.tower.forward(history, names[0][s], names[1][lo], names[2][d])
        worst = max(worst, float(np.abs(expected - actual).max()))
    if worst > PARITY_TOLERANCE:
        raise SystemExit(f"user tower parity failed: max abs diff {worst:.2e}")
    return worst


def main(argv: list[str] | None = None) -> None:
    """CLI: train on the snapshot, check parity, write and re-verify the artifact."""
    parser = argparse.ArgumentParser(description="Build the two-tower retrieval artifact")
    parser.add_argument("--root", type=Path, default=Path("data/offline"))
    parser.add_argument("--snapshot", default=None)
    parser.add_argument("--config", type=Path, default=Path("configs/retrieval.yaml"))
    parser.add_argument("--catalog", type=Path, default=Path("data/catalog.json"))
    parser.add_argument("--out", type=Path, default=Path("artifacts/retrieval"))
    args = parser.parse_args(argv)

    cfg = EvalConfig.load(args.config)
    snapshot_dir = resolve_snapshot(args.root, args.snapshot)
    manifest = verify_snapshot(snapshot_dir)
    dataset = build_dataset(snapshot_dir, cfg)
    end = dataset.con.sql("SELECT max(ts) FROM ev").fetchall()[0][0]
    events = dataset.fit_events(end + timedelta(microseconds=1), include_cold=True)

    categories: dict[str, str] = {}
    if args.catalog.exists():
        raw = json.loads(args.catalog.read_text(encoding="utf-8"))
        categories = {
            str(k): str(v.get("category_id")) for k, v in raw.items() if isinstance(v, dict)
        }

    result = train(events, dataset.catalog(), categories, cfg.two_tower)
    version = f"two_tower-{manifest.snapshot_id[:8]}-{cfg.hash[:8]}"
    artifact = to_artifact(
        result,
        cfg.two_tower,
        version,
        {
            "snapshot_id": manifest.snapshot_id,
            "config_hash": cfg.hash,
            "trained_through": end.isoformat(),
            "training_events": len(events),
        },
    )
    parity = check_parity(result, artifact)
    directory = artifact.save(args.out)
    loaded = load(directory)
    print(f"wrote {directory}")
    print(f"  version      {loaded.version}")
    print(f"  items        {len(loaded.item_ids)}")
    print(f"  users        {len(loaded.histories.users)}")
    print(f"  parity       {parity:.2e}")
    print(f"  final loss   {result.losses[-1] if result.losses else float('nan')}")


if __name__ == "__main__":
    main()
