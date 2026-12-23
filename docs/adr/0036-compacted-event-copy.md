# 0036. A compacted copy of the shipped event files, by watermark

**Status:** Accepted

## Context

A new feature store in Kubernetes is filled from the event files the ingester
ships to the bucket ([ADR 0034](0034-fill-the-feature-store-from-the-bucket.md)).
The ingester writes one file per batch and closes a batch every few seconds
when live, so the prefix grows by thousands of small files a day, and every
new store downloaded all of them.

## Decision

- **A daily job compacts the files into one** under `logs/compacted/`:
  the previous compacted file plus the event files modified since its
  watermark, distinct events, oldest first, eight columns, zstd.
- **A manifest names the file and its watermark**, the start of the run's
  listing minus a margin. Readers take the file plus the event files modified
  after the watermark minus the margin, and drop duplicate event ids.
- **The previous compacted file is kept** when a new one is written, so a
  reader holding the old manifest still finds its file; older ones are
  deleted.
- **The job runs from the `jobs` image**, which has DuckDB and boto3. The
  manifest reader lives in `ranker.sync` without DuckDB, because the `sync`
  image, which has no DuckDB, imports that package.

## Alternatives considered

- **Listing every included file in the manifest.** Exact, but the manifest
  would grow by thousands of keys a day; a time watermark is one value and
  duplicates near it are harmless.
- **Compacting into the ingester.** It would make the ingester's batches larger
  or delay them, and the ingester's files are also the promotion job's input.
- **Partitioning the compacted copy by month.** Cheaper to rebuild as history
  grows, at the cost of a manifest that lists parts; one file is enough at
  this size.

## Consequences

- On RetailRocket, 465 event files (18.7 MB) compacted into one 6.6 MB file in
  7.8 s. A new store downloaded 11 files and 6.9 MB instead of 475 and 19.1 MB,
  and was identical to one filled from the snapshot.
- Each compaction rewrites everything since the start, so its cost grows with
  history.
