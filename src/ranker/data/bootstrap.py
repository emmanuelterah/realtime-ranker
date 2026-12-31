"""Prepare the local demonstration data a fresh checkout of the stack needs.

    python -m ranker.data.bootstrap
    python -m ranker.data.bootstrap --data-dir /app/data --artifacts-dir /app/artifacts

Missing pieces only are created: synthetic events and catalog, ``popularity.json``,
the offline store and its first snapshot. Existing data and artifacts are left
alone, so Docker Compose can run this on every start.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from ranker.data.build_popularity import build
from ranker.data.synthetic import generate, write_catalog, write_jsonl
from ranker.ingestion.dead_letter import FileDeadLetter
from ranker.ingestion.runner import IngestionRunner
from ranker.ingestion.sources import FileSource
from ranker.ingestion.validate import Validator
from ranker.offline.snapshot import create_snapshot
from ranker.offline.store import OfflineStore


def bootstrap_local(
    data_dir: Path = Path("data"),
    artifacts_dir: Path = Path("artifacts"),
    *,
    users: int = 500,
    items: int = 400,
    days: int = 30,
    events_per_user: int = 12,
    seed: int = 42,
) -> list[str]:
    """Create whichever local files are missing; returns a description of each action."""
    data_dir.mkdir(parents=True, exist_ok=True)
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    done: list[str] = []

    events_path = data_dir / "events.jsonl"
    catalog_path = data_dir / "catalog.json"
    if not events_path.exists():
        stats = write_jsonl(
            generate(
                users=users,
                items=items,
                days=days,
                events_per_user=events_per_user,
                seed=seed,
            ),
            events_path,
        )
        write_catalog(items, catalog_path)
        done.append(
            f"generated {events_path} ({stats.get('users', 0)} users, "
            f"{stats.get('items', 0)} items)"
        )

    popularity = artifacts_dir / "popularity.json"
    if not popularity.exists():
        artifact = build(events_path, half_life_days=7.0)
        popularity.write_text(json.dumps(artifact, indent=2), encoding="utf-8")
        done.append(f"built {popularity}")

    offline = data_dir / "offline"
    if not (offline / "snapshots" / "LATEST").exists():
        store = OfflineStore(offline)
        if not store.has_data():
            known = (
                set(json.loads(catalog_path.read_text(encoding="utf-8")))
                if catalog_path.exists()
                else None
            )
            IngestionRunner(
                FileSource(events_path),
                store,
                Validator(known),
                FileDeadLetter(offline / "dead_letter.jsonl"),
            ).run()
            done.append(f"ingested {events_path} into {offline}")
        directory, manifest = create_snapshot(offline)
        done.append(f"snapshotted {directory} ({manifest.rows} rows)")
    return done


def main() -> None:
    """CLI: create missing local data, popularity artifact and snapshot."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--artifacts-dir", type=Path, default=Path("artifacts"))
    parser.add_argument("--users", type=int, default=500)
    parser.add_argument("--items", type=int, default=400)
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--events-per-user", type=int, default=12)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    done = bootstrap_local(
        args.data_dir,
        args.artifacts_dir,
        users=args.users,
        items=args.items,
        days=args.days,
        events_per_user=args.events_per_user,
        seed=args.seed,
    )
    if not done:
        print("local bootstrap already complete")
    for line in done:
        print(line)


if __name__ == "__main__":
    main()
