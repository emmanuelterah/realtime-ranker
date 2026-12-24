"""Train the two-tower model on a whole snapshot and write the serving artifact.

python -m ranker.training.build_retrieval --root data/offline --config configs/retrieval.yaml
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import torch

from ranker.data.catalog import load_categories
from ranker.retrieval.artifact import RetrievalArtifact, load
from ranker.training.cli import load_whole_snapshot, snapshot_parser
from ranker.training.config import fingerprint
from ranker.training.two_tower import TrainResult, als_item_factors, to_artifact, train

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
    parser = snapshot_parser("Build the two-tower retrieval artifact", Path("artifacts/retrieval"))
    parser.add_argument("--catalog", type=Path, default=Path("data/catalog.json"))
    args = parser.parse_args(argv)

    snap = load_whole_snapshot(args)
    cfg, manifest, dataset, end = snap.cfg, snap.manifest, snap.dataset, snap.end
    events = dataset.fit_events(snap.cutoff, include_cold=True)

    categories = load_categories(args.catalog)

    factors = als_item_factors(cfg.als, events) if cfg.two_tower.als_inputs != "none" else None
    result = train(events, dataset.catalog(), categories, cfg.two_tower, factors)
    version = f"two_tower-{manifest.snapshot_id[:8]}-{cfg.hash[:8]}"
    artifact = to_artifact(
        result,
        cfg.two_tower,
        version,
        {
            "snapshot_id": manifest.snapshot_id,
            "config_hash": cfg.hash,
            "two_tower_hash": fingerprint(cfg.two_tower),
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
