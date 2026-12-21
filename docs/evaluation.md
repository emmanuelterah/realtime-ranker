# Evaluation

An offline metric is only useful if it predicts what happens online. Most of
the ways it fails to do that come from the evaluation setup rather than the
model: labels that see the future, splits that let a user's later behaviour
leak into training, or numbers that cannot be reproduced. This guide describes
how I built labels, splits and metrics to avoid those failures, and how gates
turn metrics into a promotion decision.

```
snapshot ─► impressions + outcomes ─► ASOF attribution ─► mature labels
         ─► time boundaries + cold-user holdout ─► fit before cutoff ─► score after
         ─► metrics with intervals ─► gates ─► report (JSON + markdown)
```

## Labels

An impression gets a graded label from what the user did next:

| Outcome | Grade |
|---|---:|
| none | 0 |
| view | 1 |
| add to cart | 2 |
| transaction | 3 |

An outcome that carries the `request_id` of a list that showed its item is
credited to **that impression**. Any other outcome is credited to the **most
recent impression of the same (user, item) at or before it**, using a DuckDB
`ASOF JOIN`. Either way the outcome must have happened within 24 hours of the
impression. An impression's label is the highest grade credited to it. The
synthetic and RetailRocket events carry no such tags, so their labels are
last-touch; I checked that adding the tagged path left every label of both
datasets unchanged. The same rule credits clicks in
[outcome monitoring](monitoring.md#what-is-counted).

Two details keep this deterministic and honest:

- When several impressions share the same user, item and timestamp, only the
  one with the smallest id is a join candidate. Otherwise the ASOF match could
  pick a different row on a different run.
- Impressions younger than the window at snapshot time are **immature**: their
  outcomes may still arrive. They are dropped rather than counted as
  negatives. The report states the share of impressions that were mature.

An outcome that happened before an impression can never label it. A test
asserts exactly that.

## Splits

Splits are by time only. I take the span of mature impressions and cut it at
fixed fractions:

| Split | Share of the span |
|---|---:|
| train | first 70% |
| val | next 15% |
| test | last 15% |

A random split would let a user's later clicks into training while their
earlier ones are scored, and typically inflates metrics by a wide margin.

A salted hash of `user_id` places about 5% of users in a **cold-start
holdout**. Their impressions are excluded from train and val, their events are
excluded from every fit, and they appear only in test, as their own segment.
Hashing (rather than sampling) makes membership stable across runs and across
changes to the rest of the data.

## Point-in-time rules

Models see history through one function: `Dataset.fit_events(cutoff)`. It
returns positive interactions strictly before `cutoff`, without cold-start
users. Every model, from popularity to the ranker, is fitted through it.

The ranker needs more than that, because one of its inputs is another model.
It learns from requests in a window before the cutoff, ending one label window
early so every training label has settled, and it sees candidates and
features computed before that window starts. The
[ranking guide](ranking.md#training-without-leakage) explains why and shows
the timeline.

The popularity builder adds a second line of defence: `build_from_events`
raises `LeakageError` if it receives any event at or after its as-of instant,
instead of quietly filtering it out. A caller that passes future events has a
bug, and I want that bug to be loud.

Models that use history (ALS and two-tower) also receive, for each scored
request, the user's last 20 positive interactions **strictly before the
request time**. That is what the online feature store holds at that moment;
[Online features](features.md#parity) shows the two agree.

The tests in `tests/leakage` check each rule directly:

| Test | Fails if |
|---|---|
| `test_fit_refuses_future_events` | The builder accepts an event at its as-of instant |
| `test_fit_events_are_strictly_before_cutoff` | `fit_events` returns anything at or after the cutoff |
| `test_future_events_do_not_change_a_fit` | Adding events after the cutoff changes the fitted artifact |
| `test_shifting_the_cutoff_back_changes_the_fit` | Moving prediction time earlier leaves the fit unchanged, which would mean it ignores time |
| `test_decay_reference_is_the_cutoff_not_the_wall_clock` | Popularity decays from the current time instead of the cutoff |
| `test_splits_are_strictly_ordered_in_time` | Any train impression is later than a val one, or val later than test |
| `test_cold_users_never_reach_training` | A held-out user appears in train, val, or any fit |
| `test_labels_ignore_outcomes_before_the_impression` | An earlier outcome labels a later impression |
| `test_request_history_is_strictly_before_the_request` | A history item was first seen at or after the request |
| `test_retrieval_training_sees_no_future_or_cold_users` | Retrieval training gets future events or held-out users |
| `test_ranker_request_and_impression_windows` | Ranker request or impression queries cross their time bounds or include held-out users |
| `test_ranker_training_is_point_in_time` | Ranker training requests reach into the label window; its candidate model sees events from inside its training window; frozen features come from after the window start; or replayed features include events past the label cutoff or held-out users |

`tests/unit/test_ranking_features.py` adds the same guarantee for ranker
features: the feature state refuses events at or after its instant, and later
events cannot change a feature row. `tests/leakage/test_feature_parity.py`
checks that features replayed from the event stream never include an event
stamped at the request time, and that they equal the offline features.

## Protocol

| Split | Models fitted on | Scored on |
|---|---|---|
| val | events before `val_start` | val requests |
| test | events before `test_start` (train + val) | test requests: all, warm users, cold-start users |

A request is scored only if at least one item in its slate got a positive
label. The relevant items for that request are those positives, with their
grades.

## Metrics

Two views of quality, matching the two stages of a recommender:

**Retrieval** ranks the whole catalog and asks whether the relevant items
appear near the top. This is what a candidate generator is judged on.

**Re-ranking** re-orders only the items that were actually shown and asks
whether the relevant ones move up. This is what a ranker over retrieved
candidates is judged on. `logged_order`, the slate in the order it was served,
is the reference.

| Metric | Definition |
|---|---|
| Recall@k | Relevant items in the top k, divided by relevant items |
| NDCG@10 | DCG of the top 10 divided by ideal DCG, with DCG = Σ (2^grade − 1) / log2(rank + 1) |
| HitRate@10 | 1 if any relevant item is in the top 10 |
| MRR | 1 / rank of the first relevant item |
| Rerank NDCG@10 | NDCG@10 of the shown slate re-ordered by model score |
| Coverage@10 | Distinct items appearing in any top 10, divided by catalog size |
| Diversity@10 | Mean Shannon entropy (bits) of the category mix in each top 10; per request, so gates on it get a paired interval |
| ANN Recall@100 | Overlap between the index's top 100 and the exact top 100, over the first 1,000 requests |
| ECE | Expected calibration error: candidates are put in ten equal-width probability bins, and the gaps between mean predicted probability and observed positive rate are averaged, weighted by bin size |
| ECE@10 | The same over each request's top 10 only |

NDCG@10 and rerank NDCG@10 carry a 95% percentile bootstrap interval (200
resamples of requests, fixed seed).

ECE is reported for models that produce probabilities, which today is the
ranker. With a positive rate around 1%, most candidates have a probability
near zero and no outcome, which keeps the overall ECE small almost
regardless of the model. ECE@10 looks only where probabilities are large
enough to matter, so it is the one I read first. The report also gives the
mean predicted probability next to the observed positive rate. The intervals are what tell you whether
two models differ or just landed differently on 800 requests.

Every model with history falls back to context popularity for a request
without usable history, exactly as serving does. The report states the share
of requests with history, so a model that rarely applies cannot look better
than it is.

## Gates

A gate says that a model must beat the best of a set of baselines on a metric
by at least a relative margin. Gates live in the config:

```yaml
gates:
  - model: two_tower
    metric: recall@100
    baselines: [global_popularity, context_popularity]
    min_lift: 0.10
```

The lift is `value / best_baseline − 1`, computed on the test split, all
requests. The report shows a 95% paired bootstrap interval for it: requests
are resampled with both models' values kept together, which is much tighter
than comparing two independent intervals because most of the variation
between requests affects both models alike.

A gate can instead set a ceiling with `max_value`, for metrics like ECE that
have no baseline to beat:

```yaml
gates:
  - model: ranker
    metric: ece
    max_value: 0.05
```
 The evaluation CLI writes the report and then exits with status 1 if
any gate fails, so CI blocks a regression without anyone reading a table.
`--no-gates` reports without failing.

The current gates in `configs/retrieval.yaml`:

| Gate | Result on synthetic data |
|---|---|
| ALS Recall@100 above popularity | +2.0% |
| Two-tower Recall@100 at least 10% above popularity | +13.6% |
| Two-tower Recall@100 at least 10% above ALS | +11.3% |

And in `configs/ranking.yaml`:

| Gate | Result on synthetic data |
|---|---|
| Ranker NDCG@10 at least 5% above two-tower order | +11.4% [+8.2%, +14.9%] |
| Ranker ECE at most 0.05 | 0.0012 |

The gated ranker trains and scores on point-in-time features, as serving reads
them from the online store. The report also includes `ranker_frozen`, the same
model on frozen features, without a gate.

On RetailRocket, with settings tuned on its validation split, the same gates
pass except one: two-tower Recall@100 is level with ALS, +0.6% [+0.0%, +1.1%],
where 10% above is required. See [Real-data evaluation](retailrocket.md#results).

## Reproducibility

A report has two parts. Everything except `provenance` is a pure function of
the snapshot and the config: the snapshot hash, the config and its hash,
dataset statistics, split boundaries, every metric and every gate.
`provenance` records the generation time, git commit, and library versions.

`--check` runs the whole evaluation twice and fails unless the reproducible
parts are identical. That covers DuckDB query order, bootstrap seeds, random
baselines (seeded per request id, so order does not matter), ALS
initialisation, two-tower training and the ranker. LightGBM runs on one
thread with `deterministic=true` and row-wise histograms, so it builds the
same trees every time. Two-tower training is deterministic
because it runs with fixed seeds, `torch.use_deterministic_algorithms`, a
fixed thread count, and a single-threaded HNSW build for hard-negative mining.

Only the markdown report is committed. The JSON includes `provenance`, which
changes on every run, and CI uploads it as an artifact instead.

## Commands

```bash
make evaluate              # baselines, configs/baseline.yaml -> reports/baseline.md
make evaluate-retrieval    # ALS and two-tower, configs/retrieval.yaml -> reports/retrieval.md
make evaluate-ranking      # ranker vs two-tower order, configs/ranking.yaml -> reports/ranking.md
make retailrocket          # configs/baseline.yaml and configs/retailrocket/ -> reports/retailrocket/
uv run python -m ranker.training.evaluate --config configs/ranking.yaml --set ranker.seed=1  # one-off override
uv run python -m ranker.training.evaluate --config configs/retrieval.yaml --no-gates
```
