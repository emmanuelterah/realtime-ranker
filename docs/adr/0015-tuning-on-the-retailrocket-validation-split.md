# 0015. Tuning on the RetailRocket validation split with a selection rule fixed in advance

**Status:** Accepted

## Context

The first RetailRocket evaluation ([ADR 0014](0014-retailrocket-subset-and-synthetic-slates.md))
used settings chosen on synthetic data. Those numbers showed how the system
transfers, not what it can do on this data. Tuning can easily turn into
tuning on the test set, or into tuning the favoured model harder than its
baseline. Either would make the comparison between models meaningless.

## Decision

- **Validation only.** Every choice is made on the validation split, with
  models fitted on events before it. `scripts/tune_retrieval.py` and
  `scripts/ranker_rounds.py` never read the test split.
- **Selection rule fixed before any result.** Retrieval variants are ranked by
  validation Recall@100, which is what retrieval is for. Among variants
  within 0.002 of the best, I take the cheaper or simpler one. The ranker
  takes a tree count inside the range within 0.001 of its smoothed maximum,
  as on synthetic data.
- **Equal effort for the baseline.** ALS gets the same one-at-a-time sweep and
  combination round as the two-tower model, with a similar number of
  variants.
- **A committed search.** The variants are in
  `configs/retailrocket/retrieval_grid.yaml`, and every result, including the
  ones that lost, is in `reports/retailrocket/tuning_retrieval.md` and
  `reports/retailrocket/tuning_ranker.md`.
- **Separate configs.** The tuned settings live in `configs/retailrocket/`.
  The synthetic configs, and so the synthetic reports, are unchanged.
- **Gates unchanged.** Thresholds are a policy about how much better a model
  must be. They are not a parameter to fit to the data.
- **Seeds repeated on test.** The final retrieval and ranking evaluations run
  again with seeds 1 and 2 through `--set` overrides, so the reported numbers
  are not one lucky initialisation.

## Alternatives considered

- **Bayesian or random search (Optuna and similar).** These find better
  settings per fit. But each ranker curve takes 47 minutes here, so the
  budget is a few dozen fits whatever the method. A small grid with a rule
  stated in advance is easier to review, and every point in it can be
  re-run with one command.
- **Choosing on the test split.** This is the error the validation split
  exists to prevent.
- **Tuning only the two-tower model.** Cheaper, and it would have made the
  two-tower model look better than it is: ALS gained far more from tuning
  than the two-tower model did.
- **Changing the synthetic configs.** One config for both datasets is
  simpler. But the synthetic settings were chosen on synthetic data, and
  changing them would silently change every committed synthetic report.
- **Lowering the gate after tuning.** The two-tower model fails its gate
  against ALS by more after tuning than before. Moving the threshold to make
  it pass would empty the gate of meaning.
- **Nested cross-validation over time.** More robust choices, but several
  times the cost, with one validation period already 20 days long.

## Consequences

- On the test split ALS improves from 0.610 to 0.713 Recall@100, and the
  two-tower model from 0.645 to 0.657. The two-tower model is now 7.8% below
  ALS on Recall@100 ([−8.5%, −7.2%]) and about level on NDCG@10, so the
  "two-tower at least 10% above ALS" gate fails by more than before.
- The ranker moves from 80 to 150 trees. Its test NDCG@10 rises from 0.307 to
  0.311, and its lift over two-tower order from 32.0% to 35.1%
  ([+33.1%, +37.0%]).
- The default candidate source, the two-tower model, is no longer the best
  retrieval model on this data. The decision is recorded in
  [Not built yet](../DESIGN.md#10-not-built-yet), not taken here.
- Seeds 1 and 2 reproduce every conclusion: ALS leads by 7.8% to 8.2%, and
  the ranker's lift is 33% to 36%.
- Every evaluation command accepts `--set SECTION.KEY=VALUE`, and the
  override is recorded in the report's config and config hash.
- ALS with 192 factors ran out of memory at 6.2 GB on a 7 GB machine during
  the search. The cause was the solver's chunking, since fixed; a 128-factor
  fit now peaks well under 2 GB with bit-identical results, and 192 factors
  is untested rather than infeasible.
