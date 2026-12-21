# 0032. Scheduled promotion: request-log segments and event files shipped to the bucket, judged by a CronJob

**Status:** Accepted

## Context

The promotion job ([ADR 0028](0028-sequential-plans-and-promotion-job.md))
judges an experiment from the API's request log and the events, and was meant
to run on a schedule. In Kubernetes neither input was anywhere a job could
read: each replica printed its log to stdout, and the offline store existed
only on a developer's disk.

## Decision

- **The API writes its `recommend` records to segment files** as well as
  stdout, on the logging thread, when `RANKER_SERVE_LOG_DIR` is set. A segment
  is finished by renaming it after 5 minutes or 64 MiB, and at shutdown by the
  app's lifespan.
- **A shipper sidecar uploads finished files** to the bucket the artifacts
  use, under `logs/serve/` and `logs/events/`, keyed by path, and makes a last
  pass on SIGTERM. It runs as a native sidecar, so it outlives the API.
- **The ingester runs in Kubernetes** on a volume, with the same shipper for
  its Parquet files.
- **A CronJob** pulls 30 days of both prefixes, runs the promotion job with
  `--apply`, and stores each decision record in the bucket. It never runs two
  at once and starts suspended until a plan ConfigMap exists.

## Alternatives considered

- **A cluster log pipeline (Fluent Bit or Vector to S3).** The usual answer,
  and better for a cluster that has one. It ships whatever the container
  prints, so the job would need to filter it, and the guarantees depend on the
  collector's buffering and the node's log rotation. Segments keep the record
  stream the job reads under this repository's control and testable.
- **The API writing to the bucket directly.** A network call per batch inside
  the serving process, and the serving image would need boto3.
- **A shared volume between API pods and the job.** ReadWriteMany volumes are
  not available everywhere, and every replica would write to one file system.
- **Kafka for the request log.** The API would need a producer and a topic,
  and the job a consumer that reads a time range; the bucket already exists.
- **Running the job inside a long-lived pod with a sleep loop.** A CronJob
  gives history, a deadline, no overlapping runs and a failed Job on refusal
  for free.

## Consequences

- In a local run with two replicas and moto as S3, all 4,900 `recommend`
  records reached the bucket once each, including each replica's last
  segment, and the job's decision from the pulled data equalled its decision
  from the local files, field for field apart from the time.
- Writing a segment line costs 10.3 µs on the logging thread. A line is about
  725 bytes. Segments are uploaded gzipped at level 6, 66 bytes a line, and
  `ranker.sync.lifecycle` sets the bucket's expiry rules for `logs/`.
- Native sidecars need Kubernetes 1.29 or later.
- The jobs image now includes boto3, which the promotion job needs to read and
  change the experiments in the bucket.
- The manifests are checked by unit tests that parse them; I have not applied
  them to a cluster.
