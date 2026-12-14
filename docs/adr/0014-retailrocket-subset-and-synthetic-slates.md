# 0014. Real-data evaluation on a filtered RetailRocket subset with synthesized slates

**Status:** Accepted

## Context

Every model in this repository had only been measured on data from my own
generator, which shares assumptions with the models. I needed a real event
log that the unchanged pipeline could ingest, label, split and evaluate.

RetailRocket is a public log of 2.76 million events from a real shop, over 4.5
months. It has views, add-to-carts and transactions, but no impressions and
no request context. Its long tail is extreme: the median visitor has one
event and the median item three. The full log would produce 2.7 million
synthesized slates, and the ranking evaluation already takes 34 minutes on a
filtered subset of 167,000.

## Decision

- **Slates.** The converter builds a 9-item slate at each view: the viewed
  item at a random position and 8 distractors. Distractors are the items of
  uniformly drawn earlier events, so they are weighted by popularity before
  the view and never by popularity after it.
- **Repeat views.** A view is dropped when the same visitor's previous event
  was on the same item. A view that returns to an item after other items is
  kept.
- **Heavy visitors.** Visitors with more than 1,000 events after collapsing
  are dropped. There are 27 of them.
- **A 5/20 k-core.** Visitors with at least 5 events and items with at least
  20, repeated until both hold. This keeps 185,455 events, 17,370 visitors
  and 4,174 items.
- **Categories.** Each item's earliest recorded category.
- **Unchanged configs.** The synthetic configs, including hyperparameters and
  gates, are used as they are. The make targets report gates without failing
  on them. *Amended:* the settings were later tuned on the validation split;
  see [ADR 0015](0015-tuning-on-the-retailrocket-validation-split.md).
- **Pinned download.** A script fetches the CSVs from a Hugging Face mirror
  pinned to one commit and checks each file's SHA-256.

## Alternatives considered

- **The full log.** It covers one-visit traffic, which the subset does not.
  But that traffic has no history, so every personalized model falls back to
  popularity on it, and it would make the evaluation about 15 times slower.
- **Distractors weighted by popularity over the whole file.** This is what
  the converter did before. It puts each item's future popularity into every
  earlier slate.
- **Uniform distractors.** No leak, but almost every distractor would be a
  rarely viewed item. Re-ranking would then be trivially easy for any model
  that knows popularity.
- **No slates: next-item metrics only.** The full-catalog metrics do not need
  slates. But the labels, the ranker's training data and calibration all go
  through impressions, so the pipeline would need a second label path just
  for this dataset.
- **A k-core counted over the training period only.** This avoids selecting
  on future activity. But users who first appear during validation or test
  never qualify, so the cold-start segment would be empty.
- **A recent time window instead of a k-core.** A shorter log is cheaper. But
  it keeps the same long tail, with one-event visitors and rarely seen items,
  and it shortens the history that retrieval learns from.
- **Retuning before the first measurement.** Tuning would give better
  numbers, but they would no longer show how the system tuned on synthetic
  data transfers. Tuning comes after this baseline.
- **Kaggle as the download source.** It is the original, but it needs an
  account and an API token. The mirror's `events.csv` has exactly the
  published row count and per-type counts.

## Consequences

- The results cover engaged visitors and the most-viewed 1.8% of items.
- Re-ranking NDCG and calibration are measured on slates I built, which are
  easier than slates a production system would show.
- With synthetic settings, the two-tower model fails its "10% above ALS on
  Recall@100" gate on this data (+5.8% [+4.7%, +6.8%]), and the ranker's lift
  over two-tower order is 32%, against 11% on synthetic data. After tuning
  these are −7.8% and 35%
  ([ADR 0015](0015-tuning-on-the-retailrocket-validation-split.md)).
- `make retailrocket` takes about two hours on two cores, so it is not part
  of CI.
- Request ids are `req_rr_<row>`. The previous scheme, visitor plus
  millisecond, collided for 1,179 impressions when one visitor had two views
  in the same millisecond.
