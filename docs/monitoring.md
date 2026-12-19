# Monitoring: freshness and drift

Most of what can go wrong with this service raises nothing. If the feature
writer dies, Redis stays reachable and serves the last values it had: every
read succeeds, nothing falls back, and latency is unchanged. The ranker keeps
scoring features that grow staler every hour. If an upstream change turns a
field into a constant, or a retrain ships with a different idea of what a
feature means, the same holds. The request metrics stay green while the
recommendations get worse, and the only place that would show is a business
metric days later.

I built two kinds of signal for this:

- **Freshness:** how old the data behind each part of serving is. Is the
  writer alive, when did the newest event reach the store, when did this
  replica last read item features, and up to when were the artifacts trained?
- **Drift:** whether the ranker is being fed what it was trained on. For every
  feature and for the calibrated score, the population stability index (PSI)
  of live traffic against a reference stored with the ranker.

Both are Prometheus metrics with alert rules in
[`deploy/prometheus/alerts.yml`](../deploy/prometheus/alerts.yml). The drift
code also runs offline in [`scripts/drift_replay.py`](../scripts/drift_replay.py),
which replays RetailRocket to measure the noise floor, the alert thresholds and
how fast a stopped writer is caught
([`reports/retailrocket/drift.md`](../reports/retailrocket/drift.md)).

## Freshness

| Metric | Written by | Means |
|---|---|---|
| `ranker_feature_writer_heartbeat_timestamp_seconds` | the writer, every 10 s, into `feat:heartbeat`; read by serving every 30 s | the writer is alive, whether or not events are arriving |
| `ranker_feature_newest_event_timestamp_seconds` | the writer's Lua script, into `feat:newest`; read by serving every 30 s | event time of the newest event the store holds |
| `ranker_feature_refresh_timestamp_seconds` | serving, after each successful item read | when this replica's item aggregates were read |
| `ranker_artifact_data_timestamp_seconds{artifact}` | serving, at start-up | the newest event the popularity, retrieval and ranker artifacts were built from |

All of them are timestamps, not ages. An age gauge is only as current as its
last update: `ranker_feature_state_age_seconds`, which predates this work, is
only updated in the refresh loop. With a timestamp, Prometheus computes
`time() - x` at evaluation time, so the age keeps growing after the process
stops updating it.

### Why a heartbeat as well as the newest event

The newest-event age mixes two things: the writer stopping, and traffic going
quiet. I measured how quiet RetailRocket gets. The subset I evaluate on has
1,683,829 events over 138 days, about 12,200 a day. Gaps between consecutive
events:

| Longer than | 10 min | 15 min | 30 min | 60 min | 90 min | 120 min | longest |
|---|---:|---:|---:|---:|---:|---:|---:|
| Gaps | 1,950 | 1,122 | 420 | 106 | 40 | 14 | 209 min |

An alert on the newest-event age that never fires on this traffic would need a
threshold of three and a half hours. So the writer writes a heartbeat key
every 10 seconds, after every poll, empty or not, and the page is on that. A
dead writer pages within about five minutes: the heartbeat is at most 10 s old
when written, serving reads it every 30 s, and the rule waits for 120 s of age
and then 2 more minutes. The newest-event rule stays, as a warning, because it
catches what the heartbeat cannot: a writer that is alive but receiving nothing,
such as a producer that stopped or moved to another topic. On this traffic it
would have fired 40 times in 138 days (gaps over 90 minutes); a busier stream
can tighten it.

## Drift

### The reference

`train_ranker` already holds out the newest slice of the training window to
calibrate the model. I fit the reference on those calibration rows, for two
reasons. They are the rows closest in time to serving. And their scores are
out of sample: the trees were not fitted on them, so their score distribution
is what the model produces on new traffic. Scores on the training rows are
more confident than any live traffic will be.

For each feature the reference holds bins and the share of rows in each:

- **Numeric features:** deciles of the calibration rows. Repeated quantiles
  merge, so a column that is 95% zeros gets fewer, wider bins rather than nine
  empty ones.
- **Categorical features** (category, surface, locale, device): one bin per
  code with at least 1% of the rows, and one bin for every other code, unseen
  ones included.
- **The calibrated score:** deciles, like a numeric feature.

Then `PSI = Σ (live − ref) · ln(live / ref)` over the bins, with both shares
floored at 1e-4 so an empty bin counts as a large shift and not an infinite
one. The reference is saved as `drift.json` in the ranker artifact, covered by
its checksum. A ranker built before this has no `drift.json`; it loads as
before, with drift monitoring off.

### Trending features

The first replay showed that one feature drifts by construction.
`item_age_days` is time since an item's first event in the store. Most items
are first seen in the first days of the data, so their ages move together, a
day per day, and in daily windows its PSI against the reference sat between
3.9 and 5.2 on perfectly healthy traffic. In production this happens too: the
store started on a given day.

I did not want a hand-written exclusion list, because which features trend
depends on the data. The reference records, for each feature, the PSI between
the older training rows and the calibration rows: the drift the feature showed
inside the training window. A feature above 0.25 there is labelled
`kind="trending"`. Its PSI is still exported, but the alert only reads
`kind="stable"`. On RetailRocket exactly one feature is trending:
`item_age_days` at 4.89. Every other feature is below 0.07. In the synthetic
replay the check also flags `user_history_len` and `user_total_positives`
(0.38), whose distributions shift as synthetic users accumulate history.

### Windows

The serving monitor (`DriftMonitor`, on top of `ranker.ranking.drift.DriftWindows`)
counts every ranked request's feature rows and scores into the current
window. A window opens at its first request and closes at the first request 24
hours later. If it holds at least 100 sampled requests, its PSI goes to the
gauges; otherwise it is dropped. The replay uses the same `DriftWindows` class,
with request time as the clock.

Windows are measured in time, not in requests, because the features have a
daily cycle. In the replay, six-hour windows put `hour_of_day` at a PSI of up
to 7.2 on healthy traffic, and the highest stable feature in a median window
was at 4.6. In 24-hour windows the median is 0.20. A window of N requests lasts
however long the traffic takes to produce them: about 33 hours on this
subset, and seconds at production rates. Time windows keep the cycle whole
whatever the traffic.

`RANKER_DRIFT_SAMPLE_EVERY` observes one ranked request in n, to cap the cost
at high traffic. `RANKER_DRIFT_WINDOW_S=0` turns monitoring off.

### Thresholds, chosen on validation and checked on test

The replay fits the ranker before RetailRocket's validation split, exactly as
an artifact built then would be, and ranks every later request with
point-in-time features from an up-to-date store. That gives 41 healthy daily
windows of about 720 requests. The rule, fixed before the run: each threshold
is twice the highest PSI seen in any healthy window that ends before the test
split, separately for the stable features and for the score. The test-split
windows then count false alarms.

| | Validation max | Threshold | Healthy test windows over it |
|---|---:|---:|---:|
| Any stable feature | 0.299 | 0.598 | 0 of 20 |
| Score | 0.073 | 0.146 | 0 of 20 |

The rules use 0.6 and 0.15. The highest stable feature over all 41 healthy
windows is `item_impressions_7d` at 0.369, and the highest score PSI is 0.074.
I chose a factor of two rather than a fixed 0.25, the usual rule of thumb,
because the healthy maximum here is already above 0.25.

### What a stopped writer looks like

The replay then serves the same requests from stores whose writer stopped at
the validation cutoff, 10 days after it, and 21 days after it (one day into the
test split). User and item aggregates stop moving, histories stop growing, and
time keeps passing.

| Writer stopped | First alarm | Highest feature in it | Stable features over 0.598 | Score alone over 0.146 |
|---|---|---|---:|---|
| at the cutoff | window ending 24.0 h later | `user_hours_since_last` 5.02 | 3 | after 96 h |
| 10 days after | window ending 24.0 h later | `user_hours_since_last` 4.80 | 3 | after 48 h |
| 21 days after | window ending 24.0 h later | `user_hours_since_last` 5.01 | 3 | after 96 h |

Every scenario raises the alarm in the first window after the stop, at about
eight times the threshold. After a week, 5 to 6 stable features are over the
threshold; after a month, 11 to 12, with the popularity features at PSI 6 to 8.
The score drifts more slowly (0.10 on day one, 0.3 to 0.6 after weeks),
because the ranker leans on retrieval rank and history matches that do not go
stale.

A stopped writer is the failure the heartbeat already catches in minutes, so
it is the easy case. It is also the only failure I can produce from the data
with nothing invented. Its value is that it calibrates the scale: a broken
pipeline moves the features by PSI 5, and healthy traffic moves them by less
than 0.4. Drift alerting is for the failures freshness cannot see: a field
that becomes constant, a unit change, a new client sending a new device or
locale, a retrain whose features mean something else.

### Cost

Counting a request is 25 binary searches and 25 bincounts over about 100 rows
(24 features and the score). Over the 30,115 ranked requests of the replay,
on one core, `DriftWindows.observe` took 84 µs at p50 and 196 µs at p99. The
slowest call took 2.5 ms; closing a window, which computes 25 PSIs, happens
once a day per replica. The ranker's
budget is 15 ms. If the monitor raises, the pipeline logs it and serves the
ranking anyway; a test checks that the served order is unchanged.

## Alert rules

| Alert | Fires when | Severity |
|---|---|---|
| `FeatureWriterDown` | heartbeat older than 2 min, for 2 min | page |
| `ItemFeaturesNotRefreshed` | some replica's item read older than 5 min, for 5 min | page |
| `ItemFeatureReadsFailing` | 3 or more failed item reads in 10 min | warning |
| `FeatureEventsStale` | newest event older than 1 h, for 30 min | warning |
| `ArtifactSyncFailing` | a kind not pulled from object storage for 10 min, for 5 min | warning |
| `ArtifactDataOld` | an artifact's data older than 7 days, for 1 h | warning |
| `RankerFeatureDrift` | a stable feature's PSI above 0.6 in the last window | warning |
| `RankerScoreDrift` | score PSI above 0.15 in the last window | warning |
| `RankerErrors` | any `ranker_error` fallback in 10 min | page |
| `HighFallbackRate` | over 10% of recommendations from a fallback, for 10 min | warning |
| `BreakerOpen` | a circuit breaker open for 5 min | warning |
| `LatencyBudget` | recommend p99 above 50 ms, for 10 min | warning |
| `ModelReloadRefused` | a published model refused by hot reload in the last hour | warning |
| `ModelRolledBack` | swapped-in models rolled back on probation in the last hour | warning |

`RankerErrors` through `LatencyBudget` are the signals the operations guide
already named as the ones I would alert on first; they are now rules.
`ModelReloadRefused` and `ModelRolledBack` belong to [hot reload](serving.md#hot-reload).

Timestamp gauges read 0 until they are first set, and a service without an
online store never sets them, so the freshness rules drop zero-valued series
with `> 0` before computing an age. A replica whose very first item read fails
has no refresh time to age; `ItemFeatureReadsFailing` covers it. Drift rules
have no `for`: a window's PSI stands for a whole day, and waiting would only
delay a day-old signal.

`deploy/prometheus/alerts_test.yml` holds promtool unit tests: the writer-down
timeline, silence without an online store, a trending feature ignored while a
stable one fires, a ranker error paging, a refused reload warning, and a
rollback warning without counting as a refused reload. `make alerts` runs them in the
Prometheus image, and CI runs `make alerts`. A unit test checks that every
metric a rule names is one the service exports, so a renamed metric cannot
silently disable an alert. Docker Compose mounts the rules into Prometheus.

## Alternatives I rejected

- **Statistical tests (Kolmogorov–Smirnov, chi-squared).** With about 70,000
  rows in a daily window, every real difference is significant, and the
  p-value says nothing about size. PSI is a magnitude, and it is comparable
  across features with different units.
- **Monitoring means or quantiles.** A mean misses shape changes: a feature
  going bimodal can keep its mean. A threshold on means also needs a scale
  per feature.
- **A monitoring library (Evidently, whylogs, NannyML).** These compute on
  batches of logged data, and they would add a large dependency to the serving
  image for something that is a hundred lines of NumPy. Doing it in process
  also let the replay use exactly the serving code.
- **Logging features and computing drift in a batch job.** That is the more
  flexible design: any window, any reference, any slice. It needs a feature
  log of about 100 rows × 24 floats per request, and a job to read it. The
  gauges work now with nothing new to run. A feature log would also enable
  training on served features, which is a reason to build it later.
- **A reference from the whole training window.** Older rows describe traffic
  further from serving and are scored in sample. I use them only to measure
  each feature's trend.
- **Windows counted in requests.** Measured above: they cut the daily cycle
  at production rates.
- **Paging on the newest-event age.** Measured above: on quiet traffic it
  cannot tell a dead writer from a quiet hour.

## Dashboards

Grafana in Docker Compose (port 3000) starts with Prometheus as its data source
and three dashboards in a "Ranker" folder:

| Dashboard | Answers | Panels |
|---|---|---|
| Ranker: serving | Is the service answering, fast enough, and from the models? | Firing alerts; requests per second, 5xx share, p99 against the 50 ms budget, fallback share; latency quantiles; requests by status; fallbacks by reason; load shedding; result-cache hit ratio and errors; circuit breakers; event-loop lag; handler against end-to-end p99 |
| Ranker: features and drift | Is the data behind the models fresh, and do live inputs look like training? | Ages of the writer heartbeat, newest event, oldest item refresh and oldest artifact data; feature reads by source; feature-store errors; PSI of stable features, of the score and of trending features over time; the latest PSI per feature; drift windows closed |
| Ranker: releases | What is serving, how it got there, and what was refused? | Versions serving on each replica; time since the last load; refusals and rollbacks in 24 hours; reload outcomes and load time; shadow overlap and requests; event-loop lag; artifact pulls, pulled bytes and time since the last good pull |

Where an alert stands behind a panel, the panel's red threshold is the alert's
and its description names the alert, so the two cannot disagree about what
"bad" is; orange marks are earlier warnings with no alert. Releases depend on a metric added for them,
`ranker_model_info{component, version}`, set to 1 for each version the serving
pipeline uses and cleared at every swap.

**Dashboards as code.** The JSON files in `deploy/grafana/dashboards/` are
generated by `scripts/build_dashboards.py` (`make dashboards`), and Grafana
loads them read-only. Grafana's JSON is long and repetitive: the three files
have 626 to 796 lines each for 37 panels in all, and most of it is
the same layout, data source and threshold boilerplate. Generating it keeps
that consistent, keeps diffs small, and lets tests read the queries. Tests check
that the committed files are exactly what the script writes, that every
`ranker_*` series a query uses is one the service exports, that panels use the
provisioned data source, and that panels fit the grid without overlapping.
`make alerts`, which CI runs, also turns every query into a recording rule and
has promtool check its syntax.

**Checked against live data.** I ran the whole stack locally: the feature
writer on Redis, a local S3 with the RetailRocket artifacts, the puller, the
API at 50 requests per second with short drift windows and a shadow trial, a
publish two minutes in, and Prometheus with the alert rules. All 44 queries
parsed, and 41 returned data. The other three were "Fallbacks by reason" and
the two result-cache queries: every user in that run had history and the cache
was off. A run with unknown users filled the fallback panel. The dashboards
are checked as data, not as pictures: I have not reviewed their rendering in
Grafana itself.

## Limitations

- **Each replica has its own windows.** With N replicas, each sees 1/N of the
  traffic, so the minimum of 100 requests applies per replica. The rules take
  the maximum across replicas.
- **A replica that stops receiving ranked requests keeps its last PSI.** The
  window only closes on a request, so the gauges do not age.
- **The thresholds come from one dataset.** 0.6 and 0.15 are measured on the
  RetailRocket subset with the two-tower-fed ranker. A deployment on other
  traffic should run the replay on its own data and set its own.
- **On synthetic data `retrieval_score` drifts from day one** (PSI about 2.9).
  The ranker's training rows take their scores from a candidate model fitted
  at the start of the training window, and serving uses the final retriever,
  whose scores are distributed differently. That is a real difference between
  training and serving, and the monitor surfaces it. On RetailRocket the same
  feature stays at a median of 0.03.
- **Outcomes are not monitored.** Click-through or conversion on served lists
  needs the event stream joined to the request log, which nothing does yet.
  Neither are labels in the drift sense.
- **The ingestion processes export no metrics endpoint**, so
  `ranker_ingest_lag_seconds` and the other ingest counters are not scraped
  and have no rules. The heartbeat is the writer's only signal.
