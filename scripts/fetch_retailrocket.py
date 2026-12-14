"""Download the RetailRocket CSVs from a pinned mirror and verify their SHA-256.

python scripts/fetch_retailrocket.py --out data/retailrocket/raw
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
import urllib.request
from pathlib import Path

MIRROR = (
    "https://huggingface.co/datasets/DanielKiani/RetailRocket-Recommender-Data/resolve/"
    "8fd99d33aec35ddce7cbcf5f94d9e51f644be5ca/data/RetailRocket-Recommender-Data/data"
)
FILES = {
    "events.csv": "3745aa83238b1e6d44d8fda209807899f420084398f94ddf745f3cbcfecbf9e7",
    "item_properties_part1.csv": "30aad5aeca58b2dc27dcc73e1708565f5818e45adb3eb57401f91e87355b0b81",
    "item_properties_part2.csv": "d5e7d1a91dc40f522aeb596b267e6c87d8aed689a7192d12369cfb165eb987e5",
}
CHUNK = 1 << 20


def sha256(path: Path) -> str:
    """Hex SHA-256 of the file at ``path``."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while block := fh.read(CHUNK):
            digest.update(block)
    return digest.hexdigest()


def fetch(name: str, expected: str, out: Path) -> bool:
    """Download ``name`` into ``out`` unless a verified copy exists; True if it verifies."""
    target = out / name
    if target.exists() and sha256(target) == expected:
        print(f"ok        {name} (already present)")
        return True
    partial = target.with_suffix(target.suffix + ".part")
    with (
        urllib.request.urlopen(f"{MIRROR}/{name}", timeout=60) as response,
        partial.open("wb") as fh,
    ):
        shutil.copyfileobj(response, fh, CHUNK)
    actual = sha256(partial)
    if actual != expected:
        print(f"MISMATCH  {name}: expected {expected}, got {actual}", file=sys.stderr)
        return False
    partial.replace(target)
    print(f"ok        {name}")
    return True


def main() -> None:
    """CLI: fetch every file, exit 1 if any fails verification."""
    parser = argparse.ArgumentParser(description="Download and verify RetailRocket")
    parser.add_argument("--out", type=Path, default=Path("data/retailrocket/raw"))
    parser.add_argument(
        "--events-only", action="store_true", help="skip item properties (no categories)"
    )
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    names = ["events.csv"] if args.events_only else list(FILES)
    results = [fetch(name, FILES[name], args.out) for name in names]
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
