# 0035. Attention over history and property tokens: built, measured, not adopted

**Status:** Accepted

## Context

After [ADR 0030](0030-user-tower-options.md) the two-tower model was level with
ALS on RetailRocket Recall@100 (0.717 against 0.712 on test), far from the 10%
lead its gate asks for. The two changes listed as the way forward were an
attention-based sequence model in the user tower and item features beyond an
id and a category.

## Decision

- **Build both as options, measure them, keep the round 4 model.**
  `pooling: attention` runs one pre-norm transformer layer with learned
  position embeddings over the history and reads it at the most recent
  position; serving has the same layer in NumPy, with the same parity check.
  `item_tokens` averages an embedding of each item's hashed property tokens in
  the item tower; `python -m ranker.data.item_tokens` builds them from
  RetailRocket's `item_properties`, earliest value per property.
- Selection uses the rule fixed for tuning
  ([ADR 0015](0015-tuning-on-the-retailrocket-validation-split.md)):
  validation Recall@100. Neither option passed the round 4 model's 0.709.
- Both options stay, off by default, with their tests.

## Alternatives considered

- **Adopting attention for its better NDCG@10.** Trained for 16 epochs it
  ordered its top 10 slightly better (0.245 against 0.241, overlapping
  intervals) but found fewer positives in its top 100 (0.697), and the ranker
  re-orders those candidates anyway.
- **Deeper attention, or more heads.** Four heads scored 0.699; with one layer
  already behind, I did not try a second.
- **Removing the options.** They cost nothing when off, are covered by tests,
  and a dataset with longer histories or new items could use them.

## Consequences

- Validation Recall@100: attention 0.689 to 0.700 over six variants,
  property tokens 0.708, both together 0.700, against 0.709.
- Attention took 1.7 to 3.2 times as long to train, property tokens 3.6
  times.
- No report, artifact or downstream measurement changed.
- What remains untried is listed in the design document's "Not built yet"
  section.
