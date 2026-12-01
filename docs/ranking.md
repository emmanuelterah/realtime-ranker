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
        ─► features: 24 per candidate, from a frozen FeatureState + the request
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

The item and user aggregates come from a `FeatureState`: decayed counters
built from events strictly before one instant. `FeatureState.build` raises
`ValueError` if it receives an event at or after that instant, the same
"loud, not filtered" rule the popularity builder follows. Request-level
features (history, context, time) come from the request itself.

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
  `C − window`, and their features from a `FeatureState` frozen at
  `C − window`.
- At evaluation and serving time, both the two-tower model and the feature
  state are built at `C` and score requests after it.

In both cases, candidates and features were computed before the requests
they score, and the gap between them grows in the same way. The newest 20%
of the training window is held back for early stopping and calibration.

`tests/leakage/test_point_in_time.py::test_ranker_training_is_point_in_time`
checks all of this: the candidate model sees no event at or after the window
start, the feature state is frozen at the window start, and every training
request falls inside `[C − window, C − 24 h)`.

### Settings

| Setting | Value |
|---|---|
| Objective | `lambdarank`, `label_gain` [0, 1, 3, 7] for grades 0–3 |
| Trees | up to 400, early stopping after 50 rounds without NDCG@10 improvement |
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
| Ranker | 0.498 [0.468, 0.525] | 0.682 | 0.451 | 0.721 | 1.44 |

The ranker improves NDCG@10 by 12.0% over the two-tower order, with a paired
bootstrap interval of [+8.6%, +15.4%]. On cold-start users, whom neither
model trained on, it goes from 0.351 to 0.430.

**Stability.** I retrained with three ranker seeds and three two-tower seeds.
The lift ranged from +10.0% to +12.1%, and the lower end of every interval was
above +6%.

**A check that the lift is real.** I shuffled the labels within each training
request and retrained. NDCG@10 fell to 0.02, far below the two-tower order.
If any feature leaked the outcome, a model trained on shuffled labels could
still exploit it; this one could not.

**Calibration.** Expected calibration error is 0.0017 over all candidates and
0.017 over each top 10. Mean predicted probability is 1.07% against a
positive rate of 0.90%. The overall ECE is small partly because almost every
candidate has a probability near zero and an outcome of zero; the top-10
figure is the more informative one, and it is the one I would watch.

**What the model uses.** `retrieval_rank`, `user_category_share` and
`item_in_history` carry the most gain in the test fit. The ranking of
features changes noticeably between the validation and test fits, which is
what I would expect from about 1,100 training requests. On real traffic I
would expect a larger window to make it steadier.

**A cost.** Category diversity in the top 10 drops from 1.65 to 1.44 bits.
`user_category_share` pushes items from the user's dominant categories up.
NDCG rewards that on this data; a product would probably want a diversity
constraint or a re-ranking pass on top.

## Serving

`build_ranker` trains the ranker on the whole snapshot and writes the
artifact:

```
artifacts/ranker/<version>/
  manifest.json     version, snapshot, config hash, retrieval version, feature list, checksums
  model.txt         LightGBM model, truncated to the best iteration
  calibration.npz   isotonic knots (x, y)
  state.npz         FeatureState arrays; item ids stored as strings, no pickle
  vocab.json        categorical codes, categories, per-user aggregates
artifacts/ranker/LATEST
```

The build refuses to run unless the retrieval artifact comes from the same
snapshot and was trained with the same two-tower settings, because a ranker
trained on one model's candidates should not re-order another's. After
writing, it reloads the artifact and checks that scores for 50 users match the
in-memory model exactly.

At startup the service loads the ranker only if every checksum matches, the
feature list equals the code's, and the manifest's `retrieval_version` equals
the loaded retrieval artifact. Any mismatch logs an error and the service
serves retrieval order instead.

Per request, for a user with history:

1. Retrieval returns 100 candidates; excluded items are dropped.
2. If less than `RANKER_RANKER_BUDGET_MS` (15 ms) of the request budget is
   left, the ranker is skipped and retrieval order is served with
   `ranker_skipped`.
3. Otherwise the pipeline builds the feature matrix, predicts with one
   thread, orders by raw score and returns calibrated probabilities. If
   anything raises, retrieval order is served with `ranker_error`.

Neither fallback is cached, so the next request gets the ranker again.

### Latency

Measured on the same machine and method as the other serving numbers (one
worker pinned to one core, load generator on the other, 200 requests per
second open-loop for 20 seconds, result cache off):

| Configuration | p50 | p99 | Rank step p50 | Rank step p99 |
|---|---:|---:|---:|---:|
| Two-tower retrieval only (2 runs) | 4.6 ms | 9.1–11.3 ms | 0.65 ms | 1.3 ms |
| Retrieval plus ranker (3 runs) | 5.2–5.4 ms | 11.0–13.6 ms | 1.6 ms | 3.1 ms |

The ranker adds about one millisecond at the median. All 12,151 logged
requests in the ranker runs were served by the ranker, with no fallbacks.

## Limitations

- **Static features.** The feature state and user histories are frozen when
  the artifacts are built. A user's clicks today do not change their features
  until the next build. `user_hours_since_last` keeps growing between builds,
  so it drifts further from what the model saw in training. An online feature
  store fed from the event stream removes this; it is in "Not built yet" in
  the [design](DESIGN.md#10-not-built-yet).
- **One small window.** The ranker trains on about 1,100 requests. That is
  enough to beat the two-tower order clearly here, but it makes feature
  importance unstable between fits.
- **Synthetic data.** These results show that the machinery works and that
  the protocol is leakage-safe. They do not predict the lift on real traffic.
