"""Item catalog file: ``{item_id: {"category_id": ...}}``."""

from __future__ import annotations

import json
from pathlib import Path


def load_categories(path: Path) -> dict[str, str]:
    """Item id to category id; empty if ``path`` does not exist."""
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {
        str(k): str(v["category_id"])
        for k, v in raw.items()
        if isinstance(v, dict) and v.get("category_id") is not None
    }
