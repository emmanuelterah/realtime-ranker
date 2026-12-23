# Monitoring: freshness, drift and outcomes

Most of what can go wrong with this service raises nothing. If the feature
writer dies, Redis stays reachable and serves the last values it had: every
read succeeds, nothing falls back, and latency is unchanged. The ranker keeps
scoring features that grow staler every hour. If an upstream change turns a
field into a constant, or a retrain ships with a different idea of what a
feature means, the same holds. The request metrics stay green while the
recommendations get worse, and the only place that would show is a business
metric days later.

I built three kinds of signal for this:

- **Freshness:** how old the data behind each part of serving is. Is the
  writer alive, when did the newest event reach the store, when did this
  replica last read item features, and up to when were the artifacts trained?
- **Drift:** whether the ranker is being fed what it was trained on. For every
  feature and for the calibrated score, the population stability index (PSI)
  of live traffic against a reference stored with the ranker.
- **Outcomes:** whether users respond to what is served. Click-through and
  conversion of served lists per model version, counted online by the feature
  writer and reported offline, with intervals, from the event stream joined to
  the request log. This is the business metric, measured in minutes rather than
  days.

Freshness and drift are Prometheus metrics with alert rules in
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
| Score | 0.022 | 0.044 | 0 of 20 |

The rules round these up, to 0.6 and 0.05. The highest stable feature over
all 41 healthy windows is `user_total_positives` at 0.299. The highest score
PSI is 0.049, in the window that straddles the split, which counts as
neither; it is above the computed 0.044 and below the rule's 0.05, so the
score threshold has little room. I chose a factor of two rather than a fixed
0.25, the usual rule of thumb, because the healthy feature maximum is already
above 0.25.

These numbers use the round 4 two-tower model
([ADR 0030](adr/0030-user-tower-options.md)). With the earlier model the
score threshold was 0.146 (rule 0.15) and the healthy score maximum 0.074:
the current ranker's scores move less from day to day.

### What a stopped writer looks like

The replay then serves the same requests from stores whose writer stopped at
the validation cutoff, 10 days after it, and 21 days after it (one day into the
test split). User and item aggregates stop moving, histories stop growing, and
time keeps passing.

| Writer stopped | First alarm | Highest feature in it | Stable features over 0.598 | Score alone over 0.05 |
|---|---|---|---:|---|
| at the cutoff | window ending 24.0 h later | `user_hours_since_last` 5.02 | 3 | after 24 h |
| 10 days after | window ending 24.0 h later | `user_hours_since_last` 4.79 | 3 | after 48 h |
| 21 days after | window ending 24.0 h later | `user_hours_since_last` 5.01 | 3 | after 48 h |

Every scenario raises the alarm in the first window after the stop, at about
eight times the threshold. After a week, 6 to 7 stable features are over the
threshold; after a month, 11 to 12, with the popularity features at PSI 6 to 8.
The score drifts more slowly (0.04 to 0.06 on day one, 0.14 to 0.34 after two
weeks), because the ranker leans on retrieval scores and history matches that
do not go stale.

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
| `FeatureStoreMemoryHigh` | feature store Redis above 85% of `maxmemory`, for 15 min | warning |
| `ArtifactSyncFailing` | a kind not pulled from object storage for 10 min, for 5 min | warning |
| `ShippingFailing` | a stream's files not all shipped to object storage for 15 min, for 5 min | warning |
| `ArtifactDataOld` | an artifact's data older than 7 days, for 1 h | warning |
| `RankerFeatureDrift` | a stable feature's PSI above 0.6 in the last window | warning |
| `RankerScoreDrift` | score PSI above 0.05 in the last window | warning |
| `RankerErrors` | any `ranker_error` fallback in 10 min | page |
| `HighFallbackRate` | over 10% of recommendations from a fallback, for 10 min | warning |
| `BreakerOpen` | a circuit breaker open for 5 min | warning |
| `LatencyBudget` | recommend p99 above 50 ms, for 10 min | warning |
| `ModelReloadRefused` | a published model refused by hot reload in the last hour | warning |
| `ModelRolledBack` | swapped-in models rolled back on probation in the last hour | warning |
| `ImpressionsMissing` | the writer reads events and the API serves lists, but no impressions arrive for 15 min, for 15 min | warning |
| `CanaryDegraded` | an experiment's candidate arm degrades over 5 points more often than its control over 10 min, for 5 min | warning |
| `IngestionDown`, `IngestionRejecting`, `IngestionLagging` | ingestion has not polled for 2 min; over 1% of events rejected; p99 event lag over 60 s | warning |

`RankerErrors` through `LatencyBudget` are the signals the operations guide
already named as the ones I would alert on first; they are now rules.
`ModelReloadRefused` and `ModelRolledBack` belong to [hot reload](serving.md#hot-reload),
`ImpressionsMissing` to [outcomes](#outcomes), `CanaryDegraded` to
[canaries](experiments.md#serving-a-canary), and the three ingestion alerts to
[the data pipeline](data-pipeline.md#metrics-and-alerts).

Timestamp gauges read 0 until they are first set, and a service without an
online store never sets them, so the freshness rules drop zero-valued series
with `> 0` before computing an age. A replica whose very first item read fails
has no refresh time to age; `ItemFeatureReadsFailing` covers it. Drift rules
have no `for`: a window's PSI stands for a whole day, and waiting would only
delay a day-old signal.

`deploy/prometheus/alerts_test.yml` holds promtool unit tests: the writer-down
timeline, silence without an online store, a trending feature ignored while a
stable one fires, a ranker error paging, a refused reload warning, a
rollback warning without counting as a refused reload, and impressions
stopping while traffic continues (with silence when no writer is scraped), and
a canary arm degrading against control. `make alerts` runs them in the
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
| Ranker: features and drift | Is the data behind the models fresh, and do live inputs look like training? | Ages of the writer heartbeat, newest event, oldest item refresh and oldest artifact data; feature reads by source; feature-store errors; feature-store memory against its limit; PSI of stable features, of the score and of trending features over time; the latest PSI per feature; drift windows closed; ingested events by result, ingestion lag and flush time, time since ingestion last polled |
| Ranker: releases | What is serving, how it got there, what was refused, and how users responded? | Versions serving on each replica; time since the last load; refusals and rollbacks in 24 hours; reload outcomes and load time; shadow overlap and requests; event-loop lag; artifact pulls, pulled bytes and time since the last good pull; the running experiments, and requests, degraded share and p99 by experiment and arm; list click rate and conversion by version; lists shown by version; feature-writer events |

Where an alert stands behind a panel, the panel's red threshold is the alert's
and its description names the alert, so the two cannot disagree about what
"bad" is; orange marks are earlier warnings with no alert. Releases depend on a metric added for them,
`ranker_model_info{component, version}`, set to 1 for each version the serving
pipeline uses and cleared at every swap.

**Dashboards as code.** The JSON files in `deploy/grafana/dashboards/` are
generated by `scripts/build_dashboards.py` (`make dashboards`), and Grafana
loads them read-only. Grafana's JSON is long and repetitive: the three files
have 796 to 1,073 lines each for 50 panels in all, and most of it is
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
was off. A run with unknown users filled the fallback panel. The four outcome
panels came later and were checked in the [outcome run](#checked-end-to-end),
and the four canary panels in the
[two-replica canary run](experiments.md#two-replicas-live-through-object-storage).
The feature-store memory panel has not run against live data.
The dashboards
are checked as data, not as pictures: I have not reviewed their rendering in
Grafana itself.

## Scraping in Kubernetes

Docker Compose gives each process its own container and scrape job. In
Kubernetes three of them are sidecars: the artifact puller (port 9100) and the
request-log shipper (9104) in each API pod, and the event shipper (9105) in the
ingester pod. The pods carry the usual `prometheus.io` annotations, and those
name a single port per pod, so a cluster Prometheus scraped the API, writer and
ingester and none of the sidecars. `ArtifactSyncFailing`, `ShippingFailing` and
the three artifact-pull panels then had nothing to read, and nothing loaded the
alert rules in the cluster either
([ADR 0037](adr/0037-scraping-sidecars-in-kubernetes.md)).

I named every sidecar's metrics port `<something>-metrics` (`sync-metrics`,
`ship-metrics`) and scrape by that name, two ways:

- **Without the Prometheus Operator,** `deploy/prometheus/kubernetes.yml` has
  two pod-discovery jobs and loads `alerts.yml`. `ranker-pods` is the usual
  annotation job. `ranker-sidecars` keeps, on annotated pods, only the ports
  whose name ends in `-metrics`, and labels each series with its pod and
  container. The annotated ports are named `http` and `metrics`, so no port is
  scraped by both.
- **With the Operator,** the opt-in `deploy/k8s/monitoring` component has a
  `PodMonitor` that lists the four port names (`http`, `metrics`,
  `sync-metrics`, `ship-metrics`) for the API, writer and ingester pods, and a
  `PrometheusRule` that `scripts/build_prometheus_rule.py` generates from
  `alerts.yml`.

I rejected a single job keeping ports named `http`, `metrics` or `*-metrics`:
`http` is too common a name to mean "serves metrics", and many clusters already
run the annotation job, so the sidecar job is the only addition they need. A
ServiceMonitor would need every sidecar port on a Service, and the writer and
ingester have none. Serving the sidecars' metrics from the main process would
tie each sidecar's health to the API's, which is what separate processes
avoid. The component is not in `full/`, because applying a PodMonitor to a
cluster without the Operator's CRDs fails.

**Tests.** One test merges every overlay's patches into the pods as `full/`
runs them, finds each container that serves metrics (from `--metrics-port`,
the writer and ingester ConfigMaps, and the puller's default), applies the
relabel rules of `kubernetes.yml` to the targets pod discovery would give, and
checks that each metrics port is scraped exactly once and nothing else is.
With the sidecar job removed it fails; with its regex widened to
`(.*-)?metrics` it fails on the writer and ingester being scraped twice.
Another checks that the PodMonitor selects exactly the pods with metrics and
names exactly their ports, and a third that `prometheus-rule.yaml` is what the
script writes. `make alerts` also runs `promtool check config` on
`kubernetes.yml`.

**Checked against Prometheus.** I have no cluster here, so I served the pods
from a fake Kubernetes API: a small HTTP server answering Prometheus's list and
watch requests with the three Deployments and the Redis StatefulSet of the
full overlay, patches merged, every pod at 127.0.0.1. The real puller and both
shippers ran against moto as S3 on their ports, and a stub served one gauge on
the API, writer and ingester ports. Prometheus 3.5 ran with the scrape
interval at 2 s:

| Config | Targets | Sync and ship series |
|---|---:|---:|
| Annotation job only | 3 | 0 |
| Both jobs in `kubernetes.yml` | 6 | 38 |

The series count leaves out the `_created` series of counters.

Prometheus discovered the native sidecars, which Kubernetes lists as init
containers, and the feature-store Redis, which has no annotations, got no
target. Then I stopped moto and added a segment and an event file. Polling
the alerts every 30 s, `ArtifactSyncFailing` was pending for every kind by 601 s
and firing by 902 s, and `ShippingFailing` was pending for both streams by
902 s and firing by 1,202 s: their 10 and 15 minute thresholds plus 5 minutes of
`for`, each within one 30 s polling step.

**Limits.**

- The fake API gives every pod the same address and one replica each, and the
  stub stands in for the main processes, which the annotation job already
  scraped before. I have not run either method in a real cluster, nor the
  PodMonitor through an Operator.
- The two alerts take the minimum over the series that exist. A sidecar that
  is not running exports none, so they cover only running sidecars; a
  crash-looping one shows in its pod's restarts.
- The promotion and compaction Jobs serve no metrics, so neither method
  scrapes them; a failed Job shows only in Kubernetes.

## Outcomes

Freshness and drift say whether the models are fed what they expect. Neither
says whether users like what they get. A retrain can pass every gate, every
drift check and every guardrail of probation, and still serve lists that
people click less. Until now, the only record of that was the request log on
one side and the event stream on the other, with nothing joining them.

### What is counted

Clients log an `impression` event for every item they show, with the
response's `request_id`, the item's `position` and the `model_version`. The
event schema already requires `request_id` and `position` on impressions. A
view, add-to-cart or purchase of an item then counts for:

1. **the impression in the list it names**, if it carries the `request_id` of
   a list that showed the item to that user at or before it;
2. otherwise, **the user's latest impression of that item at or before it**
   (last-touch), including when the list it names did not show the item.

It counts:

- as a **click** if it comes within the click window (30 minutes by default),
- as a **conversion** if it is a purchase within the conversion window
  (24 hours by default).

A **list** is one `request_id`. It is clicked or converted if any of its
impressions is. The headline rates are per list: *list click rate* (lists with
a click / lists shown) and *list conversion* (lists with a purchase / lists
shown). Impression click rate and click rate by position are in the report too.

I built last-touch first because it is the rule the training labels used:
`ranker.training.dataset` credited outcomes with the same ASOF join
(`o.ts >= i.ts` on user and item). It needs nothing from clients beyond
impressions, but it guesses which list a click came from, and the measurements
below show how badly that guess can go. A tag on the click removes the guess;
last-touch stays as the fallback for clients that do not send one. Training
labels, the offline report and the online counts all use the same two-step
rule, so a model that scores well offline is judged online on the same
definition of success. Per-list rates are the
headline because a list is the unit the model produces, and the unit that
releases change. Impressions within one list are not independent, so their
rate is reported without an interval.

### Two paths: online counts and an offline report

**Online.** The feature writer already reads every event from the stream, so it
counts outcomes as they arrive (`ranker.ingestion.outcome_tracker`). It holds
the latest impression per (user, item) and each list's state, for one
conversion window of event time behind the newest event. It exports
`ranker_outcomes_total{model_version, unit, outcome}`, where `unit` is
`impression` or `list` and `outcome` is `shown`, `clicked` or `converted`,
on `--metrics-port` (9101 in Docker Compose and Kubernetes). The writer also
exports `ranker_feature_store_memory_bytes` and
`ranker_feature_store_maxmemory_bytes`, read from Redis at each heartbeat,
`ranker_feature_writer_events_total{result}` and
`ranker_outcome_attribution_total{method}`, which counts interactions credited
by their list (`list`), by last-touch because untagged (`last_touch`), by
last-touch although tagged (`fallback`, a list that did not show the item), or
not at all (`none`). A rising `fallback` points at a client sending wrong ids. The releases dashboard plots the
list click rate over an hour and conversion over six hours per version.

The tracker is a fail-open boundary: an error in it is logged and the features
are still written. It keeps every impression by (`request_id`, item), with
the latest per (user, item) for last-touch, and at most
`RANKER_OUTCOME_MAX_TRACKED` impressions
(1,000,000 by default) and as many lists. Past that, the oldest go and
`ranker_outcome_evictions_total` counts them. At most 20 distinct versions get
their own label; later ones are counted as `other`, so a client that sends
junk versions cannot grow the label set without bound.

**Offline.** `make outcomes` (`python -m ranker.offline.outcomes`) reads the
events from the offline store, or any Parquet or JSONL file, and the API's
request log. It joins each impression to the served list by `request_id` and
writes `reports/outcomes.json` with a printed summary:

```
4800 lists, 48000 impressions; 0 lists not in the request log, 0 impressions not in their served list
version                         lists               list CTR             conversion
ranker-live-1                    2471  15.38% [14.09, 16.67]                    n/a
ranker-live-2                    2329  45.38% [43.66, 47.11]                    n/a
ranker-live-1 -> ranker-live-2: list CTR 30.01% [27.85, 32.16], conversion n/a
```

That output is from the live run below, and the gap between the two versions
there is mostly an artifact of attribution, which the section on
[before and after](#before-and-after-is-not-an-ab-test) explains.

The join to the request log is what the online path cannot do:

- **The version is the server's.** The request log records what the API
  served, so a client that echoes a stale or wrong `model_version` is
  corrected and counted (`impressions_with_other_version`).
- **Attribution counts.** `credited_by_list`, `credited_by_last_touch` and
  `tagged_credited_by_last_touch` show how much of the data the exact rule
  covers.
- **Integrity checks.** `impressions_not_in_served_list` counts impressions
  whose item is not at that position of the served list, and
  `lists_not_in_request_log` counts lists the API has no record of. Either
  points at a client bug or a lost log.
- **Coverage.** `request_log_lists_without_impressions` counts served lists
  nobody saw.
- **Buckets.** Click rate per serving bucket (ranked or a fallback path).

A list whose click window has not closed by the newest event in the data is
left out of the click rate, and likewise for conversion. Otherwise the most
recent version would always look worse, because its clicks have not happened
yet. In a short run the conversion window has not closed for any list, which
is why the example shows `n/a`.

### Intervals that account for repeat users

One user contributes many lists, and a user who clicks a lot clicks on all of
them. Treating lists as independent gives intervals that are too narrow. The
report treats each rate as a ratio of per-user sums, R = Σy / Σx, and uses the
delta-method variance clustered by user:

    var(R) = n / (n − 1) · Σ (y_u − R·x_u)² / (Σ x_u)²

I measured coverage on simulated traffic where the true rates are known. There
were 1,000 users with click propensities drawn from a gamma distribution
(shape 2, mean 1), so users differ the way real ones do. Lists per user were
geometric with mean 6, and each list had 10 items. The click probability was
the version's rate divided by log2(position + 1), and 5% of clicks became
purchases. Each version served for a week. I ran this 500 times through the
report's own code (see [Method](#method)):

| | Version 1 | Version 2 |
|---|---|---|
| True list click rate | 34.47% | 36.97% |
| Mean estimate | 34.47% | 36.94% |
| Clustered 95% interval: coverage | 95.4% | 93.6% |
| List-level binomial interval: coverage | 82.0% | 77.2% |
| Clustered conversion interval: coverage | 95.6% | 94.0% |

With 500 runs, a coverage estimate has a standard error of about 1 point, so
93.6% to 95.6% is consistent with the nominal 95%. The binomial interval
ignores users and misses the truth about one time in five. The clustered
interval is wider (3.9 points against 2.4 on average), and that width is the
honest uncertainty.

The interval of a change between two versions treats them as independent.
The same users appear under both, so the two rates are positively correlated,
and that interval is conservative: it covered the true change in 98.4% of runs.

### Checked end to end

I ran the API on the RetailRocket two-tower and ranker artifacts at 40
requests per second for two minutes, for 2,000 RetailRocket users. A second
ranker version was published after one minute and swapped in by hot reload.
All 4,800 requests returned 200 and were ranked (2,471 lists by
`ranker-live-1`, 2,329 by `ranker-live-2`).
[`scripts/simulate_outcomes.py`](../scripts/simulate_outcomes.py) then
played the client. It turned every served list in the request log into
impressions, clicked each with the planted rate (0.10 for the first version,
0.13 for the second, at position 1) over log2(position + 1), and made 5% of
clicks purchases. It printed the expected list click rates: 37.34% and 45.83%.

The simulated stream went through the feature writer with outcome tracking
and a metrics endpoint, paced over 150 seconds, with Prometheus scraping it and
the API, and with the alert rules loaded. The results:

- **Online and offline agree exactly.** The writer counted 380 clicked of
  2,471 lists and 1,057 of 2,329; the offline report gave the same 15.38% and
  45.38%. The dashboard query read 15.8% and 46.9%, because `rate()`
  extrapolates each series to the window's edges. The parity also holds as a
  unit test on a simulated stream.
- **The request log join was clean.** There were 0 lists missing from the log
  and 0 impressions outside their served list, and `ImpressionsMissing` stayed
  quiet.
- **The report recovered the planted rates** when attribution was not in
  play. Keeping only each user's first list (1,823 lists) gave 37.54%
  [35.01, 40.06] for the first version against 37.34% planted, 47.45%
  [42.61, 52.28] for the second against 45.83%, and a change of +9.9 points
  [4.5, 15.4] against +8.5.

### Before and after is not an A/B test

With every list kept, the first version measured 15.4% where 37.3% was planted,
and the change came out at +30.0 points [27.9, 32.2] for a planted +8.5.
Nothing in the counting was wrong; attribution did it. Each of the 2,000 users
was served about every 50 seconds, and with no online features in the run, the
ranker showed a user the same items each time. A simulated click 2 to 300
seconds after a list often came after a newer list showing the same item, and
last-touch credited the newer one. 1,375 of the 2,535 clicks (54%) moved to a
later list. Of the first version's 1,160 clicks, 627 moved to lists served by
the second version after the swap.

That is the general problem with comparing versions served one after the
other: they differ in time, in who was active, and, as here, in which version
was last to show an item before a click. The intervals cover sampling noise,
not that bias. The report therefore labels a change "before → after", and the
dashboard says when to doubt a falling line. A causal comparison needs both
versions serving at once to randomly assigned users, which
[canaries and A/B tests](experiments.md) provide. Randomization removes the
bias between versions, but not the dilution: in the same kind of run the A/B
difference shrank towards zero instead of growing. The attribution problem
gets smaller in real traffic, where a user rarely requests the same surface
every minute, and goes away only when clients tag clicks with their list.

### Tagging clicks with their list

I reran the same served lists through the simulator with a share of clicks and
purchases tagged with their list's `request_id` (`--tag-share`). Planted rates
were unchanged: 37.34% and 45.83% expected, a change of +8.5 points.

| Clicks tagged | First version | Second version | Change | Credited by list |
|---:|---|---|---|---:|
| 0% | 15.46% [14.10, 16.81] | 45.86% [44.15, 47.56] | +30.4 [28.2, 32.6] | 0 of 2,655 |
| 50% | 28.17% [26.36, 29.98] | 49.46% [47.55, 51.37] | +21.3 [18.7, 23.9] | 1,316 of 2,655 |
| 100% | 37.56% [35.63, 39.48] | 47.23% [45.19, 49.27] | +9.7 [6.9, 12.5] | 2,655 of 2,655 |

With every click tagged, both versions' intervals contain their planted rates
and the change contains +8.5, on every list rather than only each user's first.
Tagging half the clicks removed about two fifths of the error in the change
(+21.3 against +30.4 for a planted +8.5); only full tagging removed it. (The 0% row differs slightly from the run above because the simulator draws
one more random number per click.) What remains is a before-and-after
comparison, so time and audience still differ between versions; the tag only
removes the attribution error.

### Cost

- **Online.** The tracker handles about 154,000 events per second on one core
  (6.5 µs each), and holds about 440 bytes per tracked impression, lists
  included: 420 MB for 1 million. Keeping every impression by list for tagged
  clicks, rather than only the latest per (user, item), cost 1.8 µs and 140
  bytes per impression over last-touch alone (4.7 µs and 300 bytes). In the
  feature writer, reading the 50,655 events of the fully tagged live run from
  a file into Redis, the median of three runs went from 23,400 events per
  second without tracking to 19,100 with it. The cap of 1 million tracked
  impressions bounds memory at about 440 MB. At 1,000
  impressions per second it holds about 17 minutes, less than the default
  click window. A busier deployment should raise the cap or accept that late
  clicks and conversions are counted only offline; `ranker_outcome_evictions_total`
  shows when that happens.
- **Offline.** DuckDB builds the report in 2.9 to 3.0 seconds for 2.4 million
  impressions and 240,000 lists, and in 6.8 seconds for 5.4 million impressions,
  with peak memory of 1.1 to 1.2 GB and 2.1 GB. The temporary tables live in memory, so
  a larger log should be reported in time slices or with a DuckDB memory limit
  so it spills to disk.

### Method

- Coverage: a scratch script generated each simulated run as Parquet with
  NumPy and called `ranker.offline.outcomes.report` on it. True rates came from
  2 million propensity draws. A final unrelated event 20 days after the start
  closed every window. Each run took 0.47 s for about 122,000 events.
- Live run: the API ran under uvicorn with `RANKER_RELOAD_INTERVAL_S=1`, no
  shadow trial and no probation, and logged at INFO to a file. A local
  Prometheus 3.5 scraped it and the writer every 5 seconds with
  `deploy/prometheus/alerts.yml` loaded.
- Costs: `time.perf_counter` around `observe_many` for 1,043,731 events
  (100,000 lists) held in memory, with resident memory read before and after;
  the writer runs used a local Redis; peak memory of the offline report is
  `ru_maxrss` of a process that only ran the report.

### Alternatives I rejected

- **Joining in the API.** The API could remember what it served and receive
  clicks. That adds state and a write path to the latency-critical service for
  something that is not on the request path.
- **A separate consumer for outcomes.** Cleaner failure isolation, but one
  more process to deploy and watch, reading the same stream as the writer. The
  writer already validates every event; the tracker cuts its throughput by 15%
  and cannot stop it.
- **Counting from the request log online.** The request log has a salted user
  hash, not the user id the events carry, and joining two streams online needs
  a buffer for whichever side arrives late. The offline report does that join
  where it is cheap.
- **Requiring the tag.** Crediting only tagged interactions would make every
  count exact, but a client that does not tag yet would show no clicks at all.
  Falling back to last-touch keeps it measured while tagging rolls out, and the
  attribution counts show how much of the data each rule covers.
- **Attribution by list only in monitoring.** Training labels could have kept
  pure last-touch. Then a model would be trained on one definition of a click
  and judged on another; the same two-step rule applies in all three places.
- **Bootstrap intervals.** A user-level bootstrap needs hundreds of
  resamples of every user's counts. The delta method is closed-form, and its
  coverage is measured above.
- **An alert on falling click rate.** What counts as a fall depends on traffic,
  season and surface, and before/after comparisons are biased as measured
  above. I alert only on missing impressions, which is unambiguous, and leave
  the rate to the dashboard and the report.

## Limitations

- **Each replica has its own windows.** With N replicas, each sees 1/N of the
  traffic, so the minimum of 100 requests applies per replica. The rules take
  the maximum across replicas.
- **A replica that stops receiving ranked requests keeps its last PSI.** The
  window only closes on a request, so the gauges do not age.
- **The thresholds come from one dataset.** 0.6 and 0.05 are measured on the
  RetailRocket subset with the two-tower-fed ranker. A deployment on other
  traffic should run the replay on its own data and set its own. The score
  threshold also moved from 0.15 to 0.05 when the two-tower model changed,
  so it should be re-derived after any retrieval change.
- **On synthetic data `retrieval_score` drifts from day one** (PSI about 2.9).
  The ranker's training rows take their scores from a candidate model fitted
  at the start of the training window, and serving uses the final retriever,
  whose scores are distributed differently. That is a real difference between
  training and serving, and the monitor surfaces it. On RetailRocket the same
  feature stays at a median of 0.03.
- **The outcome report compares versions before and after.** A change in
  click rate there mixes the model with time and with attribution, as
  measured above; a randomized comparison is the
  [A/B analysis](experiments.md#the-analysis) of a canary.
- **Online outcome counts depend on stream order.** The tracker credits an
  interaction only to an impression it has already seen. Kafka keys events by
  user, so one user's events stay in order, but a client that sends a click
  before its impressions loses it online; the offline report still counts it.
  A writer restart forgets tracked impressions, so their later clicks are
  missed online.
- **Ingestion lag is measured on event time.** A client whose clock is
  wrong, or a replay of old events, shows up as lag.
