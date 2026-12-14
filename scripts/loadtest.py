"""Open-loop load test. Latency is measured from each request's scheduled time.

python scripts/loadtest.py --rps 200 --duration 15
"""

from __future__ import annotations

import argparse
import asyncio
import random
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

SURFACES = ("home_feed", "search", "item_page")
LOCALES = ("en-US", "en-GB", "de-DE")


def percentile(values: list[float], p: float) -> float:
    """Nearest-rank percentile ``p`` (0-100) of ``values``; 0.0 if empty."""
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round((p / 100.0) * (len(ordered) - 1))))
    return ordered[idx]


@dataclass
class Results:
    """Raw outcomes of one load-test run."""

    total: int
    wall: float
    errors: int
    statuses: dict[int, int]
    latencies: list[float]
    service: list[float]


async def run(args: argparse.Namespace) -> int:
    """Run the load test and print results; return 0 on pass, 1 on fail."""
    if args.users_file:
        users = [u.strip() for u in args.users_file.read_text(encoding="utf-8").splitlines()]
        users = [u for u in users if u]
    else:
        users = [f"u_{i:06d}" for i in range(args.user_pool)]
    interval = 1.0 / args.rps
    total = int(args.rps * args.duration)
    latencies: list[float] = []
    service: list[float] = []
    statuses: dict[int, int] = {}
    errors = 0

    limits = httpx.Limits(
        max_connections=args.concurrency,
        max_keepalive_connections=args.concurrency,
    )
    sem = asyncio.Semaphore(args.concurrency)

    async with httpx.AsyncClient(timeout=httpx.Timeout(args.timeout), limits=limits) as client:
        # Warm-up, not measured.
        for _ in range(min(50, total)):
            await client.post(
                args.url,
                json={"user_id": users[0], "k": 10},
            )

        t0 = time.perf_counter()

        async def one(index: int) -> None:
            """Send request number ``index`` at its scheduled time and record its latency."""
            nonlocal errors
            scheduled = t0 + index * interval
            await asyncio.sleep(max(0.0, scheduled - time.perf_counter()))
            payload = {
                "user_id": random.choice(users),
                "k": 10,
                "context": {
                    "surface": random.choice(SURFACES),
                    "locale": random.choice(LOCALES),
                    "device": "mobile",
                },
            }
            async with sem:
                started = time.perf_counter()
                try:
                    response = await client.post(args.url, json=payload)
                    done = time.perf_counter()
                    latencies.append((done - scheduled) * 1000.0)
                    service.append((done - started) * 1000.0)
                    statuses[response.status_code] = statuses.get(response.status_code, 0) + 1
                    if response.status_code != 200:
                        errors += 1
                except httpx.HTTPError:
                    errors += 1

        await asyncio.gather(*(one(i) for i in range(total)))
        wall = time.perf_counter() - t0

    return report(args, Results(total, wall, errors, statuses, latencies, service))


def report(args: argparse.Namespace, r: Results) -> int:
    """Print the results and the verdict; return 0 on pass, 1 on fail."""
    error_rate = r.errors / r.total if r.total else 1.0
    p50, p95, p99 = (percentile(r.latencies, q) for q in (50, 95, 99))
    print(f"requests      {r.total}")
    print(f"completed     {len(r.latencies)}")
    print(f"errors        {r.errors} ({error_rate:.2%})")
    print(f"statuses      {dict(sorted(r.statuses.items()))}")
    print(f"throughput    {r.total / r.wall:.1f} rps")
    print(f"latency ms    p50={p50:.2f}  p95={p95:.2f}  p99={p99:.2f}")
    if r.latencies:
        print(f"              min={min(r.latencies):.2f}  max={max(r.latencies):.2f}")
        print(
            f"service ms    p50={percentile(r.service, 50):.2f}  "
            f"p95={percentile(r.service, 95):.2f}  p99={percentile(r.service, 99):.2f}"
        )

    failures = []
    if p99 > args.p99:
        failures.append(f"p99 {p99:.2f}ms > {args.p99}ms")
    if error_rate > args.max_error_rate:
        failures.append(f"error rate {error_rate:.2%} > {args.max_error_rate:.2%}")
    if failures:
        print("verdict       FAIL: " + "; ".join(failures))
        return 1
    print(f"verdict       PASS (p99 <= {args.p99}ms, error rate <= {args.max_error_rate:.2%})")
    return 0


def main() -> None:
    """CLI: run the load test and exit with its verdict."""
    parser = argparse.ArgumentParser(description="Load test the ranking API")
    parser.add_argument("--url", default="http://localhost:8000/v1/recommend")
    parser.add_argument("--rps", type=float, default=200)
    parser.add_argument("--duration", type=float, default=15)
    parser.add_argument("--concurrency", type=int, default=50)
    parser.add_argument("--user-pool", type=int, default=200)
    parser.add_argument(
        "--users-file",
        type=Path,
        default=None,
        help="user ids, one per line; overrides --user-pool",
    )
    parser.add_argument("--timeout", type=float, default=2.0)
    parser.add_argument("--p99", type=float, default=50.0)
    parser.add_argument("--max-error-rate", type=float, default=0.01)
    args = parser.parse_args()
    sys.exit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
