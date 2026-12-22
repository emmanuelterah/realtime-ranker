# 0019. Freshness timestamps and in-process PSI drift with alert rules

**Status:** Accepted

## Context

The service fails open everywhere, which keeps it up but also keeps failures
quiet. A stopped feature writer leaves Redis reachable with old values; every
read succeeds and nothing falls back. A ranker fed features that no longer
mean what they meant in training still returns scores. None of the existing
metrics moves in either case, and the operations guide said so: a stopped
writer showed "nothing in the service yet".

## Decision

- **Freshness as timestamps.** The writer writes a heartbeat every 10 s after
  every poll, and its Lua script keeps the newest event time. Serving reads
  both with each 30 s item refresh, records the time of each successful
  refresh, and records at start-up the newest event behind each artifact. All
  are exported as `*_timestamp_seconds` gauges, so Prometheus computes ages at
  evaluation time.
- **A drift reference in the ranker artifact.** `train_ranker` fits decile
  bins (frequent codes for categorical features) on its calibration rows for
  every feature and the calibrated score, and saves them as `drift.json`.
- **Trending features labelled, not hand-picked.** The reference also stores
  each feature's PSI between the older training rows and the calibration rows.
  Features above 0.25 there are exported with `kind="trending"` and excluded
  from the alert.
- **PSI in the serving process.** `DriftMonitor` counts every ranked request
  (or one in n) into 24-hour windows and sets `ranker_feature_psi{feature,kind}`
  and `ranker_score_psi` when a window closes with at least 100 requests. A
  monitor failure is logged and never changes the ranking.
- **The same windowing offline.** `scripts/drift_replay.py` replays
  RetailRocket through `DriftWindows` with request time as the clock, for a
  healthy store and for stores whose writer stopped.
- **Thresholds measured, then checked.** Twice the highest healthy PSI before
  the test split: 0.6 for stable features and 0.15 for the score. With the
  two-tower model of [ADR 0030](0030-user-tower-options.md) the same rule
  gives 0.05 for the score.
- **Rules as code, with tests.** `deploy/prometheus/alerts.yml` holds freshness,
  drift and service-health rules. promtool unit tests run in CI, and a unit
  test checks that rules only name exported metrics.

## Alternatives considered

- **Statistical tests instead of PSI.** At about 70,000 rows a window every
  difference is significant; the test measures sample size, not drift.
- **A monitoring library.** Evidently, whylogs and NannyML work on logged
  batches and are heavy for the serving image; the computation is small enough
  to own, which also lets the replay run the serving code.
- **A feature log and a batch drift job.** More flexible, but it needs a log
  pipeline and a scheduled job that do not exist. Left for when served
  features are logged for training anyway.
- **Windows counted in requests.** Six-hour windows put `hour_of_day` at PSI
  7.2 on healthy traffic; a count window's length depends on traffic, so it
  would cut the daily cycle at production rates.
- **Paging on the newest-event age.** RetailRocket traffic has 40 gaps longer
  than 90 minutes in 138 days. Only a heartbeat separates a dead writer from a
  quiet hour.
- **A fixed PSI threshold of 0.25.** Healthy daily windows reach 0.37 on
  RetailRocket.

## Consequences

- On the RetailRocket replay, none of the 20 healthy test-split windows raises
  an alarm, and a writer stopped at three different times is flagged in the
  first daily window after the stop, with the highest stable feature at PSI
  4.8 to 5.0 against a threshold of 0.6.
- A dead writer pages within about five minutes through the heartbeat; drift
  alerting is left for what freshness cannot see.
- Counting a ranked request costs 84 µs at p50 and 196 µs at p99 on one core.
- Rankers built before this load without a reference and are not monitored
  for drift.
- Windows are per replica, and a replica without ranked requests keeps its
  last PSI.
- The thresholds are measured on one dataset and one ranker; other traffic
  needs its own replay.
