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

**Retrieval.** 29 variants in two rounds: one parameter at a time around the
synthetic settings, then combinations of what helped. All of them, including
the ones that lost, are in
[`tuning_retrieval.md`](../reports/retailrocket/tuning_retrieval.md).

| Validation Recall@100 | ALS | Two-tower |
|---|---:|---:|
| Synthetic settings | 0.602 | 0.628 |
| Best single change | 0.681 (128 factors) | 0.641 (learning rate 0.01) |
| Chosen combination | 0.692 | 0.647 |

- ALS gains most from capacity and confidence weighting. 64 factors reach
  0.663 and 128 reach 0.681. Alpha 40 alone reaches 0.643, and alpha 1 drops
  to 0.494. Regularisation and extra iterations move it by at most 0.003.
  The chosen setting is 128 factors with alpha 40. Regularisation 10 scored
  0.694, within 0.002, so the default is kept as the simpler choice. 192
  factors ran out of memory at 6.2 GB during the search. That limit came
  from how the ALS solver chunked its work, which I have since fixed (see
  Cost), so 192 factors is untested rather than infeasible.
- The two-tower model barely moves. A learning rate of 0.01, temperature 0.1
  and switching off hard negatives each add up to 0.013. Fewer or more epochs,
  wider towers, a longer history and larger batches all score at or below the
  baseline. The chosen combination drops hard-negative mining, which also
  halves training time (15 s against 31 s).

**Ranker.** `scripts/ranker_rounds.py` over the tuned two-tower candidates.
Held-out NDCG@10 is within 0.001 of its smoothed maximum (226 trees) from 117
to 395 trees. I chose 150, inside that range and cheaper to serve than the
maximum. 63 leaves instead of 31 did not help (best 0.6487 against 0.6493).
Both curves are in [`tuning_ranker.md`](../reports/retailrocket/tuning_ranker.md).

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
| Two-tower | 0.657 | 0.381 | 0.230 [0.224, 0.236] | 0.194 | 0.936 |
| Ranker, frozen features | 0.657 | 0.445 | 0.303 [0.296, 0.309] | 0.267 | 0.931 |
| Ranker, point-in-time features | 0.657 | 0.458 | 0.311 [0.305, 0.318] | 0.274 | 0.894 |

Global and context popularity are identical here, because every RetailRocket
event has the same surface and locale. The rankers re-order the two-tower
model's 100 candidates, so they share its Recall@100.

**What tuning changed on test:**

| Model | Recall@100 | NDCG@10 |
|---|---|---|
| ALS | 0.610 → 0.712 | 0.140 → 0.237 |
| Two-tower | 0.645 → 0.657 | 0.233 → 0.230 |
| Ranker, point-in-time features | 0.645 → 0.657 | 0.307 → 0.311 |

**Gates**, test split, with 95% paired bootstrap intervals on the lift:

| Gate | Synthetic | RetailRocket, synthetic settings | RetailRocket, tuned | Result |
|---|---:|---:|---:|---|
| ALS Recall@100 above popularity | +2.0% | +309.9% | +378.9% [+363.0%, +398.2%] | pass |
| Two-tower Recall@100 at least 10% above popularity | +13.6% | +333.6% | +341.5% [+326.4%, +358.9%] | pass |
| Two-tower Recall@100 at least 10% above ALS | +11.3% | +5.8% | −7.8% [−8.5%, −7.2%] | **fail** |
| Ranker NDCG@10 at least 5% above two-tower order | +11.4% | +32.0% | +35.1% [+33.1%, +37.0%] | pass |
| Ranker ECE at most 0.05 | 0.0012 | 0.0002 | 0.0003 | pass |

The ranker's validation lift is +37.2% (0.287 against 0.209), so the test
result is not specific to one period.

### Seeds

`make retailrocket-seeds` repeats the tuned retrieval and ranking evaluations
with every model seed set to 1, then to 2 (`--set als.seed=N --set
two_tower.seed=N --set ranker.seed=N`). The main reports use the configured
seeds: 7 for ALS, 11 for the two-tower model and 13 for the ranker. Test
split, all requests:

| Seeds | ALS Recall@100 | Two-tower Recall@100 | Two-tower vs ALS | Ranker NDCG@10 | Ranker lift over two-tower (95% CI) | Frozen-feature ranker |
|---|---:|---:|---:|---:|---|---:|
| Configured | 0.712 | 0.657 | −7.8% | 0.311 | +35.1% [+33.1%, +37.0%] | 0.303 |
| 1 | 0.711 | 0.653 | −8.2% | 0.309 | +33.2% [+31.6%, +34.9%] | 0.302 |
| 2 | 0.710 | 0.653 | −8.0% | 0.308 | +35.7% [+33.9%, +37.5%] | 0.300 |

Every conclusion holds for every seed. ALS leads the two-tower model by 7.8%
to 8.2% on Recall@100, the ranker lifts NDCG@10 by 33% to 36%, and the
point-in-time ranker beats the frozen-feature one by 0.007 to 0.008. The
seed-to-seed spread of the ranker's NDCG@10 (0.003) is smaller than its
bootstrap interval. Reports: [`seeds/`](../reports/retailrocket/seeds/).

## What the real data changed

**Popularity is close to useless.** On synthetic data popularity reaches 0.80
Recall@100; here it reaches 0.15. The synthetic generator draws targets from a
Zipf distribution over 400 items, so the head covers most demand. Real demand
over 4,174 items is much flatter at the top. Popularity remains the right
fallback for visitors with no history, because nothing else can serve them,
but it should not be read as a strong baseline.

**Tuned ALS is the better retrieval model here.** With synthetic settings the
two-tower model led ALS on Recall@100 by 5.8%. Tuning lifted ALS by 17% and
the two-tower model by 2%, so ALS now leads by 7.8%: 0.712 against 0.657.
The two are level on NDCG@10 (0.237 against 0.230, with overlapping
intervals). The two-tower model still covers more of the catalog in its top
10s (94% against 90%) and is better on the 791 cold-start requests by
NDCG@10 (0.272 against 0.256), but those intervals are wide. My working
explanation, which I have not tested: ALS factorises every user's full
co-occurrence with confidence weighting, while this two-tower model learns
from next-item prediction with in-batch negatives and has only an item id
and a category to describe each item. RetailRocket's other item properties
are hashed, so there is little content for an item tower to use.

This matters beyond the gate. The ranker re-orders the two-tower model's 100
candidates, so it can never recover a target outside them. On average the
two-tower top 100 misses 34% of a test request's positives, against 29% for
ALS. Choosing the candidate source (two-tower, ALS or a merge of both) is an
architecture decision with serving consequences, so I measured it before
building anything. `scripts/candidate_union.py` fits both tuned models before
the validation split and compares their union with each model alone at the
same number of candidates, because a larger set finds more by size alone
([`candidate_union.md`](../reports/retailrocket/candidate_union.md)):

| Candidates | Mean size | Validation recall |
|---|---:|---:|
| Two-tower top 100 | 100 | 0.647 |
| ALS top 100 | 100 | 0.692 |
| ALS top 145 | 145 | 0.717 |
| ALS top 100 ∪ two-tower top 100 | 145 | 0.725 |
| ALS top 70 | 70 | 0.664 |
| ALS top 50 ∪ two-tower top 50 | 70 | 0.662 |

The two models mostly find the same items. In the 100 + 100 union, 61% of
positives are found by both, 8% by ALS only, and 3.3% by the two-tower model
only. At equal size the union beats ALS alone by less than 0.01, and at 70
candidates it is slightly worse. A merge would add a second retrieval path,
per-source ranker features and 45% more candidates to score, for almost no
recall. Feeding the ranker from ALS alone captures nearly all of the gain.

**The ranker is better over ALS candidates.** I then evaluated the same
ranker re-ordering ALS's top 100 instead of the two-tower model's
([ADR 0016](adr/0016-ranker-over-als-candidates.md),
[`ranking_als.md`](../reports/retailrocket/ranking_als.md)). Before running
it I fixed the rule: switch only if the ALS-fed ranker beats the
two-tower-fed ranker on validation NDCG@10 with the paired 95% interval of
the lift above zero. Both rankers use the same 150 trees, which lies inside
the near-maximum range of the validation tree-count curve for either source
([`tuning_ranker.md`](../reports/retailrocket/tuning_ranker.md)).

| NDCG@10 (95% CI) | Validation | Test |
|---|---|---|
| Ranker over two-tower candidates | 0.287 [0.282, 0.293] | 0.311 [0.305, 0.318] |
| Ranker over ALS candidates | 0.299 [0.294, 0.305] | 0.326 [0.320, 0.332] |
| Lift, paired 95% CI | +4.3% [+3.3%, +5.1%] | +4.6% [+3.9%, +5.6%] |

The rule is met on validation, and test agrees. Against plain two-tower order
the ALS-fed ranker lifts NDCG@10 by 41.4% [+39.3%, +43.9%], and its ECE is
0.0003. Category diversity in the top 10 rises from 0.94 to 1.03 bits, so the
better candidates also partly undo the narrowing described below. On the 791
cold-start requests the two rankers are level (0.340 against 0.334, with
intervals of about ±0.025).

The result holds for every seed (`make retailrocket-als` repeats it with all
model seeds set to 1, then 2):

| Seeds | Validation lift (95% CI) | Test NDCG@10, ALS-fed against two-tower-fed | Test lift (95% CI) |
|---|---|---|---|
| Configured | +4.3% [+3.3%, +5.1%] | 0.326 against 0.311 | +4.6% [+3.9%, +5.6%] |
| 1 | +4.6% [+3.8%, +5.4%] | 0.325 against 0.309 | +5.2% [+4.2%, +6.0%] |
| 2 | +4.4% [+3.5%, +5.5%] | 0.325 against 0.308 | +5.5% [+4.6%, +6.4%] |

Serving can now use ALS candidates
([ADR 0017](adr/0017-als-candidates-in-serving.md)). On these artifacts an ALS
retrieval costs about 0.27 ms more than a two-tower one, and end to end at
200 requests per second the ALS path's p50 is 4.6 ms against 4.3 ms; the
[serving guide](serving.md#latency-measurements) has the method.

**The ranker matters far more.** The ranker's lift over two-tower order is
35% on real data, against 11% on synthetic. Its most important features by
gain are `item_in_history`, `user_category_share` and `retrieval_score`.
Revisiting a product seen earlier, but not immediately before, is common in
real shopping, and the synthetic generator does not model it. The two-tower
model ranks by similarity and has no notion of "seen before", so the ranker
adds exactly the signal it lacks. With the two-tower order at NDCG@10 0.230,
the ranker's 0.311 is also well above ALS alone (0.237).

**Fresh features help a little, consistently.** The point-in-time ranker
beats the frozen-feature ranker in every split, segment and seed: 0.311 against
0.303 on test, 0.287 against 0.281 on validation, 0.310 against 0.302 on warm
users and 0.334 against 0.326 on cold-start users. Each pair of intervals
overlaps, and I have not computed a paired interval for this comparison, so
I treat it as a consistent small gain rather than an established one. On
synthetic data there was no difference at all, for the reasons in
[Online features](features.md#what-it-changed-in-the-results).

**Cold-start users are not harder here.** Cold-start users are held out of
training but keep their own history at request time; 91.5% of their test
requests have some. Both retrieval models fold that history in at request
time, so they serve these users at least as well as warm ones (two-tower
NDCG@10 0.272 [0.245, 0.294] on 791 requests, against 0.228 on warm). The
segment measures users the model never trained on, not users without
history.

**The ranker narrows category diversity.** Category entropy in the top 10
falls from 1.05 bits for two-tower to 0.94 for the ranker, an 11% drop. On
synthetic data it falls by 6% (1.65 to 1.55). `user_category_share` is the second most important
feature, so the ranker leans towards categories the user already browses.
[Category diversity](#category-diversity) buys the variety back for about
0.5% of NDCG@10.

**Calibration error is small partly because positives are rare.** The ranker
predicts an average probability of 0.0073 against a positive rate of 0.0070
over all 100 candidates, and ECE is 0.0003. With a 0.7% base rate, even a
badly calibrated model has small absolute errors. ECE over each top 10 is
0.0024, where positives are denser. The 0.05 ceiling was set on synthetic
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
validation NDCG@10 is at least 99% of the undiversified ranker's. Both
rankers land on **0.8**
([two-tower](../reports/retailrocket/diversity_two_tower.md),
[ALS](../reports/retailrocket/diversity_als.md)):

| Validation, decay | Two-tower-fed NDCG@10 | Diversity@10 | ALS-fed NDCG@10 | Diversity@10 |
|---:|---:|---:|---:|---:|
| 1.0 (off) | 0.2871 | 0.867 | 0.2994 | 0.965 |
| 0.9 | 0.2866 (−0.2%) | 0.978 | 0.2994 (+0.0%) | 1.070 |
| **0.8** | 0.2856 (−0.5%) | 1.128 | 0.2982 (−0.4%) | 1.205 |
| 0.7 | 0.2826 (−1.6%) | 1.355 | 0.2956 (−1.3%) | 1.411 |
| 0.5 | 0.2743 (−4.5%) | 1.788 | 0.2862 (−4.4%) | 1.873 |
| 0.3 | 0.2619 (−8.8%) | 2.151 | 0.2729 (−8.8%) | 2.263 |

The curve is flat at first and then bends. From 1.0 to 0.8, diversity rises
by about 0.25 bits for 0.4–0.5% of NDCG. The next step, to 0.7, adds about
0.2 bits more but costs a further 0.9–1.1%, and every further 0.1 of decay
costs another 1.3–2.5%.

**Test split, decay 0.8** ([`ranking_diverse.md`](../reports/retailrocket/ranking_diverse.md)).
The gates, fixed before the run, require more diversity and at most a 1%
NDCG@10 loss against the same ranker undiversified. All four pass:

| | NDCG@10 | Lift (95% CI) | Diversity@10 | Lift (95% CI) |
|---|---:|---|---:|---|
| Ranker over two-tower candidates | 0.3112 | | 0.939 | |
| with diversity | 0.3094 | −0.57% [−0.80%, −0.32%] | 1.309 | +39.4% [+38.2%, +40.4%] |
| Ranker over ALS candidates | 0.3256 | | 1.032 | |
| with diversity | 0.3240 | −0.51% [−0.75%, −0.32%] | 1.319 | +27.8% [+27.1%, +28.5%] |

With diversity on, both rankers' top 10s are more varied than plain
two-tower order (1.05 bits), which they had narrowed. Catalog coverage of the
top 10s barely moves (0.894 to 0.889, and 0.901 to 0.899). On the 791
cold-start requests the NDCG cost is within noise: 0.333 against 0.331, and
0.340 against 0.340. With seeds 1 and 2
([`seed1`](../reports/retailrocket/seeds/ranking_diverse_seed1.md),
[`seed2`](../reports/retailrocket/seeds/ranking_diverse_seed2.md)) all four
gates pass again: diversity rises 33.0% and 37.4% over two-tower candidates
and 27.2% and 27.3% over ALS candidates, for NDCG losses of 0.7% and 0.6%,
and 0.4% and 0.5%. Every NDCG interval stays inside the 1% allowance.

NDCG can only count what users did next, and users often return to a
category they were browsing, so some loss is inherent in measuring variety
against it. Whether 30–40% more category variety is worth 0.5% NDCG is a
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
| Highest stable-feature PSI in a day | median 0.20, max 0.37 | 4.8 to 5.0 on the first day, 6 to 8 after a month |
| Score PSI in a day | max 0.074 | about 0.1 on the first day, 0.3 to 0.6 after weeks |
| Days over the thresholds (0.598 feature, 0.146 score) | 0 of 20 test-split days | every day, from the first |

`item_age_days` is excluded as trending: it moves a day per day by
construction, and sat at PSI 3.9 to 5.2 even when healthy. Six-hour windows
put `hour_of_day` at up to 7.2, which is why windows last a day.

## Cost

Measured in the cloud workspace (two cores, no GPU):

| Step | Wall time |
|---|---:|
| Conversion | 46 s |
| Ingestion | 59 s |
| One retrieval tuning variant | 15 s to 5 min to fit, plus about 30 s to score |
| One ranker tree-count curve (5 blocks × 3 seeds) | 47 min |
| `make retailrocket-evaluate` (all three, each run twice by `--check`) | 110 min |
| `make retailrocket-seeds` (retrieval and ranking, two seeds, once each) | 110 min |
| `make retailrocket-als` (checked run, then two seeds) | 275 min |
| `make retailrocket-drift` (one ranker fit, four replays) | 14 min |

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
  one 20-day validation period, from 29 retrieval variants and two ranker
  curves. A wider search would probably find more, especially for the
  two-tower model.
- **The candidate source is a deployment choice.** The ranker scores 4.6%
  higher over ALS candidates here, but the two-tower model remains the
  default because it is the better retriever on synthetic data.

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
