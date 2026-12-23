# Ranking

Retrieval decides which 100 items are worth considering. Ranking decides the
order the user sees. The two stages are judged on different things: retrieval
on whether the right items are anywhere in the candidates (Recall@100), the
ranker on whether they are at the top (NDCG@10). A ranker cannot add an item
retrieval missed, so it leaves Recall@100 unchanged.

I built the ranker as a LightGBM LambdaMART model over the two-tower
candidates. It uses features the two-tower model cannot easily express:
recent item popularity at three time scales, how often an item was shown,
whether the user has interacted with the item before, how much of the user's
history falls in the item's category, and the request context. Its scores are
calibrated into probabilities of a positive outcome.

```
request ─► two-tower: 100 candidates (item, cosine, rank)
        ─► features: 24 per candidate, from item and user aggregates + the request
        ─► LambdaMART raw score ─► order
        ─► isotonic calibration ─► probability returned as the item score
```

## Why LambdaMART

A ranker over a few hundred candidates works on tabular features: counts,
rates, ages, flags and categorical context. Gradient-boosted trees are the
standard tool for that kind of data. They need no feature scaling, handle
missing values and categorical codes directly, and capture interactions such
as "popular, but only in this locale" without my having to spell them out.

LambdaMART optimises a listwise objective: the gradient for a pair of
candidates is weighted by how much swapping them would change NDCG. That
matches the metric I gate on, and it matches what serving does, which is
order a list per request. A pointwise classifier would also work, but it
spends capacity on getting probabilities right for items deep in the list
that nobody sees.

I chose LightGBM over XGBoost and CatBoost because it has a mature
`lambdarank` objective, a deterministic mode, fast prediction on small
batches, and a single small wheel with no other dependencies. The choice and
the alternatives are in [ADR 0012](adr/0012-lambdamart-ranker.md).

## Features

`ranker/ranking/features.py` defines all 24 features in one function,
`feature_matrix`. Training, offline evaluation and serving all call it, so
there is a single implementation and nothing to keep in step.

| Group | Features |
|---|---|
| Retrieval | `retrieval_score` (cosine), `retrieval_rank` |
| Item popularity | `item_pop_1d`, `item_pop_7d`, `item_pop_30d` (exponentially decayed counts of positive events), `item_surface_pop_7d`, `item_locale_pop_7d` |
| Item exposure | `item_impressions_7d`, `item_view_rate_7d` (smoothed views per impression), `item_cart_rate_30d`, `item_age_days` |
| User | `user_history_len`, `user_total_positives`, `user_hours_since_last` |
| User × item | `item_in_history`, `item_history_position`, `user_item_count`, `user_category_share`, `user_top_category_match` |
| Context | `surface`, `locale`, `device`, `hour_of_day`, `item_category` |

Four are categorical (`item_category`, `surface`, `locale`, `device`). Their
codes are assigned from sorted training values starting at 1; 0 means a value
the model never saw, so a new surface or category cannot crash scoring or be
confused with a known one.

The item and user aggregates come through a `FeatureView`. Offline, that is
either a `FeatureState` (decayed counters built from events strictly before
one instant) or the event stream replayed into an in-memory online store up
to each request. In serving, it is the Redis online store, with the
artifact's `FeatureState` as the fallback. `FeatureState.build` raises
`ValueError` if it receives an event at or after its instant, the same "loud,
not filtered" rule the popularity builder follows. Request-level features
(history, context, time) come from the request, or from the online store's
copy of the user's history. [Online features](features.md) covers the store.

## Training without leakage

The ranker has a problem the retrievers do not. Its inputs include the
two-tower model's candidates and scores. If I trained the ranker on requests
the two-tower model was itself trained on, the retrieval features would be
too good: the two-tower model has seen those very positives. The ranker would
learn to trust `retrieval_rank` more than it should, and that trust would not
hold on new traffic.

So for a cutoff `C` I split the time before it into an early part and a
recent window:

```
                 window = 0.3 × labeled span
 ├──────── early events ────────┼──────── ranker training requests ────────┼─ label window ─┤
                         C − window                                   C − 24 h               C
 two-tower fitted here ──┘
 FeatureState frozen here ──┘
```

- The ranker learns from requests in `[C − window, C − 24 h)`. The 24-hour gap
  is the label attribution window: a request closer to `C` than that could
  still be waiting for an outcome, and its label would be read as negative.
- Their candidates come from a two-tower model fitted only on events before
  `C − window`.
- Their features come from one of two places, set by `ranker.features`. With
  `frozen`, they come from a `FeatureState` built at `C − window`. With
  `point_in_time`, the config's choice, they come from replaying every event
  before `C − 24 h` (held-out users excluded) into an online store and
  reading it as of each request, strictly before the request time.
- At evaluation and serving time, the two-tower model is built at `C`.
  Features come from a state built at `C` (`frozen`), or from the store as of
  each request (`point_in_time`, and serving with the online store).

Either way, candidates are computed before the requests they score, and
features never include the request's own time or anything after it. The
newest 20% of the training window is held back for calibration.

`tests/leakage/test_point_in_time.py::test_ranker_training_is_point_in_time`
checks all of this for both modes: the candidate model sees no event at or
after the window start, frozen features come from the window start, replayed
features use no event at or after `C − 24 h` and no held-out user, and every
training request falls inside `[C − window, C − 24 h)`.

### Settings

| Setting | Value |
|---|---|
| Objective | `lambdarank`, `label_gain` [0, 1, 3, 7] for grades 0–3 |
| Trees | 80, fixed (see below) |
| Learning rate | 0.03 |
| Leaves | 31 |
| Min rows per leaf | 50 |
| L2 | 1.0 |
| Feature fraction | 0.9 |
| Truncation level | 20 |
| Training window | 30% of the labeled span |
| Determinism | one thread, `deterministic=true`, `force_row_wise`, fixed seeds |

The first configuration I tried used a 15% window and LightGBM's defaults. It
stopped after one to six trees, and with one seed it lifted test NDCG@10 by
only 4.6%. The window held about 500 requests, too few for a model with 31
leaves to separate signal from noise. I compared alternatives on the
validation split only, never on test, and chose the wider window with a lower
learning rate and stronger regularisation. That setting is the one in
`configs/ranking.yaml`.

### Number of trees

I first let early stopping choose the number of trees: up to 400, stopping
after 50 rounds without improvement on the held-back 20%. Every fit beat the
two-tower order, but the tree count was erratic: 33 on the validation fit, 8
on the test fit and 5 for the production artifact. Across three seeds the
validation fit stopped at 33, 3 and 4.

The validation curves showed why. NDCG@10 on the held-back requests was flat,
within about ±0.005, from the first tree to about 100, and then slowly
declined. Early stopping returns the argmax of that curve, and the argmax of
a flat, noisy curve is wherever the noise peaks. About 280 validation
requests cannot tell 5 trees from 50.

So I made the tree count a fixed setting, chosen from a less noisy
measurement. `scripts/ranker_rounds.py` takes the ranker's training window
before the validation cutoff, cuts its 1,370 requests into five contiguous
blocks, holds out each block in turn, and averages held-out NDCG@10 after
every tree over the blocks and three seeds:

| Trees | 1 | 10 | 20 | 40 | 60 | 80 | 100 | 120 | 150 | 200 | 300 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| NDCG@10 | 0.606 | 0.616 | 0.617 | 0.620 | 0.620 | 0.620 | 0.620 | 0.619 | 0.618 | 0.615 | 0.602 |

The smoothed curve stays within 0.001 of its maximum from 33 to 134 trees. I
chose 80, the middle of that plateau. It ran on the validation split only.
Fixing the count removed the early-stopping callback; the held-back 20% now
serves calibration and a diagnostic NDCG.

With 80 trees, the test lift over three ranker seeds is +11.4%, +12.1% and
+11.6%, a spread of 0.7 points against 1.6 points with early stopping. On
validation the spread fell from 2.6 points to 1.4.

## Calibration

LambdaMART scores are only meaningful relative to each other within one
request. Clients still want a number they can threshold or blend, so I map
raw scores to the probability that the item gets any positive outcome.

After training, I fit isotonic regression (scikit-learn) from raw score to
the binary outcome on the held-back validation requests. The fitted step
function is exported as two arrays, and serving applies it with `np.interp`,
so serving does not need scikit-learn. Isotonic regression is monotone, so it
never changes the order the ranker chose. Ordering always uses the raw score;
the calibrated probability is what the response returns.

I chose isotonic over Platt scaling because it makes no assumption about the
shape of the score-to-probability curve, and with about 27,000 validation rows
there is enough data to fit it without large steps.

## Results

Synthetic data, test split, all requests (807). Full report:
[`reports/ranking.md`](../reports/ranking.md).

| Model | NDCG@10 (95% CI) | Recall@10 | MRR | Rerank NDCG@10 | Diversity@10 |
|---|---|---:|---:|---:|---:|
| Two-tower | 0.445 [0.419, 0.474] | 0.618 | 0.403 | 0.687 | 1.65 |
| Ranker, frozen features | 0.497 [0.467, 0.524] | 0.684 | 0.449 | 0.721 | 1.45 |
| Ranker, point-in-time features (gated) | 0.495 [0.465, 0.523] | 0.682 | 0.448 | 0.720 | 1.55 |

The gated ranker improves NDCG@10 by 11.4% over the two-tower order, with a
paired bootstrap interval of [+8.2%, +14.9%]. With frozen features the lift is
11.9%. The two differ by less than their seed-to-seed
variation; [Online features](features.md#what-it-changed-in-the-results)
compares them across seeds and scoring modes. On cold-start users, whom
neither model trained on, NDCG@10 goes from 0.351 to 0.436.

**Stability.** With point-in-time features, three ranker seeds gave +11.4%,
+12.1% and +11.6%; with frozen features, +11.9%, +11.4% and +12.0%. Before the
tree count was fixed, I also varied the two-tower seed with frozen features:
the lift ranged from +10.0% to +12.1%, and the lower end of every interval was
above +6%.

**A check that the lift is real.** I shuffled the labels within each training
request and retrained. NDCG@10 fell to 0.02, far below the two-tower order.
If any feature leaked the outcome, a model trained on shuffled labels could
still exploit it; this one could not.

**Calibration.** For the gated ranker, expected calibration error is 0.0012
over all candidates and 0.011 over each top 10. Mean predicted probability is
0.98% against a positive rate of 0.90%. The overall ECE is small partly because almost every
candidate has a probability near zero and an outcome of zero; the top-10
figure is the more informative one, and it is the one I would watch.

**What the model uses.** `retrieval_rank`, `user_category_share` and
`item_in_history` carry the most gain in the test fit. The ranking of
features changes noticeably between the validation and test fits, which is
what I would expect from about 1,100 training requests. On real traffic I
would expect a larger window to make it steadier.

**A cost.** Category diversity in the top 10 drops from 1.65 bits to 1.55
(1.45 with frozen features).
`user_category_share` pushes items from the user's dominant categories up.
NDCG rewards that on this data. The re-ranking pass in
[Category diversity](#category-diversity) buys variety back at a measured cost.

## Category diversity

`diversify` (`ranker/ranking/diversity.py`) re-orders the ranker's top k.
Each position takes the candidate with the highest

```
calibrated probability × decay ^ (items of its category already placed)
```

with ties going to the higher-ranked candidate. Items without a category are
never discounted, and positions after k keep the ranker's order. A decay of
1.0 changes nothing, and smaller values trade more NDCG for more categories
([ADR 0018](adr/0018-category-diversity.md)).

The config's `diversity` section sets `category_decay`, and `by_source` can
set another decay for the rankers over one candidate source:

```yaml
diversity:
  category_decay: 0.85
  by_source:
    als: 0.8
```

`build_ranker` records the decay for its `--source` in the artifact's
manifest, and in an evaluation `ranker_als_diverse` takes the ALS decay. An
empty `by_source` leaves the config hash as it was without it.

I work on calibrated probabilities rather than raw scores because they mean
the same thing for every ranker: a decay of 0.8 makes a second item from the
same category need a 25% higher probability to beat a new category's item.
Raw LambdaMART scores have no fixed scale.

`scripts/diversity_sweep.py` fits a ranker once before the validation split,
scores every validation request once, and re-orders those scores at ten
decays, so the whole curve costs one fit. The rule, fixed before the first
run, takes the smallest decay whose validation NDCG@10 is at least 99% of the
undiversified ranker's. In the evaluation, `ranker_diverse` and
`ranker_als_diverse` re-order the rankers fitted in the same run, so they add
no training. Results on RetailRocket are in
[Real-data evaluation](retailrocket.md#category-diversity).

## Serving

`build_ranker` trains the ranker on the whole snapshot and writes the
artifact:

```
artifacts/ranker/<version>/
  manifest.json     version, snapshot, config hash, candidate source and version, feature list, checksums
  model.txt         LightGBM model, 80 trees
  calibration.npz   isotonic knots (x, y)
  state.npz         FeatureState arrays; item ids stored as strings, no pickle
  vocab.json        categorical codes, categories, per-user aggregates
  drift.json        bins and shares of every feature and the score on the calibration
                    rows, and each feature's trend (see monitoring.md)
artifacts/ranker/LATEST
```

`--source als` trains the ranker on ALS candidates instead and writes it to
`artifacts/ranker_als/` as `ranker_als-<snapshot>-<config>` (`make ranker-als`;
[ADR 0017](adr/0017-als-candidates-in-serving.md)).

The build refuses to run unless the candidate artifact comes from the same
snapshot and was trained with the same model settings, because a ranker
trained on one model's candidates should not re-order another's. After
writing, it reloads the artifact and checks that scores for 50 users match the
in-memory model exactly.

At startup the service loads the ranker for the candidate source it is
serving, and only if every checksum matches, the feature list equals the
code's, and the manifest's `candidate_source` and `retrieval_version` equal
the loaded candidate artifact. A manifest without `candidate_source` predates
ALS candidates and counts as two-tower. Any mismatch logs an error and the
service serves retrieval order instead.

Per request, for a user with history:

1. Retrieval returns 100 candidates; excluded items are dropped.
2. If less than `RANKER_RANKER_BUDGET_MS` (15 ms) of the request budget is
   left, the ranker is skipped and retrieval order is served with
   `ranker_skipped`.
3. Otherwise the pipeline builds the feature matrix, predicts with one
   thread, orders by raw score and returns calibrated probabilities. Item
   aggregates come from the online store's last refresh and user features
   from the per-request read, when the store is enabled; otherwise both come
   from the artifact. If anything raises, retrieval order is served with
   `ranker_error`.

Neither fallback is cached, so the next request gets the ranker again.

### Latency

Measured on the same machine and method as the other serving numbers (one
worker pinned to one core, load generator on the other, 200 requests per
second open-loop for 20 seconds, result cache off):

| Configuration | p50 | p99 | Rank step p50 | Rank step p99 |
|---|---:|---:|---:|---:|
| Two-tower retrieval only (2 runs) | 4.6 ms | 9.1–11.3 ms | 0.65 ms | 1.3 ms |
| Retrieval plus ranker (3 runs) | 5.2–5.4 ms | 11.0–13.6 ms | 1.6 ms | 3.1 ms |

These runs used artifact features. Reading the user from the online store
adds about 0.2 ms more; see [Online features](features.md#latency).

The ranker adds about one millisecond at the median. All 12,151 logged
requests in the ranker runs were served by the ranker, with no fallbacks.

## Limitations

- **Frozen fallback.** Without the online store, features and history are as
  of the last build, and `user_hours_since_last` drifts further from training
  as the artifact ages. On synthetic data this costs nothing measurable; on
  real traffic it would.
- **One small window.** The ranker trains on about 1,100 requests. That is
  enough to beat the two-tower order clearly here, but it makes feature
  importance unstable between fits.
- **A fixed tree count.** 80 trees was chosen for this data and learning
  rate. A different dataset or window needs `scripts/ranker_rounds.py` run
  again on its validation split.
- **Synthetic data.** These results show that the machinery works and that
  the protocol is leakage-safe. On RetailRocket, with 150 trees chosen on its
  validation split, the lift over two-tower order is 27.1% [+25.9%, +28.8%],
  led by `retrieval_score` and `item_in_history`. Re-ordering ALS candidates
  instead scores 2.9% lower; see [Real-data evaluation](retailrocket.md) and
  [ADR 0030](adr/0030-user-tower-options.md).
