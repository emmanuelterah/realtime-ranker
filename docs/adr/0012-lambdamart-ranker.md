# 0012. A calibrated LambdaMART ranker over retrieval candidates

**Status:** Accepted

## Context

The two-tower model orders its 100 candidates by cosine similarity. It cannot
use signals that change daily (recent popularity, exposure), signals about the
specific user-item pair (has this user bought it before?), or the time of the
request. A second stage over a small candidate set can afford those features.

The second stage has to be trained without leakage, run in a few
milliseconds, and never make serving less available than retrieval alone.

## Decision

A LightGBM `lambdarank` model with 24 features computed by one function shared
by training, evaluation and serving.

- **Training data.** For a cutoff `C`, requests in `[C − window, C − 24 h)`,
  with candidates from a two-tower model fitted before `C − window` and
  features from a state frozen at `C − window`. The window is 30% of the
  labeled span.
- **Calibration.** Isotonic regression from raw score to any-positive outcome,
  fitted on the newest 20% of the window and exported as interpolation knots.
  Ordering uses the raw score; responses return the probability.
- **Gates.** NDCG@10 at least 5% above the two-tower order, and ECE at most
  0.05, both on the test split.
- **Serving.** The artifact is bound to one retrieval version. A mismatch, a
  failed checksum, an exception, or too little time left in the request budget
  all serve retrieval order and report why.

## Alternatives considered

- **XGBoost or CatBoost.** Both have ranking objectives. CatBoost's handling
  of categorical features is better, but these four categorical features have
  few values and integer codes work. LightGBM's deterministic mode, small
  wheel and fast small-batch prediction decided it.
- **A pointwise classifier (logistic or GBDT).** Simpler, and it gives
  probabilities directly. It optimises accuracy over all 100 candidates rather
  than the order of the top ones, which is what NDCG and users care about.
- **A neural ranker (DLRM or DCN style).** Would share embeddings with the
  two-tower model. It needs far more data than 1,100 training requests and
  would bring PyTorch, or another export path, into serving.
- **Training the ranker on the two-tower model's own training period.**
  Simpler, and it gives more data. It leaks: the retrieval features would be
  computed by a model that has already seen those positives, and the ranker
  would over-trust them.
- **Platt scaling.** Assumes a sigmoid relationship between score and
  probability. Isotonic makes no such assumption and had enough data.

## Consequences

- The ranker lifts test NDCG@10 by 12.0% [+8.6%, +15.4%] on synthetic data,
  stable across seeds, and collapses when trained on shuffled labels.
- The serving image gains LightGBM and the system library `libgomp1`. It does
  not gain scikit-learn; calibration is two arrays and `np.interp`.
- Serving adds about 1 ms at the median.
- Features are frozen at artifact build. Until an online feature store
  exists, the ranker cannot react to what a user did since the last build.
- Gates can now be absolute (`max_value`) as well as relative, because a
  calibration error has no meaningful baseline to beat.

## Amendment: a fixed number of trees

Early stopping on about 280 validation requests chose between 3 and 33 trees
from fit to fit, because validation NDCG@10 is flat over that range. The tree
count is now a fixed 80, chosen with `scripts/ranker_rounds.py` from a curve
averaged over five blocks of the validation-split window and three seeds,
which is flat to within 0.001 from 33 to 134 trees. The test lift across seeds
narrowed from a 1.6-point spread to 0.7. See the
[ranking guide](../ranking.md#number-of-trees).

## Amendment: online features

The frozen-features consequence above no longer holds when the online feature
store is enabled. The ranker now trains on features replayed to each request
and serves features read from the store; the frozen state in the artifact is
the fallback. See [ADR 0013](0013-online-feature-store.md).
