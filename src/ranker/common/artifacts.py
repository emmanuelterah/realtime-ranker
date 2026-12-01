"""Versioned artifact directories under a root, with a ``LATEST`` pointer."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

from ranker.common.hashing import sha256_file

LATEST = "LATEST"
MANIFEST = "manifest.json"


def publish(tmp: Path, root: Path, version: str, manifest: dict[str, Any]) -> dict[str, Any]:
    """Checksum ``tmp``'s files into the manifest, move ``tmp`` to ``root/<version>``, point
    ``LATEST`` at it, and return the written manifest."""
    manifest = {
        **manifest,
        "version": version,
        "files": {p.name: sha256_file(p) for p in sorted(tmp.iterdir())},
    }
    (tmp / MANIFEST).write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    directory = root / version
    shutil.rmtree(directory, ignore_errors=True)
    os.replace(tmp, directory)
    (root / LATEST).write_text(version + "\n", encoding="utf-8")
    return manifest


def latest(root: Path) -> Path | None:
    """The directory named by ``root/LATEST``; ``None`` without a pointer."""
    pointer = root / LATEST
    if not pointer.exists():
        return None
    return root / pointer.read_text(encoding="utf-8").strip()
