# Real-data evaluation: RetailRocket

Every result elsewhere in these docs comes from the synthetic generator. Those
results show that the pipeline runs and that the protocol is leakage-safe, but
the generator was written by the same person who wrote the models, so it
cannot tell me whether the models are any good. This guide describes how I ran
the unchanged pipeline on a public e-commerce log, what I had to decide to
make that possible, and what the numbers say.

```
events.csv ─► sort ─► collapse repeat views ─► drop heavy visitors ─► 5/20 k-core
          ─► synthesize a 9-item slate around each view ─► canonical JSONL + catalog
          ─► ingest ─► snapshot ─► contracts ─► tune on validation ─► evaluate on test
```

## The dataset

RetailRocket published 4.5 months of events from a real online shop
(3 May to 18 September 2015):

| | Count |
|---|---:|
| Events | 2,756,101 |
| Views | 2,664,312 |
| Add-to-carts | 69,332 |
| Transactions | 22,457 |
| Visitors | 1,407,580 |
| Items | 235,061 |

It has no impression log, no context beyond the timestamp, and anonymized
item properties, one of which is a category id.

`make retailrocket-fetch` downloads `events.csv` and the two item-property
files from a Hugging Face mirror pinned to one commit, and verifies each
file's SHA-256 before using it. The original is on Kaggle, which needs an
account to download. I cannot verify the mirror against Kaggle byte for
byte. What I checked is that `events.csv` has exactly the published 2,756,101
events, with the published counts per event type.

## Decisions

The decision record is [ADR 0014](adr/0014-retailrocket-subset-and-synthetic-slates.md).
These are the choices and why I made them.

### Synthesized slates

The pipeline's labels credit outcomes to impressions, and the ranker trains
on slates. RetailRocket has neither, so the converter builds a 9-item slate
at the timestamp of each view: the viewed item at a random position and 8
distractors. The view then labels its own impression through the normal ASOF
join, and a later add-to-cart or transaction of the same item within 24 hours
upgrades the label.

The previous converter drew distractors in proportion to each item's
popularity over the whole file. That leaks the future into every slate: an
item that becomes popular in September already appears more often in May's
slates. Distractors now come from the events before the view. The sampler
picks a uniformly random earlier event and takes its item, which is
popularity-weighted by the past only. The first few views of the log, before
enough distinct items have appeared to fill a slate, draw uniformly from the
catalog instead. A unit
test checks that, once enough items have appeared, a slate holds no item that
first appears later.

This makes the full-catalog metrics (Recall@k, NDCG@10, MRR) a standard
next-item prediction task: given everything a user did before, rank the item
they view next among all 4,174 items. Those metrics do not depend on the
distractors. The slate metrics (re-ranking NDCG and calibration) do, and they
are easier than on a real slate, because a real slate holds items a
production system already thought relevant. I report them, but I do not
draw conclusions from their absolute values.

### Collapsing repeat views

13.2% of views (351,399) are of the item the same visitor's previous event
was on: page reloads and back-navigation. Left in, each becomes a request
whose answer is the last item in the history, which any model that repeats
history gets right. The converter drops a view when the visitor's previous
event was on the same item. A view that comes back to an item after other
items stays, because returning to a product is real behaviour. Add-to-carts
and transactions are never dropped.

### Dropping heavy visitors

27 visitors have more than 1,000 events each after collapsing, with 51,906
events between them. One has 7,757 raw events. Their sessions look like
crawlers or shared accounts, and within the k-core their histories would
dominate training batches. They are dropped before the k-core filter. They
also hold 3,230 of the 22,457 transactions, so this changes the purchase
distribution as well.

### A 5/20 k-core

The median visitor has one event, and the median item three. A visitor with
one event has no history to personalize from, and an item seen three times
cannot get a useful embedding. I keep visitors with at least 5 events and
items with at least 20, and repeat until both hold together:

| Stage | Events | Visitors | Items |
|---|---:|---:|---:|
| Raw | 2,756,101 | 1,407,580 | 235,061 |
| Repeat views collapsed | 2,404,702 | 1,407,580 | 235,061 |
| Heavy visitors dropped | 2,352,796 | 1,407,553 | 233,766 |
| 5/20 k-core | 185,455 | 17,370 | 4,174 |

The subset is 6.7% of the events, 1.2% of the visitors and 1.8% of the items.
These results therefore describe engaged visitors and the head of the
catalog. They say nothing about one-visit traffic, which is most of this
shop's traffic and is served by the popularity fallback.

The filter uses counts over the whole 4.5 months, so whether a visitor is
included depends partly on what they do later. This is the usual
preprocessing for this dataset. It selects users and items but does not put
any of their future events into features or training, and every split and
feature rule still applies inside the subset. The alternative, counting only
over the training period, would drop every user who joins during val or test
and leave the cold-start segment empty.

I chose the thresholds by size, before looking at any metric. 5/50 leaves 424
items and 10/50 leaves 91, too few for retrieval to mean much. 5/20 keeps
4,174 items and runs the full ranking evaluation in about 35 minutes.

### Categories

Item properties are weekly snapshots, and an item's category can change
between them. The catalog takes each item's earliest recorded category, so a
later reclassification is never visible to an earlier request. 4,022 of the
4,174 items have one. The other 152 still have a catalog entry, so their
events pass ingestion, but they have no category feature.

## Tuning

The first run used every setting exactly as chosen on synthetic data, to see
how the system transfers. I then tuned on this data's validation split. The
rules are in [ADR 0015](adr/0015-tuning-on-the-retailrocket-validation-split.md).
I fixed the selection rule before looking at any result: retrieval variants
are ranked by validation Recall@100, and within 0.002 of the best I take the
cheaper or simpler one. The test split was read only by the final
evaluation. ALS got the same search effort as the two-tower model, because
the gate compares them.

**Retrieval.** 57 variants in eight rounds. The first two rounds changed one
parameter at a time around the synthetic settings, then combined what helped.
Rounds 3 and 4 tested new user-tower options, after the first two rounds had
left the two-tower model behind ALS: one at a time, then combined. Rounds 5
and 6 tried attention over the history and the items' hashed properties;
neither beat round 4. Round 7 fed ALS item factors to the item tower, and
round 8 gave each user several vectors, one per interest; round 8 won on
validation but did not improve the ranker on test. All of them, including
the ones that lost, are in
[`tuning_retrieval.md`](../reports/retailrocket/tuning_retrieval.md).

| Validation Recall@100 | ALS | Two-tower |
|---|---:|---:|
| Synthetic settings | 0.602 | 0.628 |
| Best single change, rounds 1–2 | 0.681 (128 factors) | 0.641 (learning rate 0.01) |
| Chosen combination, rounds 1–2 | 0.692 | 0.647 |
| Best single change, round 3 | – | 0.681 (item-space residual) |
| Chosen combination, round 4 | – | 0.709 |
| Best of rounds 5–6 | – | 0.708 (property tokens) |
| Best of round 7 | – | 0.703 (ALS item factors) |
| Chosen in round 8 | – | 0.715 (four interest vectors), not adopted |

- ALS gains most from capacity and confidence weighting. 64 factors reach
  0.663 and 128 reach 0.681. Alpha 40 alone reaches 0.643, and alpha 1 drops
  to 0.494. Regularisation and extra iterations move it by at most 0.003.
  The chosen setting is 128 factors with alpha 40. Regularisation 10 scored
  0.694, within 0.002, so the default is kept as the simpler choice. 192
  factors ran out of memory at 6.2 GB during the search. That limit came
  from how the ALS solver chunked its work, which I have since fixed (see
  Cost), so 192 factors is untested rather than infeasible.
- In rounds 1 and 2 the two-tower model barely moved. A learning rate of
  0.01, temperature 0.1 and switching off hard negatives each add up to
  0.013. Fewer or more epochs, wider towers, a longer history and larger
  batches all score at or below the baseline. The chosen combination drops
  hard-negative mining, which also halves training time (15 s against 31 s).
- Rounds 3 and 4 changed the model instead of its settings, after a
  diagnosis of where ALS won: on items already in the user's history and on
  long histories ([Retrieval](retrieval.md#user-tower-options)). Learned
  weights per history position lifted Recall@100 to 0.677. Pooling history as
  item-tower vectors with a residual connection lifted it to 0.681, though
  pooling those vectors without the residual reached only 0.659. Together
  they reach 0.709. Full softmax over all items instead of in-batch negatives
  changed nothing (0.647, and 0.641 at temperature 0.05). Around the
  combination, 50 items of history (0.707), 16 epochs (0.709) and a lower
  temperature (0.704) did not help. Twice the width scored 0.711, within
  0.002, so the narrower model is kept. Training takes 79 s against 15 s,
  because every batch now runs the item tower over the whole item vocabulary
  to pool history.
- Rounds 5 and 6 tried attention over the history (one transformer layer)
  and the items' hashed property tokens in the item tower. No attention
  variant passed 0.700, against 0.709 for position weights, even with 16
  epochs, a lower learning rate, four heads or 50 items of history; property
  tokens scored 0.708. Details and the reasons I see are in
  [Retrieval](retrieval.md#user-tower-options). The round 4 model stays.
- Round 7 gave the item tower a projection of each item's ALS factors: 0.700
  to 0.703, below round 4. Round 8 pooled the history once per interest into
  several user vectors: four reached 0.715 and eight 0.716. On test, four
  interests raised the two-tower model's Recall@100 by about a point over all
  three seeds, but the ranker over its candidates scored NDCG@10 0.3349 to
  0.3350 against 0.3334 to 0.3355, for four index searches per request, so I
  kept round 4 ([Retrieval](retrieval.md#user-tower-options),
  [ADR 0039](adr/0039-als-inputs-and-interest-vectors.md)).

**Ranker.** `scripts/ranker_rounds.py` over the tuned two-tower candidates.
With the rounds 1–2 model, held-out NDCG@10 was within 0.001 of its smoothed
maximum (226 trees) from 117 to 395 trees. I chose 150, inside that range and
cheaper to serve than the maximum. 63 leaves instead of 31 did not help (best
0.6487 against 0.6493). With the round 4 model the range starts later: within
0.001 of the maximum (0.5831 at 268 trees) from 164 to 395 trees, and 150
trees score 0.5817, 0.0014 below it. I kept 150. Moving to 200 would change
every ranking result in this guide for at most 0.0014 of held-out NDCG,
and the tolerance is a rule for choosing, not a cliff. 63 leaves still do not
help (best 0.5825 at 160 trees). The curves are in
[`tuning_ranker.md`](../reports/retailrocket/tuning_ranker.md).

The tuned settings are in `configs/retailrocket/retrieval.yaml` and
`configs/retailrocket/ranking.yaml`. The synthetic configs and reports are
unchanged. The gates are the same as on synthetic data: thresholds are a
policy about how much better a model must be, not something to fit.

The make targets pass `--no-gates`. Gates are reported in each report, but a
failure does not stop the remaining evaluations, because this run measures
the system rather than deciding whether to promote a model.

## Results

Snapshot `875cd581f131b813`: 1,683,829 events, of which 1,498,374 are
synthesized impressions. Mature labels cover 99.7% of impressions, and 97.6%
of outcomes are credited to an impression. Validation starts on 7 August
and test on 27 August 2015. 909 visitors are in the cold-start holdout.
Full reports:
[`baseline`](../reports/retailrocket/baseline.md),
[`retrieval`](../reports/retailrocket/retrieval.md),
[`ranking`](../reports/retailrocket/ranking.md).

**Test split, 16,564 requests, tuned settings:**

| Model | Recall@100 | Recall@10 | NDCG@10 (95% CI) | MRR | Coverage@10 |
|---|---:|---:|---|---:|---:|
| Random | 0.024 | 0.002 | 0.001 | 0.001 | 1.000 |
| Popularity | 0.149 | 0.038 | 0.020 [0.018, 0.022] | 0.019 | 0.002 |
| ALS | 0.712 | 0.408 | 0.237 [0.230, 0.241] | 0.196 | 0.899 |
| Two-tower | 0.717 | 0.441 | 0.264 [0.258, 0.269] | 0.220 | 0.958 |
| Ranker, frozen features | 0.717 | 0.483 | 0.325 [0.319, 0.332] | 0.286 | 0.945 |
| Ranker, point-in-time features | 0.717 | 0.500 | 0.336 [0.329, 0.343] | 0.294 | 0.911 |

Global and context popularity are identical here, because every RetailRocket
event has the same surface and locale. The rankers re-order the two-tower
model's 100 candidates, so they share its Recall@100.

**What tuning changed on test:**

| Model | Recall@100 | NDCG@10 |
|---|---|---|
| ALS | 0.610 → 0.712 | 0.140 → 0.237 |
| Two-tower, rounds 1–2 | 0.645 → 0.657 | 0.233 → 0.230 |
| Two-tower, rounds 3–4 | 0.657 → 0.717 | 0.230 → 0.264 |
| Ranker, point-in-time features, rounds 1–2 | 0.645 → 0.657 | 0.307 → 0.311 |
| Ranker, point-in-time features, rounds 3–4 | 0.657 → 0.717 | 0.311 → 0.336 |

**Gates**, test split, with 95% paired bootstrap intervals on the lift:

| Gate | Synthetic | RetailRocket, synthetic settings | RetailRocket, tuned | Result |
|---|---:|---:|---:|---|
| ALS Recall@100 above popularity | +2.0% | +309.9% | +378.9% [+363.0%, +398.2%] | pass |
| Two-tower Recall@100 at least 10% above popularity | +13.6% | +333.6% | +381.5% [+366.9%, +399.7%] | pass |
| Two-tower Recall@100 at least 10% above ALS | +11.3% | +5.8% | +0.6% [+0.0%, +1.1%] | **fail** |
| Ranker NDCG@10 at least 5% above two-tower order | +11.4% | +32.0% | +27.1% [+25.9%, +28.8%] | pass |
| Ranker ECE at most 0.05 | 0.0012 | 0.0002 | 0.0003 | pass |

The tuned column uses the round 4 two-tower model. With the rounds 1–2 model
the two-tower gate against ALS stood at −7.8% [−8.5%, −7.2%] and the ranker's
lift at +35.1% [+33.1%, +37.0%]; the lift is smaller now because the order it
improves on is better. The ranker's validation lift is +28.5% (0.310 against
0.241), so the test result is not specific to one period.

### Seeds

`make retailrocket-seeds` repeats the tuned retrieval and ranking evaluations
with every model seed set to 1, then to 2 (`--set als.seed=N --set
two_tower.seed=N --set ranker.seed=N`), once each. The main reports use the
configured seeds: 7 for ALS, 11 for the two-tower model and 13 for the ranker.
Test split, all requests:

| Seeds | ALS Recall@100 | Two-tower Recall@100 | Two-tower vs ALS (95% CI) | Ranker NDCG@10 | Ranker lift over two-tower (95% CI) | Frozen-feature ranker |
|---|---:|---:|---|---:|---|---:|
| Configured | 0.712 | 0.717 | +0.6% [+0.0%, +1.1%] | 0.336 | +27.1% [+25.9%, +28.8%] | 0.325 |
| 1 | 0.711 | 0.721 | +1.4% [+0.8%, +2.0%] | 0.333 | +27.6% [+26.3%, +29.3%] | 0.326 |
| 2 | 0.710 | 0.719 | +1.2% [+0.5%, +1.8%] | 0.334 | +30.1% [+28.7%, +31.8%] | 0.326 |

Every conclusion holds for every seed. The two-tower model is level with or
slightly ahead of ALS on Recall@100, far short of the 10% gate, and ahead on
NDCG@10 (0.256 to 0.264 against 0.237 to 0.238). The ranker lifts NDCG@10 by
27% to 30%, and the point-in-time ranker beats the frozen-feature one in
every split and segment, by 0.007 to 0.021. The seed-to-seed spread of the
ranker's NDCG@10 (0.002) is smaller than its bootstrap interval. With the
rounds 1–2 model the same runs gave ALS a 7.8% to 8.2% lead on Recall@100
and the ranker a 33% to 36% lift. Reports:
[`seeds/`](../reports/retailrocket/seeds/).

## What the real data changed

**Popularity is close to useless.** On synthetic data popularity reaches 0.80
Recall@100; here it reaches 0.15. The synthetic generator draws targets from a
Zipf distribution over 400 items, so the head covers most demand. Real demand
over 4,174 items is much flatter at the top. Popularity remains the right
fallback for visitors with no history, because nothing else can serve them,
but it should not be read as a strong baseline.

**The two retrieval models end level on recall.** With
synthetic settings the two-tower model led ALS on Recall@100 by 5.8%. Tuning
settings alone lifted ALS by 17% and the two-tower model by 2%, so ALS led by
7.8%: 0.712 against 0.657. A diagnosis showed where: ALS found 95.5% of the
validation positives the user had already seen and the two-tower model
88.7%, and ALS's lead grew with history length, because a mean of id
embeddings loses both order and the item tower's view of each item. Two
changes to the user tower close the gap
([Retrieval](retrieval.md#user-tower-options),
[ADR 0030](adr/0030-user-tower-options.md)). The two-tower model now reaches
0.717 against ALS's 0.712, a lift of +0.6% [+0.0%, +1.1%], which is level
and far from the 10% gate. On NDCG@10 it leads, 0.264 [0.258, 0.269] against
0.237 [0.230, 0.241], with intervals that do not overlap; on the 791
cold-start requests it leads by NDCG@10 (0.283 against 0.256) and trails by
Recall@100 (0.754 against 0.766), both within wide intervals. It still covers
more of the catalog in its top 10s (96% against 90%), but its top 10s are now
narrower by category (0.85 bits against 0.99), because ordered history pulls
recommendations towards the categories just viewed. RetailRocket's other item
properties are hashed, so the item tower still has only an id and a category
to work with.

This matters beyond the gate. The ranker re-orders the retriever's 100
candidates, so it can never recover a target outside them. With the rounds
1–2 model the two-tower top 100 missed 34% of a test request's positives on
average, against 29% for ALS; with the round 4 model both miss about 28%.
Choosing the candidate source (two-tower, ALS or a merge of both) is an
architecture decision with serving consequences, so I measured it before
building anything, and again after the round 4 model.
`scripts/candidate_union.py` fits both tuned models before the validation
split and compares their union with each model alone at the same number of
candidates, because a larger set finds more by size alone
([`candidate_union.md`](../reports/retailrocket/candidate_union.md)):

| Validation recall | Rounds 1–2 two-tower | Round 4 two-tower |
|---|---:|---:|
| Two-tower top 100 | 0.647 | 0.709 |
| ALS top 100 | 0.692 | 0.692 |
| ALS 100 ∪ two-tower 100 (145 and 142 items) | 0.725 | 0.744 |
| Better model alone at that size | 0.717 (ALS) | 0.737 (two-tower) |
| ALS 50 ∪ two-tower 50 (70 and 68 items) | 0.662 | 0.682 |
| Better model alone at that size | 0.664 (ALS) | 0.671 (two-tower) |
| ALS 50 ∪ two-tower 100 (114 and 112 items) | 0.698 | 0.729 |
| Better model alone at that size | 0.702 (ALS) | 0.718 (two-tower) |

With the earlier model, the union beat ALS alone by less than 0.01 at equal
size, and at 70 candidates it was slightly worse; in the 100 + 100 union, 61%
of positives were found by both, 8% by ALS only and 3.3% by the two-tower
model only. With the round 4 model the two-tower model is the better one at
every size, and the union beats it by 0.007 to 0.011; 66% of positives are
found by both, 3.5% by ALS only and 5.2% by the two-tower model only. A merge
would add a second retrieval path, per-source ranker features and 12% to 42%
more candidates to score, for about one point of recall. Feeding the ranker
from the two-tower model alone captures nearly all of it.

**The ranker over ALS candidates won, then lost.** With the rounds 1–2
two-tower model I evaluated the same ranker re-ordering ALS's top 100 instead
of the two-tower model's
([ADR 0016](adr/0016-ranker-over-als-candidates.md),
[`ranking_als.md`](../reports/retailrocket/ranking_als.md)). Before running
it I fixed the rule: switch only if the ALS-fed ranker beats the
two-tower-fed ranker on validation NDCG@10 with the paired 95% interval of
the lift above zero. Both rankers use the same 150 trees, which lay inside
the near-maximum range of the validation tree-count curve for either source;
with the round 4 model it is 0.0014 below the two-tower curve's maximum, just
outside that range
([`tuning_ranker.md`](../reports/retailrocket/tuning_ranker.md)). I reran the
comparison with the round 4 model under the same rule:

| NDCG@10 (95% CI) | Validation | Test |
|---|---|---|
| Ranker over two-tower candidates, rounds 1–2 model | 0.287 [0.282, 0.293] | 0.311 [0.305, 0.318] |
| Ranker over two-tower candidates, round 4 model | 0.310 [0.305, 0.316] | 0.336 [0.329, 0.343] |
| Ranker over ALS candidates | 0.299 [0.294, 0.305] | 0.326 [0.320, 0.332] |
| ALS-fed lift over the rounds 1–2 two-tower-fed ranker | +4.3% [+3.3%, +5.1%] | +4.6% [+3.9%, +5.6%] |
| ALS-fed lift over the round 4 two-tower-fed ranker | −3.5% [−4.3%, −2.8%] | −2.9% [−3.5%, −2.2%] |

Against the earlier model the rule was met on validation, test agreed, and
the result held for every seed: validation lifts of +4.6% and +4.4% and test
lifts of +5.2% and +5.5% with seeds 1 and 2 (in reports since replaced by
the round 4 runs). Against the round 4 model the
interval lies wholly below zero, so the rule now keeps two-tower candidates.
Recall@100 is level (0.717 against 0.712); the difference is in the order and
scores the ranker receives, since `retrieval_score` and `retrieval_rank` are
two of its three strongest features. On the 791 cold-start requests the two
are level (0.354 against 0.340, with intervals of about ±0.03). ALS
candidates still give more varied top 10s after re-ranking, 1.03 bits against
0.92. With seeds 1 and 2 the ALS-fed ranker trails by 3.2% [−4.0%, −2.5%]
on validation both times and by 2.5% on test both times
([`seed1`](../reports/retailrocket/seeds/ranking_als_seed1.md),
[`seed2`](../reports/retailrocket/seeds/ranking_als_seed2.md)).

Serving supports both sources
([ADR 0017](adr/0017-als-candidates-in-serving.md)), with two-tower as the
default, and that default is now also the better choice on RetailRocket. On
these artifacts an ALS retrieval costs about 0.27 ms more than a two-tower
one, and end to end at 200 requests per second the ALS path's p50 is 4.6 ms
against 4.3 ms; the
[serving guide](serving.md#latency-measurements) has the method.

**The ranker matters far more.** The ranker's lift over two-tower order is
27% on real data, against 11% on synthetic. Revisiting a product seen
earlier, but not immediately before, is common in real shopping, and the
synthetic generator does not model it. Over the rounds 1–2 model the
ranker's most important feature by gain was `item_in_history`, the signal the
two-tower model lacked, and its lift was 35%. The round 4 model pools history
as item vectors and so already favours seen items; `retrieval_score` is now
first by gain and `item_in_history` second, and the lift is smaller. The
ranker's NDCG@10 still rose, from 0.311 to 0.336, well above ALS alone
(0.237).

**Fresh features help a little, consistently.** The point-in-time ranker
beats the frozen-feature ranker in every split, segment and seed: 0.336 against
0.325 on test, 0.310 against 0.301 on validation, 0.335 against 0.325 on warm
users and 0.354 against 0.333 on cold-start users. With the rounds 1–2 model
it did too, by 0.006 to 0.008. Each pair of intervals
overlaps, and I have not computed a paired interval for this comparison, so
I treat it as a consistent small gain rather than an established one. On
synthetic data there was no difference at all, for the reasons in
[Online features](features.md#what-it-changed-in-the-results).

**Cold-start users are not harder here.** Cold-start users are held out of
training but keep their own history at request time; 91.5% of their test
requests have some. Both retrieval models fold that history in at request
time, so they serve these users at least as well as warm ones (two-tower
NDCG@10 0.283 [0.261, 0.307] on 791 requests, against 0.263 on warm). The
segment measures users the model never trained on, not users without
history.

**The narrowing moved from the ranker to the retriever.** With the rounds
1–2 model, category entropy in the top 10 fell from 1.05 bits for two-tower
order to 0.94 for the ranker, an 11% drop; on synthetic data it falls by 6%
(1.65 to 1.55). The round 4 model's own order is narrower, 0.85 bits, and the
ranker now widens it to 0.92. Either way the ranker's top 10s are less varied
than ALS order (0.99). [Category diversity](#category-diversity) buys the
variety back for about 0.4% of NDCG@10.

**Calibration error is small partly because positives are rare.** The ranker
predicts an average probability of 0.0076 against a positive rate of 0.0077
over all 100 candidates, and ECE is 0.0003. With a 0.8% base rate, even a
badly calibrated model has small absolute errors. ECE over each top 10 is
0.0047, where positives are denser. The 0.05 ceiling was set on synthetic
data and is loose here.

## Category diversity

The ranker's top 10 can be re-ordered so that each repeated category is
discounted: every position takes the candidate with the highest calibrated
probability × decay^n, where n counts items of its category already placed
([ADR 0018](adr/0018-category-diversity.md); method in the
[ranking guide](ranking.md#category-diversity)).

**Choosing the decay.** `scripts/diversity_sweep.py` fits each ranker once
before the validation split and re-orders its scores at ten decays from 1.0
(off) to 0.3. Before the first run I fixed the rule: the smallest decay whose
validation NDCG@10 is at least 99% of the undiversified ranker's. With the
rounds 1–2 two-tower model both rankers landed on 0.8. With the round 4
model, the ranker over two-tower candidates lands on **0.85**: at 0.8 it
loses 1.03%, just over the allowance. The ranker over ALS candidates does not
use the two-tower model and still lands on 0.8
([two-tower](../reports/retailrocket/diversity_two_tower.md),
[ALS](../reports/retailrocket/diversity_als.md)):

| Validation, decay | Two-tower-fed NDCG@10 | Diversity@10 | ALS-fed NDCG@10 | Diversity@10 |
|---:|---:|---:|---:|---:|
| 1.0 (off) | 0.3101 | 0.849 | 0.2994 | 0.965 |
| 0.9 | 0.3095 (−0.2%) | 1.006 | 0.2994 (+0.0%) | 1.070 |
| **0.85** | 0.3082 (−0.6%) | 1.114 | 0.2988 (−0.2%) | 1.132 |
| 0.8 | 0.3069 (−1.0%) | 1.234 | 0.2982 (−0.4%) | 1.205 |
| 0.7 | 0.3030 (−2.3%) | 1.478 | 0.2956 (−1.3%) | 1.411 |
| 0.5 | 0.2934 (−5.4%) | 1.860 | 0.2862 (−4.4%) | 1.873 |
| 0.3 | 0.2810 (−9.4%) | 2.167 | 0.2729 (−8.8%) | 2.263 |

Each ranker gets its own decay: `diversity.category_decay` is 0.85 and
`diversity.by_source.als` is 0.8 ([ranking guide](ranking.md#category-diversity)).
Until then one decay was configured for both, 0.85, where the ALS-fed ranker
gave up more than a quarter of the diversity it gains at 0.8. The two-tower-fed ranker starts narrower than before (0.85
bits against 0.87) and pays more per step, probably because its scores
follow the categories just viewed more closely, so discounting a repeat
costs more NDCG.

**Test split, decay 0.85 over two-tower candidates and 0.8 over ALS
candidates** ([`ranking_diverse.md`](../reports/retailrocket/ranking_diverse.md),
a single run). The gates, fixed before the run, require more diversity and at
most a 1% NDCG@10 loss against the same ranker undiversified. All four pass:

| | NDCG@10 | Lift (95% CI) | Diversity@10 | Lift (95% CI) |
|---|---:|---|---:|---|
| Ranker over two-tower candidates | 0.3355 | | 0.924 | |
| with diversity | 0.3340 | −0.4% [−0.6%, −0.3%] | 1.171 | +26.7% [+25.8%, +27.3%] |
| Ranker over ALS candidates | 0.3256 | | 1.032 | |
| with diversity | 0.3240 | −0.5% [−0.8%, −0.3%] | 1.319 | +27.8% [+27.1%, +28.5%] |

At the shared 0.85 the ALS-fed ranker gave 0.3247 (−0.3% [−0.5%, −0.1%])
and 1.236 (+19.8% [+19.2%, +20.3%]), so its own decay buys 8 more points of
diversity for 0.2 points of NDCG. The two-tower-fed rows are unchanged, as
they should be: nothing about that ranker changed.

With diversity on, both rankers' top 10s are more varied than plain
two-tower order (0.85 bits). Catalog coverage of the top 10s barely moves
(0.911 to 0.903, and 0.901 to 0.899). On the 791 cold-start requests the NDCG
cost is within noise: 0.354 against 0.351, and 0.340 against 0.340. With the
rounds 1–2 model, at decay 0.8, diversity rose 39.4% and 27.8% for 0.57% and
0.51% of NDCG. With seeds 1 and 2 all four gates pass again: diversity rises
30.3% and 28.7% over two-tower candidates
([`seed1`](../reports/retailrocket/seeds/ranking_diverse_seed1.md),
[`seed2`](../reports/retailrocket/seeds/ranking_diverse_seed2.md)), for NDCG
losses of 0.4% and 0.5%, and 27.2% and 27.3% over ALS candidates
([`seed1`](../reports/retailrocket/seeds/ranking_als_diverse_seed1.md),
[`seed2`](../reports/retailrocket/seeds/ranking_als_diverse_seed2.md)), for
0.4% and 0.5%. Every NDCG interval stays inside the 1% allowance. I reran
only the ALS-fed models for the seeds, since the other two did not change;
the ALS rows in `ranking_diverse_seed1.md` and `ranking_diverse_seed2.md` are
from the shared 0.85.

The ALS-fed ranker does not use the two-tower model, and its results at 0.8
are the same, to every digit, as the rounds 1–2 runs at 0.8 under the same
seeds, which is a check that the evaluation is deterministic.

NDCG can only count what users did next, and users often return to a
category they were browsing, so some loss is inherent in measuring variety
against it. Whether 27–28% more category variety is worth 0.4–0.5% NDCG is a
product decision that an A/B test would settle; offline, this shows the
price.

## Drift

The drift monitor's thresholds come from this data
([`drift.md`](../reports/retailrocket/drift.md); method in
[Monitoring](monitoring.md#drift)). I fitted the ranker over two-tower
candidates before the validation split and served every later request twice:
from an online store kept up to date, and from stores whose writer stopped at
the cutoff, 10 days later and 21 days later. PSI was computed per day.

| | Healthy store | Writer stopped |
|---|---|---|
| Highest stable-feature PSI in a day | median 0.19, max 0.30 | 4.8 to 5.0 on the first day, 6 to 8 after a month |
| Score PSI in a day | median 0.008, max 0.049 | 0.04 to 0.06 on the first day, 0.14 to 0.34 after two weeks |
| Days over the thresholds (0.598 feature, 0.044 score) | 0 of 20 test-split days | every day, from the first |

The score moves much less than with the earlier two-tower model, whose
threshold was 0.146, so the alert rule moved from 0.15 to 0.05; the rest of
the picture is the same. `item_age_days` is excluded as trending: it moves a
day per day by construction, and sat at PSI 3.6 to 4.8 even when healthy. Six-hour windows
put `hour_of_day` at up to 7.2, which is why windows last a day.

## Cost

Measured in the cloud workspace (two cores, no GPU):

| Step | Wall time |
|---|---:|
| Conversion | 46 s |
| Ingestion | 59 s |
| One retrieval tuning variant | 15 s to 5 min to fit, plus about 30 s to score |
| Round 4 two-tower fit | 79 s, against 15 s for the rounds 1–2 model |
| One ranker tree-count curve (5 blocks × 3 seeds) | 47 to 55 min |
| `make retailrocket-evaluate` (all three, each run twice by `--check`) | 110 min |
| `make retailrocket-seeds` (retrieval and ranking, two seeds, once each) | 150 min |
| `make retailrocket-als` (checked run, then two seeds) | 275 min |
| `make retailrocket-drift` (one ranker fit, four replays) | 14 to 19 min |
| Ranking with diversity, once (four rankers) | 87 min |

The first evaluation of both rankers together was killed at 6.3 GB. Each
point-in-time ranker kept its own copy of the 1.7 million-event replay
stream as Python dicts, about 1.5 GB each, and built a second copy for its
training window. The dataset now builds the stream once and gives each
ranker the same list, or a filtered list of references into it for a
training window. A test checks that the filtered view equals a fresh query,
event for event. That evaluation then peaked at about 5.3 GB.

A 128-factor ALS fit takes about 5 minutes. It used to peak at about 4.5 GB:
the solver cut its work into chunks of at most 20,000 interactions, and a
chunk materialises interactions × factors² values, which is 2.6 GB at 128
factors. Chunks are now capped at 2²⁵ values (256 MiB) whatever the factor
count. Each row is still solved independently, in the same order, so results
are bit-identical: the synthetic retrieval report and the tuned 128-factor
validation metrics reproduce exactly. A whole tuning run with that fit now
peaks at 1.9 GB (`getrusage`, maximum resident set size). The ranking
evaluation peaks at about 5 GB, sampled with `ps` during the run. The ranking evaluation trains the two-tower model again
inside each ranker fit, for each split, on about 140,000 positive events.

## Reproducibility

`--check` passed for all three evaluations, before and after tuning: two
complete runs produced identical reports apart from provenance. The tuning
script reproduces the evaluator's validation numbers exactly, and
re-running a variant gives the same result. The converter is deterministic
for a given seed. Rows are sorted by time, visitor, event type and item
before anything else happens, and distractors are drawn from a seeded
generator in that order.

Only the markdown reports are committed, as for the synthetic data. The data
itself is not: `data/` is git-ignored, and anyone rerunning the evaluation
downloads it with `make retailrocket-fetch`.

## Limitations

- **Synthesized slates.** Re-ranking NDCG, calibration and the ranker's
  training slates come from slates I built, not from what a system showed.
  Position bias, exposure effects and what users skip are not in this data.
- **A narrow subset.** Results describe engaged visitors and the most-viewed
  1.8% of items, as described above.
- **No context.** Every event has the same surface and locale. The context
  features in both towers and the ranker are constant.
- **One validation period and a small search.** Every setting was chosen on
  one 20-day validation period, from 40 retrieval variants and two ranker
  curves. A wider search would probably find more.
- **One ALS curve and sweep were not rerun.** The ranker tree-count curve
  and diversity sweep over ALS candidates do not use the two-tower model, so
  they were not repeated after it changed. Everything else was measured
  again with the round 4 model; the rounds 1–2 numbers kept in this guide
  are labelled.
- **Some runs ran once.** With the round 4 model, the retrieval, ranking and
  ranking-over-ALS reports are checked runs (`--check` runs each twice and
  compares), but the diversity evaluation and the seed runs ran once each,
  to save about seven hours of compute; the same code path had passed the
  check before.
- **The candidate source is a deployment choice.** The ranker scores 2.9%
  higher over two-tower candidates than over ALS candidates here, and the
  two-tower model is the better retriever on synthetic data, so two-tower is
  the default. With the earlier two-tower model the order was reversed.

## Commands

```bash
make retailrocket-fetch      # ~1 GB into data/retailrocket/raw, SHA-256 verified
make retailrocket-data       # subset -> data/retailrocket/events.jsonl + catalog.json
make retailrocket-ingest     # ingest, snapshot, contracts -> data/retailrocket/offline
make retailrocket-evaluate   # reports/retailrocket/{baseline,retrieval,ranking}.md
make retailrocket            # all four
make retailrocket-tune       # the validation-split search behind configs/retailrocket (hours)
make retailrocket-seeds      # retrieval and ranking repeated with seeds 1 and 2
make retailrocket-als        # ranker over ALS vs two-tower candidates, then seeds 1 and 2
make retailrocket-diverse    # diversity sweeps, then rankers with and without diversity, and seeds
make retailrocket-drift      # feature and score PSI by day, online store healthy or stopped
```

Any evaluation setting can be overridden for one run, and the override is
recorded in the report's config hash:

```bash
uv run python -m ranker.training.evaluate --root data/retailrocket/offline \
  --catalog data/retailrocket/catalog.json --config configs/retailrocket/ranking.yaml \
  --set ranker.seed=1 --set two_tower.seed=1 --no-gates --out /tmp/ranking_seed1
```

Converter options for other subsets:

```bash
uv run python -m ranker.data.retailrocket --input data/retailrocket/raw/events.csv \
  --min-user-events 5 --min-item-events 20 --max-user-events 1000   # the defaults
  # --keep-repeat-views   keep views of the item the visitor's previous event was on
  # --full                no filtering at all (2.6 million slates; too slow to evaluate)
```
