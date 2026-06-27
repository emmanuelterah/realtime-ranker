# 0004. At-least-once ingestion with idempotent writes

**Status:** Accepted

## Context

Events arrive from files and from Kafka and land in a Parquet store. A crash
can happen at any point. Losing events biases every metric computed from them;
duplicating them inflates counts and labels.

## Decision

The runner commits source positions only after the batch has been written to
the store and its dead letters flushed. A crash before the commit means the
batch is delivered again.

Repeated delivery is made harmless by naming each batch file after the source
positions it contains and writing it with a temp-file-and-rename. Replaying
the same batch overwrites the same file. Duplicates that still occur, from
different batch boundaries or from a producer sending twice, are removed by
`event_id` when a snapshot is taken.

## Alternatives considered

- **Kafka exactly-once.** Requires transactions spanning consumer offsets and
  the sink. The sink is a file system, which cannot take part in a Kafka
  transaction.
- **At-most-once (commit first).** Simpler, but a crash loses the batch.
- **Deduplicate at write time against the whole store.** Needs a lookup per
  event across all history; deduplicating once per snapshot is far cheaper.

## Consequences

- No accepted event is lost, and a full replay is one flag
  (`--from-beginning`).
- The store can briefly contain duplicates, so nothing may read it directly
  for training. Everything reads snapshots.
- Small batches across many days create many small files. A compaction step
  will be needed at real-data scale.
