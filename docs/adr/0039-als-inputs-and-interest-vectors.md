# 0039. ALS factors as item-tower inputs and several vectors per user: built, measured, not adopted

**Status:** Accepted

## Context

After [ADR 0035](0035-attention-and-property-tokens.md) the two-tower model was
still level with ALS on RetailRocket Recall@100 (0.709 against 0.692 on
validation), and three ideas were left untried: ALS factors as inputs of the
two-tower model, several vectors per user, and property tokens on new items,
where they should matter most. The rule was to adopt a change only if it
improves what users get, which is the ranker's order over the candidates.

## Decision

- **Build each as an option, off by default, and keep the round 4 model.**
  - `als_inputs: item` (or `only`) gives the item tower a learned projection of
    each item's ALS factors, fitted on the same events. Serving needs nothing
    new: item vectors and the history table are computed when the artifact is
    built.
  - `pooling: interests` pools the history once per interest, each with a
    learned query and position weights, into `interests` user vectors. An item
    scores its best inner product over them, in training and in retrieval;
    serving has the same pooling in NumPy, and the artifact searches once per
    vector and keeps each item's best score.
  - `scripts/new_items.py` measures recall on positives whose item had no event
    before the cutoff.
- Selection on validation Recall@100 under the rule of
  [ADR 0015](0015-tuning-on-the-retailrocket-validation-split.md); adoption
  needs the ranker's test NDCG@10 to improve over the configured seed and seeds
  1 and 2.

## Alternatives considered

- **Adopting four interest vectors for their retrieval gain.** On test they
  raised two-tower Recall@100 from 0.717–0.721 to 0.727–0.729 and NDCG@10 from
  0.256–0.264 to 0.272–0.276, consistently. The ranker over their candidates
  scored NDCG@10 0.3349–0.3350 against 0.3334–0.3355, inside every interval,
  for four index searches per request. Users would not see better lists.
- **Eight interests.** 0.716 on validation, within 0.002 of four, at 1.3 times
  the training time.
- **The ALS fold-in of the history as a user-tower input.** It needs a
  128-by-128 solve per training example and ALS's factors in the retrieval
  artifact; with item factors already adding nothing, I did not build it.

## Consequences

- Validation Recall@100: ALS item factors 0.697 to 0.703; one, two, four and
  eight interests 0.705, 0.710, 0.715 and 0.716; against 0.709.
- Search on the 4,174-item index: 0.17 ms at the median for one vector, 0.89 ms
  for four, searched one at a time because one batched call took 8.1 ms.
- New items: 304 validation positives on 30 items; property tokens found 41.1%
  of them against 40.5%, two positives.
- The test-split reports of four interests are kept in
  `reports/retailrocket/interests`; no configured report or artifact changed.
