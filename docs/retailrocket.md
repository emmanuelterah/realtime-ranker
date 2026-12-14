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
          ─► ingest ─► snapshot ─► contracts ─► evaluate (same configs as synthetic)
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

### Unchanged configs

The evaluation uses `configs/baseline.yaml`, `configs/retrieval.yaml` and
`configs/ranking.yaml` exactly as they are for synthetic data. Hyperparameters,
the 24-hour label window, splits, the ranker's 80 trees and the gates are all
unchanged. I did not tune anything for this data, so these numbers measure
how the synthetic-tuned system transfers. Tuning on the validation split is
the obvious next step, and it would raise the numbers.

The make targets pass `--no-gates`. The gates are reported in each report,
but a failure does not stop the remaining evaluations, because this run
measures the system rather than deciding whether to promote a model.

## Results

Snapshot `875cd581f131b813`: 1,683,829 events, of which 1,498,374 are
synthesized impressions. Mature labels cover 99.7% of impressions, and 97.6%
of outcomes are credited to an impression. Validation starts on 7 August
and test on 27 August 2015. 909 visitors are in the cold-start holdout.
Full reports:
[`baseline`](../reports/retailrocket/baseline.md),
[`retrieval`](../reports/retailrocket/retrieval.md),
[`ranking`](../reports/retailrocket/ranking.md).

**Test split, 16,564 requests:**

| Model | Recall@100 | Recall@10 | NDCG@10 (95% CI) | MRR | Coverage@10 |
|---|---:|---:|---|---:|---:|
| Random | 0.024 | 0.002 | 0.001 | 0.001 | 1.000 |
| Popularity | 0.149 | 0.038 | 0.020 [0.018, 0.022] | 0.019 | 0.002 |
| ALS | 0.610 | 0.248 | 0.140 [0.135, 0.144] | 0.120 | 0.353 |
| Two-tower | 0.645 | 0.379 | 0.233 [0.228, 0.239] | 0.197 | 0.933 |
| Ranker, frozen features | 0.645 | 0.441 | 0.301 [0.295, 0.307] | 0.265 | 0.927 |
| Ranker, point-in-time features | 0.645 | 0.451 | 0.307 [0.302, 0.314] | 0.270 | 0.898 |

Global and context popularity are identical here, because every RetailRocket
event has the same surface and locale.

**Gates**, test split, with 95% paired bootstrap intervals on the lift:

| Gate | Synthetic | RetailRocket | Result on RetailRocket |
|---|---:|---:|---|
| ALS Recall@100 above popularity | +2.0% | +309.9% [+296.5%, +325.4%] | pass |
| Two-tower Recall@100 at least 10% above popularity | +13.6% | +333.6% [+320.4%, +351.1%] | pass |
| Two-tower Recall@100 at least 10% above ALS | +11.3% | +5.8% [+4.7%, +6.8%] | **fail** |
| Ranker NDCG@10 at least 5% above two-tower order | +11.4% | +32.0% [+30.1%, +33.8%] | pass |
| Ranker ECE at most 0.05 | 0.0012 | 0.0002 | pass |

The ranker's validation-split lift is +32.8% (0.281 against 0.212), so the
test result is not specific to one period.

## What the real data changed

**Popularity is close to useless.** On synthetic data popularity reaches 0.80
Recall@100; here it reaches 0.15. The synthetic generator draws targets from a
Zipf distribution over 400 items, so the head covers most demand. Real demand
over 4,174 items is much flatter at the top. Popularity remains the right
fallback for visitors with no history, because nothing else can serve them,
but it should not be read as a strong baseline.

**Two-tower beats ALS on what it is used for, but not by the margin the gate
asks.** Two-tower's Recall@100 lead over ALS shrinks from 11.3% to 5.8%, and
the gate fails. Its lead in the top 10 grows: NDCG@10 is 0.233 against 0.140
(+66%) and Recall@10 0.379 against 0.248. It also covers 93% of the catalog in
its top 10s against ALS's 35%. Retrieval exists to put the right item
somewhere in the 100 candidates the ranker sees. By that measure the
two-tower model is better than ALS, but less clearly than synthetic data
suggested. I am keeping the gate as it is. Lowering it after seeing a
failure would make it meaningless.

**The ranker matters far more.** The ranker's lift over two-tower order is
32% on real data against 11% on synthetic. Its most important feature by
gain is `item_in_history`, followed by `user_category_share` and
`retrieval_rank`. Revisiting a product seen earlier, but not immediately
before, is common in real shopping, and the synthetic generator does not
model it. The two-tower model ranks by similarity and has no notion of
"seen before", so the ranker adds exactly the signal it lacks.

**Fresh features help a little.** The point-in-time ranker scores 0.307 and
the frozen-feature ranker 0.301, on both warm users and all users, and the
same ordering holds on validation (0.281 against 0.274). The intervals
overlap and I have not computed a paired interval for this comparison, so I
treat it as a consistent small gain rather than an established one. On
synthetic data there was no difference at all, for the reasons in
[Online features](features.md#what-it-changed-in-the-results).

**Cold-start users are not harder here.** Cold-start users are held out of
training but keep their own history at request time; 91.5% of their test
requests have some. The two-tower model encodes history at request time, so
it serves them about as well as warm users (NDCG@10 0.265 [0.240, 0.287] on
791 requests, against 0.231 on warm). The segment measures users the model
never trained on, not users without history.

**The ranker narrows category diversity.** Category entropy in the top 10
falls from 1.15 bits for two-tower to 0.94 for the ranker, a larger drop
than on synthetic data. `user_category_share` is the second most important
feature, so the ranker leans towards categories the user already browses.
This is the problem the diversity control in
[Not built yet](DESIGN.md#10-not-built-yet) is for.

**Calibration error is small partly because positives are rare.** The ranker
predicts an average probability of 0.0071 against a positive rate of 0.0069
over all 100 candidates, and ECE is 0.0002. With a 0.7% base rate, even a
badly calibrated model has small absolute errors. ECE over each top 10 is
0.0016, where positives are denser. The 0.05 ceiling was set on synthetic
data and is loose here.

## Cost

Measured in the cloud workspace (two cores, no GPU), one run each, without
`--check`:

| Step | Wall time |
|---|---:|
| Conversion | 46 s |
| Ingestion | 59 s |
| Baseline evaluation | 32 s |
| Retrieval evaluation | 3 min 1 s |
| Ranking evaluation | 34 min 23 s |

The ranking evaluation trains the two-tower model again inside each ranker
fit, for each split, on about 140,000 positive events. Resident memory
reached about 5 GB (sampled with `ps` during the run). `make retailrocket`
runs every evaluation with `--check`, which runs it twice, so the whole
target takes about 80 minutes.

## Reproducibility

`--check` passed for all three evaluations on this data: two complete runs
produced identical reports apart from provenance. The converter is
deterministic for a given seed. Rows are sorted by time, visitor, event type
and item before anything else happens, and distractors are drawn from a
seeded generator in that order.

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
- **Untuned.** Every hyperparameter was chosen on synthetic data.
- **One seed.** I have not yet repeated the two-tower and ranker fits across
  seeds on this data, as I did on synthetic.

## Commands

```bash
make retailrocket-fetch      # ~1 GB into data/retailrocket/raw, SHA-256 verified
make retailrocket-data       # subset -> data/retailrocket/events.jsonl + catalog.json
make retailrocket-ingest     # ingest, snapshot, contracts -> data/retailrocket/offline
make retailrocket-evaluate   # reports/retailrocket/{baseline,retrieval,ranking}.md
make retailrocket            # all four
```

Converter options for other subsets:

```bash
uv run python -m ranker.data.retailrocket --input data/retailrocket/raw/events.csv \
  --min-user-events 5 --min-item-events 20 --max-user-events 1000   # the defaults
  # --keep-repeat-views   keep views of the item the visitor's previous event was on
  # --full                no filtering at all (2.6 million slates; too slow to evaluate)
```
