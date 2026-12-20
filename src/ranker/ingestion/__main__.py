"""Ingestion CLI.

python -m ranker.ingestion file --input data/events.jsonl
python -m ranker.ingestion kafka --from-beginning --idle-timeout 10
python -m ranker.ingestion produce --input data/events.jsonl

``--metrics-port`` (or ``RANKER_INGEST_METRICS_PORT``) serves Prometheus metrics while
ingesting: events by result, event lag, batches, flush time and liveness timestamps.
"""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

from confluent_kafka import Producer
from prometheus_client import start_http_server

from ranker.common.config import Settings
from ranker.common.logging import configure_logging
from ranker.ingestion.dead_letter import FileDeadLetter, KafkaDeadLetter
from ranker.ingestion.producer import ensure_topics, replay
from ranker.ingestion.runner import IngestionRunner
from ranker.ingestion.sources import FileSource, KafkaSource
from ranker.ingestion.validate import Validator
from ranker.offline.store import OfflineStore


def _catalog(path: Path | None) -> set[str] | None:
    """Load the set of known item ids from a catalog JSON file, or ``None`` if absent."""
    if path is None or not path.exists():
        return None
    return set(json.loads(path.read_text(encoding="utf-8")))


def _start(args: argparse.Namespace) -> str | int | None:
    """Kafka start position from ``--from-beginning`` / ``--from-offset``."""
    if args.from_beginning:
        return "beginning"
    return args.from_offset


def build_parser(cfg: Settings) -> argparse.ArgumentParser:
    """Argument parser with ``file``, ``kafka`` and ``produce`` subcommands."""
    parser = argparse.ArgumentParser(prog="python -m ranker.ingestion")
    sub = parser.add_subparsers(dest="mode", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", type=Path, default=cfg.offline_root)
    common.add_argument(
        "--catalog",
        type=Path,
        default=Path("data/catalog.json"),
        help="item catalog; events for unknown items are dead-lettered (skipped if missing)",
    )
    common.add_argument("--no-catalog", action="store_true")
    common.add_argument("--batch-size", type=int, default=5_000)
    common.add_argument("--max-messages", type=int, default=None)
    common.add_argument(
        "--metrics-port", type=int, default=cfg.ingest_metrics_port, help="0 serves none"
    )

    f = sub.add_parser("file", parents=[common], help="ingest a JSONL file")
    f.add_argument("--input", type=Path, default=Path("data/events.jsonl"))
    f.add_argument("--start-line", type=int, default=1)
    f.add_argument("--dead-letter", type=Path, default=None)
    f.add_argument(
        "--reset",
        action="store_true",
        help="delete existing store events and dead letters first (for regenerated inputs)",
    )

    k = sub.add_parser("kafka", parents=[common], help="consume from Kafka/Redpanda")
    k.add_argument("--bootstrap", default=cfg.kafka_bootstrap)
    k.add_argument("--topic", default=cfg.kafka_topic)
    k.add_argument("--group", default=cfg.kafka_group)
    rewind = k.add_mutually_exclusive_group()
    rewind.add_argument("--from-beginning", action="store_true")
    rewind.add_argument("--from-offset", type=int, default=None)
    k.add_argument("--idle-timeout", type=float, default=None, help="exit after N idle seconds")
    k.add_argument("--max-batch-age", type=float, default=5.0)

    p = sub.add_parser("produce", help="replay a JSONL file into Kafka")
    p.add_argument("--input", type=Path, default=Path("data/events.jsonl"))
    p.add_argument("--bootstrap", default=cfg.kafka_bootstrap)
    p.add_argument("--topic", default=cfg.kafka_topic)
    p.add_argument("--rate", type=float, default=None, help="events/second (default: max)")
    p.add_argument("--limit", type=int, default=None)
    return parser


def run_produce(args: argparse.Namespace) -> None:
    """Replay a file into Kafka."""
    ensure_topics(args.bootstrap, [args.topic, f"{args.topic}.dlq"])
    producer = Producer({"bootstrap.servers": args.bootstrap, "linger.ms": 20})
    sent = replay(producer, args.input, args.topic, rate=args.rate, limit=args.limit)
    print(f"produced {sent} events to {args.topic}")


def file_runner(
    args: argparse.Namespace, store: OfflineStore, validator: Validator
) -> IngestionRunner:
    """Runner for a JSONL file, resetting the store first if asked."""
    dead_letter_path = args.dead_letter or args.root / "dead_letter.jsonl"
    if args.reset:
        shutil.rmtree(store.events_dir, ignore_errors=True)
        dead_letter_path.unlink(missing_ok=True)
    return IngestionRunner(
        FileSource(args.input, start_line=args.start_line),
        store,
        validator,
        FileDeadLetter(dead_letter_path),
        batch_size=args.batch_size,
    )


def kafka_runner(
    args: argparse.Namespace, store: OfflineStore, validator: Validator
) -> IngestionRunner:
    """Runner for a Kafka topic, dead-lettering to ``<topic>.dlq``."""
    ensure_topics(args.bootstrap, [args.topic, f"{args.topic}.dlq"])
    runner = IngestionRunner(
        KafkaSource.connect(args.bootstrap, args.topic, args.group, _start(args)),
        store,
        validator,
        KafkaDeadLetter(Producer({"bootstrap.servers": args.bootstrap}), f"{args.topic}.dlq"),
        batch_size=args.batch_size,
        max_batch_age_s=args.max_batch_age,
    )
    runner.install_signal_handlers()
    return runner


def main() -> None:
    """Parse arguments and run file ingestion, Kafka ingestion, or a Kafka replay."""
    cfg = Settings()
    args = build_parser(cfg).parse_args()
    configure_logging(cfg.log_level)
    if args.mode == "produce":
        run_produce(args)
        return

    if args.metrics_port:
        start_http_server(args.metrics_port)
    store = OfflineStore(args.root)
    validator = Validator(None if args.no_catalog else _catalog(args.catalog))
    if args.mode == "file":
        stats = file_runner(args, store, validator).run(max_messages=args.max_messages)
    else:
        stats = kafka_runner(args, store, validator).run(
            idle_timeout_s=args.idle_timeout, max_messages=args.max_messages
        )
    print(f"ingested into {store.events_dir}")
    for key, value in stats.summary().items():
        print(f"  {key:14s} {value}")


if __name__ == "__main__":
    main()
