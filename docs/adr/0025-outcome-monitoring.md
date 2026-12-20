# 0025. Outcome monitoring: last-touch counts in the feature writer and a report joined to the request log

**Status:** Accepted

## Context

Every signal the service had was about inputs and mechanics: freshness, drift,
latency, fallbacks, reload guardrails. None said whether users click on or buy
what is served, or whether a newly promoted model does better than the one it
replaced. The pieces existed but were never joined: clients log impressions
with `request_id`, `position` and `model_version`; the event stream carries
the views, carts and purchases that follow; and the API logs every served list
with its version.

## Decision

- **One attribution rule, the one training uses.** An interaction counts for
  the user's latest impression of the item at or before it: a click within 30
  minutes, a conversion if it is a purchase within 24 hours. A list is clicked
  or converted if any of its impressions is. Headline rates are per list.
- **Online counts in the feature writer.** `OutcomeTracker` sees every
  validated event the writer reads and exports
  `ranker_outcomes_total{model_version, unit, outcome}`. The writer serves
  metrics on `--metrics-port` (9101 in Docker Compose), which Prometheus
  scrapes. State is bounded by a conversion window of event time and by a cap
  on tracked impressions, and versions by a cap of 20 labels. The tracker is a
  fail-open boundary.
- **An offline report joined to the request log.** `make outcomes` joins
  impressions to served lists by `request_id`, takes the version from the
  server, checks that each impression's item was served at that position,
  leaves out lists whose window has not closed, and gives 95% intervals
  clustered by user (delta method).
- **One alert, on missing impressions.** No alert on click rate.

## Alternatives considered

- **Joining in the API.** Adds state and a write path to the latency-critical
  service for work that is not on the request path.
- **A separate stream consumer for outcomes.** Better isolation, but another
  process reading the same stream; the writer already validates every event.
- **Click events tagged with the list's `request_id`.** Exact attribution and
  no repeat-exposure bias, but the schema does not require it today and
  training labels use last-touch. It is the better long-term contract.
- **List-level binomial intervals.** Measured to cover 77% to 82% of the time
  when users differ, against 94% to 96% for the clustered interval.
- **Alerting on a falling click rate.** The threshold depends on traffic and
  surface, and before/after comparisons are biased.

## Consequences

- Each model version gets a click rate and conversion online within minutes
  of serving, and an offline report with intervals and data-quality counts.
- On 500 simulated runs, the clustered interval covered the true list click
  rate 93.6% to 95.4% of the time and the estimate was unbiased. In a live run
  through the API, the writer and Prometheus, online and offline counts were
  identical.
- Comparisons between versions are before and after, not randomized. In the
  live run, last-touch attribution moved 54% of simulated clicks to a later
  list showing the same item, and a planted change of +8.5 points measured
  +30.0. A causal comparison needs concurrent, randomized serving.
- The tracker cut the writer's throughput from 24,000 to 20,400 events per
  second and holds about 300 bytes per tracked impression; the default cap of
  1 million bounds it at about 300 MB.
- Online counts miss clicks that arrive before their impression on the stream
  or after a writer restart; the offline report does not.
