"""Fit ALS on a whole snapshot and write the serving artifact.

    python -m ranker.training.build_als --root data/offline --config configs/retrieval.yaml

The build refuses to finish unless the reloaded artifact returns exactly the
candidates and scores the fitted model does.
"""

from __future__ import annotations

import random
from datetime import UTC, datetime
from pathlib import Path

from ranker.common.schemas import RequestContext
from ranker.retrieval.als import AlsRetriever, load
from ranker.training.als import AlsModel
from ranker.training.baselines import PopularityModel
from ranker.training.cli import load_whole_snapshot, snapshot_parser
from ranker.training.config import fingerprint
from ranker.training.dataset import EvalRequest

PARITY_USERS = 200
PARITY_DEPTH = 100


def parity_check(model: AlsModel, retriever: AlsRetriever, users: int = PARITY_USERS) -> int:
    """Number of sampled users checked; raises unless serving equals training exactly."""
    sample = random.Random(0).sample(retriever.users, min(users, len(retriever.users)))
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    for user in sample:
        history = retriever.history_items(user)
        request = EvalRequest(
            request_id=user,
            user_id=user,
            surface="",
            locale="",
            device="",
            ts=epoch,
            slate=[],
            labels=[],
            cold_user=False,
            history=history,
        )
        expected = model.candidates(request, PARITY_DEPTH)
        actual = retriever.retrieve(user, RequestContext(), PARITY_DEPTH)
        if expected != actual:
            raise SystemExit(f"ALS serving parity failed for user {user}")
    return len(sample)


def main(argv: list[str] | None = None) -> None:
    """CLI: fit on the snapshot, write the artifact, and verify serving parity."""
    args = snapshot_parser("Build the ALS candidate artifact", Path("artifacts/als")).parse_args(
        argv
    )
    snap = load_whole_snapshot(args)
    cfg, manifest, end, cutoff = snap.cfg, snap.manifest, snap.end, snap.cutoff
    events = snap.dataset.fit_events(cutoff, include_cold=True)
    model = AlsModel(cfg.als, PopularityModel(cfg, use_context=True))
    model.fit(events, cutoff)
    artifact = model.to_artifact(
        events,
        cfg.two_tower.history_len,
        f"als-{manifest.snapshot_id[:8]}-{cfg.hash[:8]}",
        {
            "snapshot_id": manifest.snapshot_id,
            "config_hash": cfg.hash,
            "als_hash": fingerprint(cfg.als),
            "history_len": cfg.two_tower.history_len,
            "trained_through": end.isoformat(),
            "training_events": len(events),
        },
    )
    directory = artifact.save(args.out)
    retriever = AlsRetriever(load(directory), cfg.two_tower.history_len)
    checked = parity_check(model, retriever)
    print(f"wrote {directory}")
    print(f"  version      {retriever.version}")
    print(f"  items        {len(artifact.item_ids)}")
    print(f"  users        {len(artifact.histories.users)}")
    print(f"  factors      {cfg.als.factors}")
    print(f"  parity       exact on {checked} users")


if __name__ == "__main__":
    main()
