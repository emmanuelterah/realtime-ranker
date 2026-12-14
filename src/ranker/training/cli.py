"""Shared command-line setup for the artifact builders."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from ranker.offline.snapshot import Manifest, resolve_snapshot, verify_snapshot
from ranker.training.config import EvalConfig
from ranker.training.dataset import Dataset, build_dataset


@dataclass(frozen=True)
class WholeSnapshot:
    """A verified snapshot loaded for a production build, with its last event time."""

    cfg: EvalConfig
    manifest: Manifest
    dataset: Dataset
    end: datetime

    @property
    def cutoff(self) -> datetime:
        """Just after the last event, so every event is before it."""
        return self.end + timedelta(microseconds=1)


def snapshot_parser(description: str, out: Path) -> argparse.ArgumentParser:
    """A parser with ``--root``, ``--snapshot``, ``--config`` and ``--out`` (default ``out``)."""
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--root", type=Path, default=Path("data/offline"))
    parser.add_argument("--snapshot", default=None)
    parser.add_argument("--config", type=Path, default=Path("configs/retrieval.yaml"))
    parser.add_argument("--out", type=Path, default=out)
    return parser


def load_whole_snapshot(args: argparse.Namespace) -> WholeSnapshot:
    """Verify the snapshot named by ``args`` and load it with ``args.config``."""
    cfg = EvalConfig.load(args.config)
    snapshot_dir = resolve_snapshot(args.root, args.snapshot)
    manifest = verify_snapshot(snapshot_dir)
    dataset = build_dataset(snapshot_dir, cfg)
    end = dataset.con.sql("SELECT max(ts) FROM ev").fetchall()[0][0]
    return WholeSnapshot(cfg, manifest, dataset, end)
