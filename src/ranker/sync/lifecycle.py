"""Expire shipped logs in the bucket with lifecycle rules.

    python -m ranker.sync.lifecycle --expire logs/serve/=90 --expire logs/events/=730
    python -m ranker.sync.lifecycle --expire logs/serve/=90 --dry-run

Each ``--expire PREFIX=DAYS`` becomes one rule that deletes objects under the bucket
prefix plus ``PREFIX`` once they are ``DAYS`` days old. Rules this tool wrote before are
replaced; every other rule on the bucket is kept. Run without ``--expire`` to remove this
tool's rules.
"""

from __future__ import annotations

import argparse
import json
from typing import Any

from botocore.exceptions import ClientError

from ranker.sync.bucket import Bucket, SyncSettings

RULE_PREFIX = "ranker-expire-"
NO_RULES = "NoSuchLifecycleConfiguration"


def rule(bucket: Bucket, sub: str, days: int) -> dict[str, Any]:
    """The lifecycle rule expiring objects under ``sub`` after ``days`` days."""
    if days < 1:
        raise ValueError("days must be at least 1")
    name = sub.strip("/").replace("/", "-") or "all"
    return {
        "ID": f"{RULE_PREFIX}{name}",
        "Filter": {"Prefix": f"{bucket.prefix}{sub}"},
        "Status": "Enabled",
        "Expiration": {"Days": days},
    }


def current(bucket: Bucket) -> list[dict[str, Any]]:
    """The bucket's lifecycle rules; none if it has no configuration."""
    try:
        reply = bucket.client.get_bucket_lifecycle_configuration(Bucket=bucket.name)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == NO_RULES:
            return []
        raise
    return [dict(r) for r in reply.get("Rules", [])]


def merged(existing: list[dict[str, Any]], ours: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``existing`` without this tool's earlier rules, followed by ``ours``."""
    kept = [r for r in existing if not str(r.get("ID", "")).startswith(RULE_PREFIX)]
    return kept + ours


def apply(bucket: Bucket, expiry: dict[str, int], *, dry_run: bool = False) -> list[dict[str, Any]]:
    """Set the bucket's rules to the others it has plus one per ``expiry`` entry; the rules
    it ends with, or would with ``dry_run``."""
    rules = merged(current(bucket), [rule(bucket, sub, days) for sub, days in expiry.items()])
    if dry_run:
        return rules
    if rules:
        bucket.client.put_bucket_lifecycle_configuration(
            Bucket=bucket.name,
            LifecycleConfiguration={"Rules": rules},  # type: ignore[typeddict-item]
        )
    else:
        bucket.client.delete_bucket_lifecycle(Bucket=bucket.name)
    return rules


def _expiry(value: str) -> tuple[str, int]:
    """Parse ``PREFIX=DAYS``."""
    sub, _, days = value.rpartition("=")
    if not sub or not days.isdigit():
        raise argparse.ArgumentTypeError("expected PREFIX=DAYS, e.g. logs/serve/=90")
    return sub, int(days)


def main(argv: list[str] | None = None) -> None:
    """CLI: print the resulting rules and apply them unless ``--dry-run``."""
    parser = argparse.ArgumentParser(prog="python -m ranker.sync.lifecycle")
    parser.add_argument("--expire", type=_expiry, action="append", default=[])
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    rules = apply(Bucket.from_settings(SyncSettings()), dict(args.expire), dry_run=args.dry_run)
    print(json.dumps(rules, indent=2, default=str))


if __name__ == "__main__":
    main()
