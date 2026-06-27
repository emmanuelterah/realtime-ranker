# 0006. Content-addressed snapshots

**Status:** Accepted

## Context

A metric is only meaningful if it can be traced to the exact data that
produced it. "Trained on the events table" is not enough: the table changes
every minute, and last month's evaluation cannot be checked against it.

## Decision

Training and evaluation read snapshots, never the store. A snapshot is one
Parquet file: deduplicated by `event_id`, sorted by `(ts, event_id)`, cast to a
fixed schema, chunked uniformly, written with a fixed row-group size. Its
SHA-256 is its identity, and the first 16 hex characters name its directory.
A manifest records the hash, row counts, time range and library versions.

Every consumer recomputes the hash before use and refuses a mismatch.

## Alternatives considered

- **Timestamped snapshot directories.** Two snapshots of the same data get
  different names, and nothing detects a file altered after it was written.
- **Table-format time travel (Iceberg, Delta).** Solves versioning but not
  identity across environments: the same data written twice gets two
  versions.
- **Hash the rows instead of the file.** Engine-independent, but slow in
  Python at millions of rows. Normalising the file layout makes the file hash
  just as stable for a fixed pyarrow version.

## Consequences

- Two independent ingestions of the same input produce the same snapshot id,
  which the test suite checks.
- Every report and every model artifact names the snapshot it came from.
- The hash depends on the pyarrow version, which is pinned and recorded. A
  library upgrade produces new ids for the same data.
