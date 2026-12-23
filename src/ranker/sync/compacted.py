"""Where the compacted copy of the shipped event files lives, and what it covers.

The compaction job (``ranker.offline.compact``) writes every event shipped under
``logs/events/`` into one Parquet file under ``logs/compacted/``, then a manifest,
``LATEST.json``, naming that file and its watermark: every event file the bucket held
with a modification time at or before the watermark is in it. A reader takes the file,
plus the event files modified after the watermark minus the manifest's margin; events
in both are the same events, and readers drop duplicate ids.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta

from ranker.sync.bucket import Bucket

MANIFEST = "LATEST.json"


@dataclass(frozen=True)
class Compacted:
    """One compaction's manifest."""

    key: str
    watermark: str
    margin_s: int
    events: int
    files: int

    def since(self) -> datetime:
        """The modification time from which event files may be missing from the copy."""
        return datetime.fromisoformat(self.watermark) - timedelta(seconds=self.margin_s)

    def to_json(self) -> bytes:
        """The manifest as JSON."""
        return json.dumps(asdict(self), sort_keys=True).encode()


def manifest_key(bucket: Bucket, prefix: str) -> str:
    """The key of the manifest under ``prefix``."""
    return f"{bucket.prefix}{prefix}{MANIFEST}"


def latest(bucket: Bucket, prefix: str) -> Compacted | None:
    """The latest compaction under ``prefix``; ``None`` if there has been none."""
    data = bucket.get(manifest_key(bucket, prefix))
    return None if data is None else Compacted(**json.loads(data))
