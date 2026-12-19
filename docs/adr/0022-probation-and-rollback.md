# 0022. Probation with automatic rollback, judged on request outcomes and event-loop lag

**Status:** Accepted

## Context

Hot reload ([ADR 0020](0020-hot-reload.md)) and shadow trials
([ADR 0021](0021-shadow-trials.md)) judge a candidate before it serves. Some
failures only appear once it serves everything: a ranker cheap enough for twenty
smoke requests and a 1-in-4 sample, but too slow for the worker at full load,
or one that raises for users neither check reached. Until now such a model
stayed until someone published again.

## Decision

- **Keep the replaced pipeline for a probation.** After every swap, the old
  pipeline stays in memory for `RANKER_ROLLBACK_PROBATION_S` (300 s), and the
  reloader judges the new one every second.
- **Compare like with like.** Freshly ranked requests (no cache hits) are
  recorded with version, fallback reason and handler latency; the last 2,000 of
  the old version are the baseline.
- **Measure the wait the handler cannot see.** A task samples how late the event
  loop wakes from a 50 ms sleep. Handler latency understates overload: in one
  run at 200 requests per second with a 4×-cost ranker, the handler p99 was
  8.7 ms while the clients' median wait was close to a second.
- **Guardrails relative to the baseline, with floors.** Error rate above 1%;
  degraded rate up by 5 points; handler p99 above twice the baseline and
  50 ms; loop-lag p99 above twice the baseline and 100 ms.
- **Judge lag without waiting for requests.** Request guardrails need 500
  requests; lag is judged from 5 s after the swap, since an overloaded worker
  completes few requests.
- **Roll back like a refusal.** Swap the old pipeline back, refuse the
  publish so it is not retried, count `rolled_back`, and raise
  `ModelRolledBack`.

## Alternatives considered

- **Handler latency only.** Under overload a request waits for the event loop
  before the handler starts its clock. Rolling back a 20×-cost ranker took
  18 s on 510 requests when waiting for request guardrails, against 5–7 s on
  loop lag alone.
- **Absolute thresholds only.** The degraded rate and latency of a healthy
  worker depend on traffic and hardware; comparing with the same worker's last
  minutes measures the change the swap made. The floors stop small baselines
  from making noise look like a breach.
- **Rolling back by redeploying the previous image or artifacts.** Minutes
  instead of a swap, and the previous version would have to be loaded and
  checked again while the bad one serves.
- **Leaving rollback to an operator after an alert.** The alert still fires,
  but on an overloaded worker every second counts: clients were over 50 ms for
  9–10 s with the rollback, and would be until someone acted without it.
- **Probation in a separate controller across replicas.** It belongs with a
  staged canary, which is not built; in process, each worker protects itself.

## Consequences

- At 100 requests per second on one core, two seed-variant retrains and a 4×-cost
  ranker were kept; a 20×-cost ranker was rolled back after 5 and 7 seconds.
- The old pipeline's memory (about 40 MB with the RetailRocket artifacts) is held
  for the probation, and publishes wait until it ends.
- A model that is slower but still fits the worker is kept; probation protects
  serving, not efficiency or quality.
- With fewer than 500 requests in the probation, request guardrails never judge,
  and the models are kept.
- Each replica runs its own probation.
