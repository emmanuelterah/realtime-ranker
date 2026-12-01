# 0010. Promotion gates in configuration

**Status:** Accepted

## Context

A new model should replace the old one only if it is measurably better on the
metric its stage exists for. Left to people reading tables, that decision gets
made inconsistently, and regressions slip through when the numbers are close.

## Decision

Gates are declared in the evaluation config: a model, a metric, a set of
baselines, and a minimum relative lift over the best of them, on a named
split and segment. The evaluation writes its report and then exits with
status 1 if any gate fails, so CI blocks a model that misses one.

The retrieval config requires ALS to beat popularity on Recall@100, and the
two-tower model to beat both popularity and ALS by at least 10%.

## Alternatives considered

- **Thresholds in code.** Harder to review and to change per experiment.
- **Absolute thresholds (Recall@100 > 0.85).** Break as soon as the data
  changes. A lift over a baseline computed on the same split moves with the
  data.
- **Significance tests as gates.** Better in principle; with the bootstrap
  intervals already in the report, a test-based gate is a natural extension.
  A fixed lift is simpler to state and to reason about for now.

## Consequences

- The gates are part of the config, so their hash is part of every report.
- A lift computed against the best of several baselines cannot be gamed by
  comparing only against the weakest.
- Gates run on the test split. Tuning against them repeatedly would overfit
  the test period; tuning belongs on validation.

## Amendment: absolute gates and lift intervals

Calibration error has no baseline to beat, so a gate may instead set a
ceiling (`max_value`). Relative gates now also report a paired bootstrap
interval for the lift, resampling requests with both models' values kept
together. The pass rule is still the point estimate against `min_lift`; the
interval shows how much the decision depends on which requests landed in
test. The ranking config uses both kinds; see
[ADR 0012](0012-lambdamart-ranker.md).
