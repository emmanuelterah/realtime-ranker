# 0018. Category diversity as a greedy decay on calibrated probabilities

**Status:** Accepted

## Context

The ranker narrows the category mix of what it recommends. On RetailRocket,
one of its most important features is how much of the user's history falls in
an item's category, so its top 10 leans towards categories the user already
browses. Category entropy in the top 10 falls from 1.05 bits in two-tower order
to 0.94 bits after ranking. NDCG rewards that narrowing, because users often do
come back to the same category. A product usually wants some variety anyway,
and the evaluation could already measure the trade-off but nothing could act
on it.

## Decision

- **A greedy pass after ranking.** `ranker.ranking.diversity.diversify` fills
  the top k positions one at a time. Each pick takes the candidate with the
  highest calibrated probability × `decay ** n`, where n counts items of its
  category already placed. Ties go to the higher-ranked item, and items without
  a category are never discounted. Positions after k keep the ranker's order.
- **One parameter.** `category_decay` in (0, 1]; 1.0 leaves the order as it is.
  Working on calibrated probabilities makes the decay mean the same for the
  two-tower-fed and the ALS-fed ranker, whose raw scores are on different
  scales.
- **Shared code.** Evaluation (`DiversifiedRanker`) and serving
  (`RankingPipeline`) call the same function on the same input order, so a
  served list equals the evaluated one.
- **A rule fixed in advance.** `scripts/diversity_sweep.py` fits each ranker
  once before the validation split and re-orders its scores at ten decays.
  The rule picks the smallest decay whose validation NDCG@10 is at least 99%
  of the undiversified ranker's. The 1% is a product judgement; the report
  shows the whole curve for anyone who would choose differently.
- **No refit in evaluation.** `ranker_diverse` and `ranker_als_diverse` wrap
  the ranker fitted under the base name in the same run, so adding them costs
  no training time or memory.
- **Carried by the artifact.** `build_ranker` records the config's decay in the
  ranker manifest, and `RANKER_CATEGORY_DECAY` overrides it per deployment.
- **An optional config section.** `diversity` is optional, and absent sections
  are left out of the config hash, so every existing config and committed
  report keeps its hash.

## Alternatives considered

- **Maximal marginal relevance on item embeddings.** This is more general, but
  it needs a similarity that both candidate sources share, and the two-tower
  vectors and ALS factors live in different spaces. Categories are what the
  diversity metric measures, and they exist for 96% of items.
- **A hard cap per category.** "At most three per category" is easy to
  explain, but it is a step function: it removes the fourth item of a category
  however much better it is than the alternative.
- **A diversity feature in the ranker.** Diversity is a property of a list,
  not of an item, and LambdaMART scores items independently.
- **Subtracting a penalty from raw scores.** Raw LambdaMART scores have no
  fixed scale, so the same penalty would mean different things for each
  ranker and after each retrain.
- **Choosing the decay on the test split, or by eye on the curve.** That would
  make the reported cost meaningless.

## Consequences

- On RetailRocket the rule picks a decay of 0.8 for both rankers. On the test
  split it raises category diversity by 39.4% [+38.2%, +40.4%] for the
  two-tower-fed ranker and 27.8% [+27.1%, +28.5%] for the ALS-fed one, at
  −0.57% [−0.80%, −0.32%] and −0.51% [−0.75%, −0.32%] NDCG@10. Two more
  seeds give diversity lifts of 27–37% and NDCG losses of 0.4–0.7%, all four
  gates passing each time.
- With the two-tower model of [ADR 0030](0030-user-tower-options.md) the rule
  picks 0.85 for the two-tower-fed ranker and still 0.8 for the ALS-fed one;
  one decay is configured, 0.85. On test it raises diversity by 26.7% and
  19.8% at −0.4% and −0.3% NDCG@10, all four gates passing, and seeds 1 and
  2 give 19–30% more diversity for 0.2–0.5% of NDCG@10.
- The config then gained `diversity.by_source`, so each ranker takes the
  decay chosen for it: 0.85 over two-tower candidates and 0.8 over ALS
  candidates, which the build records in each ranker's manifest. On test the
  ALS-fed ranker's diversity lift rises from 19.8% to 27.8% [+27.1%, +28.5%],
  and its NDCG@10 cost from 0.3% to 0.5% [0.3%, 0.8%]; seeds 1 and 2 give
  27.2% and 27.3% for 0.4% and 0.5%, all gates passing.
- In serving the pass costs about 0.1 ms per request for a top 10 (0.2 ms for
  a top 20), and nothing when the decay is 1.0.
- Response scores are still each item's calibrated probability, so with
  diversity on, a lower-ranked item can show a higher score than one above it.
- A diversified ranker's re-ranking NDCG over the logged slate repeats its
  base ranker's: diversification acts on the top k of the candidate list, not
  on the shown slate.
- The decay is tuned on RetailRocket. Synthetic configs leave the section out,
  so diversity is off there.
