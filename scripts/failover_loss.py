"""Count the feature-store writes a Redis Cluster failover loses, with and without replay.

    python scripts/failover_loss.py --seed redis://127.0.0.1:7101/0           # replay on
    python scripts/failover_loss.py --seed redis://127.0.0.1:7101/0 --no-replay

Needs a cluster with a replica per primary whose servers run on this machine, because
it stops a replica's process: the primary keeps acknowledging writes it cannot send,
then is shut down, and the replica that takes over lacks them. Recreate the cluster
before each run. Prints how many users and items differ from an in-memory store fed
the same events.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import math
import os
import random
import signal
import tempfile
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import redis.asyncio as aioredis
import redis.exceptions

from ranker.ingestion.features import FeatureWriter
from ranker.ingestion.sources import FileSource
from ranker.ingestion.validate import Validator
from ranker.online.redis_store import RedisFeatureStore, connect
from ranker.online.store import MemoryFeatureStore

T0 = datetime(2026, 5, 1, tzinfo=UTC)
AS_OF = T0 + timedelta(days=11)


class NoReplay(FileSource):
    """A file source that ignores rewinds, as the writer behaved before replays."""

    def rewind(self, seconds: float) -> None:
        """Do nothing."""
        del seconds


def events(n: int) -> list[dict[str, Any]]:
    """``n`` random views, carts and purchases of 400 users on 3,000 items, oldest first."""
    rng = random.Random(5)
    out = [
        {
            "schema_version": 2,
            "event_id": f"e{k}",
            "event_type": rng.choice(("view", "add_to_cart", "transaction")),
            "user_id": f"u{rng.randrange(400)}",
            "item_id": f"i{rng.randrange(3_000)}",
            "surface": "home_feed",
            "context": {"locale": rng.choice(["en-US", "de-DE"])},
            "ts": (T0 + timedelta(seconds=rng.randrange(10 * 86_400))).isoformat(),
        }
        for k in range(n)
    ]
    return sorted(out, key=lambda e: (e["ts"], e["event_id"]))


async def victim(seed: str) -> tuple[int, int]:
    """(primary port, replica pid) of the primary holding slot 0."""
    url = urlparse(seed)
    admin = aioredis.Redis(host=url.hostname or "127.0.0.1", port=url.port or 6379)
    lines = [
        ln.split() for ln in (await admin.execute_command("CLUSTER", "NODES")).decode().splitlines()
    ]
    await admin.aclose()
    primary = next(f for f in lines if "master" in f[2] and any(s.startswith("0-") for s in f[8:]))
    replica = next(f for f in lines if f[3] == primary[0])
    port = int(replica[1].split("@")[0].rsplit(":", 1)[1])
    node = aioredis.Redis(port=port)
    pid = int((await node.info("server"))["process_id"])
    await node.aclose()
    return int(primary[1].split("@")[0].rsplit(":", 1)[1]), pid


def wrong(got: Any, want: Any) -> bool:
    """Whether two ``ItemStats`` differ beyond float rounding."""
    if got is None or want is None:
        return got is not want
    return not all(
        math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12) if isinstance(a, float) else a == b
        for a, b in zip(got, want, strict=True)
    )


async def main(args: argparse.Namespace) -> None:
    """Write the events through the writer, fail a primary over mid-way, compare stores."""
    rows = events(args.events)
    primary_port, replica_pid = await victim(args.seed)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "events.jsonl"
        path.write_text("\n".join(json.dumps(e) for e in rows) + "\n", encoding="utf-8")
        source = FileSource(path) if args.replay else NoReplay(path)
        client = connect(args.seed, cluster=True, socket_timeout=5.0, socket_connect_timeout=5.0)
        store = RedisFeatureStore(client, prefix=f"loss-{uuid.uuid4().hex[:6]}", timeout_s=1.0)
        writer = FeatureWriter(source, store, Validator(), batch_size=200, heartbeat_s=1.0)
        task = asyncio.create_task(writer.run())
        while writer.stats.applied < args.stop_at:
            await asyncio.sleep(0.01)
        os.kill(replica_pid, signal.SIGSTOP)
        try:
            while writer.stats.applied < args.fail_at:
                await asyncio.sleep(0.01)
            lag = await aioredis.Redis(port=primary_port).info("replication")
            with contextlib.suppress(redis.exceptions.ConnectionError):
                await aioredis.Redis(port=primary_port).execute_command("SHUTDOWN", "NOSAVE")
        finally:
            os.kill(replica_pid, signal.SIGCONT)
        failed = time.monotonic()
        await task
        memory = MemoryFeatureStore(T0)
        memory.apply_all(Validator().parse(json.dumps(e).encode()).model_dump() for e in rows)  # type: ignore[union-attr]
        state, view = await store.state(AS_OF), memory.state(AS_OF)
        items = sorted({e["item_id"] for e in rows})
        users = sorted({e["user_id"] for e in rows})
        bad_users = [u for u in users if await store.user(u) != memory.user(u)]
        print(
            json.dumps(
                {
                    "replay": args.replay,
                    "unsent_bytes": lag["master_repl_offset"] - int(lag["slave0"]["offset"]),
                    "writer_done_after_failure_s": round(time.monotonic() - failed, 1),
                    "stats": writer.stats.__dict__,
                    "items_wrong": sum(wrong(state.item(i), view.item(i)) for i in items),
                    "items": len(items),
                    "users_wrong": len(bad_users),
                    "users": len(users),
                }
            )
        )
        await store.close()


def parse() -> argparse.Namespace:
    """Command-line arguments."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed", required=True, help="redis://host:port/0 of a cluster node")
    parser.add_argument("--events", type=int, default=60_000)
    parser.add_argument(
        "--stop-at", type=int, default=10_000, help="applied events before the replica stops"
    )
    parser.add_argument(
        "--fail-at", type=int, default=45_000, help="applied events before the primary dies"
    )
    parser.add_argument("--no-replay", dest="replay", action="store_false")
    return parser.parse_args()


if __name__ == "__main__":
    asyncio.run(main(parse()))
