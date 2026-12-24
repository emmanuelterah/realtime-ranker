# 0038. The feature writer retries through a failover and replays the stream when a primary is replaced

**Status:** Accepted

## Context

The feature store can run on a Redis Cluster
([ADR 0033](0033-redis-cluster-layout.md)), which in production has a replica
per primary and moves slots between nodes. Neither had been tested while
the writer runs. On three primaries with a replica each, two problems
showed up:

- During a failover, calls to the dead primary's slots fail until a replica
  takes over. With a 5 s node timeout the cluster client's own retries ran
  out and the writer, which exits on any error, stopped.
- Replication is asynchronous. A primary that dies before its replica has
  its latest writes takes them with it, after the writer has committed their
  offsets. With a replica stopped for about 15 MB of stream and then its
  primary shut down, 138 of 400 users and 1,064 of 3,000 items were wrong
  for good.

## Decision

- **Retry transient errors.** The writer retries a store call that fails with
  a connection, timeout or cluster error, backing off from 0.1 s to 5 s, for
  up to `RANKER_FEATURES_RETRY_S` (120 s), then exits as before. Its Redis
  client gets a socket timeout, `RANKER_FEATURES_WRITE_TIMEOUT_S` (5 s).
- **Replay on a new primary.** At each heartbeat, and after any retried call,
  the writer reads the replication IDs of all primaries. An ID it has not
  seen means a replica took over or a primary restarted, so it rewinds the
  source by `RANKER_FEATURES_REWIND_S` (900 s) and applies those events again;
  the markers drop what the store still has.
- **Sources can rewind.** Kafka seeks each assigned partition to its offset
  for that time; a file starts again from its start line.
- **Opt-in integration tests on a cluster with replicas**, run in CI: a
  primary put to sleep past the node timeout, and 400 slots moved while
  writing. `scripts/failover_loss.py` measures the loss, which needs a
  process it can stop and so runs only on a local cluster.

## Alternatives considered

- **`WAIT` after each batch.** It waits for the writes of the connection it
  is sent on, and the cluster client spreads a pipeline over pooled
  connections, so it would need a client of my own that also follows
  redirects. It adds a round trip to every batch.
- **Watching `cluster_current_epoch`.** It also changes when slots move, so
  every rebalance would replay.
- **`min-replicas-to-write`.** A connected replica can still be behind.
- **Leaving restarts to Kubernetes.** Back-off grows to five minutes, and a
  restart does not bring back the lost writes.

## Consequences

- With replay, the same failure left 0 users and 0 items wrong in two runs;
  the writer re-read about 45,000 events, applied about 8,000 again, and
  finished 11 s after the failure against 6 s without replay.
- In CI's failover test the slowest batch took 3.1 to 5.2 s over eight runs and
  the store matched. Moving slots needed no change: the client follows
  `ASK`, `MOVED` and `TRYAGAIN` in the pipeline, the slowest batch took at most
  0.18 s and the store matched.
- A replay cannot bring back more than its window: a primary lost with its
  replica, or one without a replica that restarts empty, needs a rebuild.
- Adding a primary also replays the window once.
