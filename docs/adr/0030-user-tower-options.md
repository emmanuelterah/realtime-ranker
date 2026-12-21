# 0030. Position-weighted, item-space history in the user tower

**Status:** Accepted

## Context

On RetailRocket, tuning settings moved the two-tower model by 2% and left it
7.8% behind ALS on test Recall@100 (0.657 against 0.712). A diagnosis on the
validation split found where it lost. A third of the positives (32.6%) are
items the user has already seen; ALS found 95.5% of them in its top 100 and
the two-tower model 88.7%. ALS's lead also grew with history length, from 2.6
points of Recall@100 at one prior item to 7.6 points at 20 or more. The user
tower averaged id embeddings: every position counted the same, and the
average lived in a different space from the item vectors it was matched
against.

## Decision

- **Learned position weights.** `pooling: position` learns one logit per
  history position and pools with their softmax over the positions present.
- **History pooled in item space.** `history_space: item` pools the item
  tower's output for each history item, instead of the id embedding.
- **A residual from history.** `residual: true` adds the pooled history,
  times a learned scale, to the user tower's output before normalising.
- **Defaults keep the old model.** Each option is a config field whose
  default is the previous behaviour, and fields at their default are left out
  of the config hash, so the synthetic configs, their reports and older
  artifacts are unchanged.
- **Serving mirrors the options in NumPy.** The artifact stores the position
  weights, each history token's item-tower vector and the residual scale; a
  parity test covers every combination, including histories longer than the
  position weights.
- **The RetailRocket configs use all three.** Chosen on validation by the
  rule fixed in [ADR 0015](0015-tuning-on-the-retailrocket-validation-split.md).

## Alternatives considered

- **Full softmax over all 4,174 items** instead of in-batch negatives. It
  scored 0.647 on validation, no change, and 0.641 at temperature 0.05.
- **Item-space pooling without the residual.** 0.659, worse than either
  option alone; the residual is what makes item-space history useful.
- **Twice the width.** 0.711 against 0.709, inside the selection rule's
  tolerance, for 2.7 times the training time.
- **A longer history or more epochs.** 50 items scored 0.707 and 16 epochs
  0.709, no gain.
- **An attention-based sequence model.** Not built. Position weights capture
  recency at the cost of 20 parameters; attention would also model which
  items occur together, at a higher serving cost than one weighted sum.

## Consequences

- Validation Recall@100 rose from 0.647 to 0.709. On test it is 0.717 against
  ALS's 0.712 (+0.6% [+0.0%, +1.1%]), so the gate requiring a 10% lead over
  ALS still fails. NDCG@10 rose from 0.230 to 0.264, ahead of ALS's 0.237
  with intervals that do not overlap.
- The model now finds 93.9% of repeat positives and 59.8% of new ones,
  against ALS's 95.5% and 56.5%, and leads ALS in every history-length band.
- The ranker over two-tower candidates rose from 0.311 to 0.336 NDCG@10. Its
  lift over two-tower order fell from 35.1% to 27.1%, because that order now
  already favours seen items.
- Top-10 category diversity of two-tower order fell from 1.05 to 0.85 bits.
- A RetailRocket fit takes 79 s against 15 s, because every batch runs the
  item tower over the whole vocabulary to pool history.
