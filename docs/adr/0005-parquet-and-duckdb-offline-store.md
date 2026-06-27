# 0005. Parquet and DuckDB for the offline store

**Status:** Accepted

## Context

The offline store holds every event for training and evaluation. Its main
workloads are scans with filters by time and event type, deduplication,
and an ASOF join of outcomes to impressions. It has to run on a laptop and in
CI, and it should not lock the project into one engine.

## Decision

Events are stored as zstd-compressed Parquet, partitioned by UTC date in hive
layout. DuckDB runs every query, in process, directly over the files: snapshot
deduplication, contracts, labels, splits and request history.

## Alternatives considered

- **Spark.** Built for this kind of workload at cluster scale, but needs a JVM
  and a cluster or a heavyweight local session, and it is slow to start for a
  dataset that fits on one machine.
- **A warehouse (BigQuery, Snowflake).** Excellent SQL, but needs an account
  and network access, which rules out reproducible local runs and CI.
- **Iceberg or Delta tables.** Add snapshots, schema evolution and compaction
  on top of Parquet. Worth adopting once multiple writers or real scale
  arrive; today the content-addressed snapshot covers the snapshot need.
- **pandas.** Has `merge_asof`, but loads everything into memory and is much
  slower than DuckDB for the scans and window queries the pipeline runs.

## Consequences

- The whole pipeline, including the ASOF join, runs anywhere Python runs, in
  seconds on the synthetic data.
- Parquet keeps the data readable by Spark, pyarrow or any warehouse if the
  project outgrows DuckDB.
- DuckDB is single-node. Datasets beyond one machine's disk would need a
  distributed engine.
