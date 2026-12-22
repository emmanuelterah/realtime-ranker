# 0016. The ranker re-orders ALS candidates on RetailRocket

**Status:** Superseded by [ADR 0030](0030-user-tower-options.md) on
RetailRocket: with that two-tower model the same rule keeps two-tower
candidates. Serving supports both sources since
[ADR 0017](0017-als-candidates-in-serving.md).

## Context

The ranker re-orders the top 100 candidates of a retrieval model, and it can
never recover a positive outside them. After tuning
([ADR 0015](0015-tuning-on-the-retailrocket-validation-split.md)), ALS's top
100 holds 0.692 of validation positives against 0.647 for the two-tower
model, the ranker's candidate source since [ADR 0012](0012-lambdamart-ranker.md).
On synthetic data the order is reversed. The question was whether the ranker
should take ALS candidates, a merge of both, or stay on the two-tower model,
and whether the answer carries through the ranker, not only retrieval.

## Decision

- **No merge.** `scripts/candidate_union.py` compared the union of both
  models' candidates with ALS alone at the same size, on validation. The
  union of both top 100s (145 candidates on average) holds 0.725 of
  positives, against 0.717 for ALS's own top 145. Two-tower adds only 3.3% of
  positives that ALS misses. A merge would cost a second retrieval path,
  per-source features and 45% more candidates to score, for under 0.01 of
  recall.
- **A candidate source per ranker, not per config.** `RankerModel` takes
  `candidate_source` (`two_tower` or `als`), and the evaluation registers
  `ranker_als` beside `ranker` and `ranker_frozen`. Adding a config field
  instead would have changed the hash of every existing config and
  invalidated every committed report's provenance.
- **A rule fixed in advance.** ALS candidates would be adopted only if
  `ranker_als` beat the two-tower-fed `ranker` on validation NDCG@10 with the
  paired 95% interval of the lift above zero. The rule is a gate on the
  validation split in `configs/retailrocket/ranking_als.yaml`.
- **Same ranker settings.** Both rankers use 150 trees and 31 leaves. That
  setting lies inside the near-maximum range of the validation tree-count
  curve for both sources (117 to 395 trees for two-tower candidates, 126 to
  395 for ALS), so neither ranker is handicapped.

## Alternatives considered

- **Merge ALS and two-tower candidates.** Rejected on the measurement above.
- **Switch retrieval to ALS everywhere, including synthetic data.** On
  synthetic data the two-tower model is the better retriever, so the right
  source depends on the data. Making it a choice per ranker keeps both
  results reproducible.
- **Change serving first.** Serving would need an ALS artifact, its
  checksums, the binding between ranker and retrieval versions, a fallback
  when ALS fails, and a latency test. That is worth building only after the
  offline result is in.
- **Tune the ALS-fed ranker separately.** Its curve was measured, and the
  shared setting is already inside its near-maximum range. A separate
  setting would need a separate ranker config section for a gain the curve
  says is below 0.001.

## Consequences

- On validation the ALS-fed ranker scores 0.299 NDCG@10 against 0.287,
  +4.3% [+3.3%, +5.1%], so the rule is met. On test it scores 0.326 against
  0.311, +4.6% [+3.9%, +5.6%], and +41.4% over plain two-tower order.
  With every model seed set to 1, then 2, the validation lift is +4.6% and
  +4.4% and the test lift +5.2% and +5.5%, each with an interval above zero.
- Category diversity in the top 10 rises from 0.94 to 1.03 bits: ALS
  candidates are more varied than two-tower ones after re-ranking.
- Holding two point-in-time rankers in one evaluation exceeded 7 GB at first.
  Each ranker kept its own copy of the 1.7 million-event replay stream, and
  ALS solved in chunks sized for 32 factors. The dataset now builds the
  stream once and hands out filtered views of it, and ALS chunks are capped
  by memory. Both changes leave every result bit-identical; the synthetic
  reports and the tuned validation metrics reproduce exactly.
- Serving took ALS candidates in [ADR 0017](0017-als-candidates-in-serving.md),
  selected per deployment with `RANKER_CANDIDATE_SOURCE=als`.
- With the two-tower model of [ADR 0030](0030-user-tower-options.md), the
  same rule reverses the choice: the ALS-fed ranker scores 0.299 on
  validation against 0.310, −3.5% [−4.3%, −2.8%], and 0.326 on test against
  0.336, −2.9% [−3.5%, −2.2%], and −3.2% on validation with seeds 1 and 2.
  Two-tower candidates are again the better source on RetailRocket. The union of both top 100s beats the two-tower model's own
  top 142 by 0.007 of validation recall, so there is still no merge.
