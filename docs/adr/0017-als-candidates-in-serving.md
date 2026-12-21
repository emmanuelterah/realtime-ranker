# 0017. ALS candidates in serving, chosen per deployment with a load-time fallback

**Status:** Accepted

## Context

[ADR 0016](0016-ranker-over-als-candidates.md) showed offline that on
RetailRocket the ranker scores 4.6% higher NDCG@10 when it re-orders ALS
candidates instead of two-tower ones. Serving could only use two-tower
candidates. On the synthetic data the two-tower model is still the better
retriever, so the right source depends on the data and cannot be hard-coded.

Serving has constraints the evaluation does not:

- The serving image must not need PyTorch or any training code (ADR 0008).
- A ranker must never score candidates from a model it was not trained on
  (ADR 0012).
- Results are cached under the serving model's version, so two different
  models must never share a version.
- Every degraded response must say why.

## Decision

- **An ALS artifact.** It holds item factors and their Gram matrix
  (YᵀY + λI) as float64, the confidence weight alpha, and each user's last
  20 known items. Every file is checksummed in the manifest, and a manifest
  without `"source": "als"` is refused.
- **One fold-in, shared.** `fold_in` and `top_k` live in
  `ranker.retrieval.als`, which serving imports, and the training model
  calls the same functions. `build_als` refuses to publish unless the
  reloaded artifact returns exactly the training model's items and scores
  for 200 sampled users, and a unit test checks the same for every user of
  the test artifact.
- **Exact scoring, no index.** A request folds the user in (one 128 × 128
  linear solve) and scores every item (4,174 × 128 on RetailRocket). An
  index would make results approximate for a cost that is already small at
  this catalog size.
- **The source is a deployment setting.** `RANKER_CANDIDATE_SOURCE` is
  `two_tower` (the default) or `als`.
- **A ranker root per source.** `RANKER_RANKER_DIR` holds rankers trained on
  two-tower candidates and `RANKER_ALS_RANKER_DIR` those trained on ALS
  candidates. The ranker manifest records `candidate_source`, and a ranker is
  refused for any other source. Manifests written before this field mean
  two-tower. Rankers over ALS candidates are versioned `ranker_als-…`, so
  their cached results can never be served as a two-tower ranker's.
- **A load-time fallback.** If the configured source's artifact is missing
  or fails its checksums, the other source is loaded, with its own ranker if
  one is present, and `/v1/model` reports both the configured and the
  serving source. Request-time errors still fall back to popularity with
  `retrieval_error`, as before.

## Alternatives considered

- **An HNSW index over ALS factors.** It is needed at millions of items, not
  at thousands. It would make ALS candidates approximate, and they would no
  longer match the evaluation exactly. Exact scoring can be replaced by an
  index when the catalog grows, behind the same retriever interface.
- **float32 factors.** Half the memory and faster products, but serving
  scores would no longer equal the scores the ranker was trained on. The
  factors take 4 MB.
- **Falling back to the second source per request.** This would mean keeping
  both retrievers warm and running the second only when the first raises.
  A fold-in on a valid artifact does not fail in practice, so it would double
  memory and code paths for a case that the load-time fallback and
  popularity already cover.
- **One ranker root for both sources.** Simpler configuration, but building
  one source's ranker would move `LATEST` away from the other's, and the
  service would silently drop to retrieval order after a source switch.
- **Choosing the source automatically from evaluation results.** A
  deployment should change only when someone decides to change it; the
  evaluation informs that decision.

## Consequences

- On the RetailRocket artifacts (4,174 items, 128 factors), one ALS retrieval
  takes 0.38–0.40 ms at p50 against 0.12 ms for two-tower HNSW search, over
  the same 2,000 users in one process pinned to one core. End to end at 200
  requests per second with the ranker, p50 is 4.56–4.74 ms for ALS against
  4.21–4.36 ms for two-tower, and the p99 ranges overlap (13.6–15.5 ms against
  10.2–17.4 ms, three runs each). No request fell back in any run.

- Keeping the source a deployment setting paid off: with the two-tower model
  of [ADR 0030](0030-user-tower-options.md), the ranker scores 2.9% higher
  over two-tower candidates, so RetailRocket deployments go back to the
  default with no code change.
- Two rankers have to be built for a deployment that wants both the ALS
  path and the two-tower fallback ranked. Without the second ranker, the
  fallback serves two-tower retrieval order.
- `build_retrieval` and `build_als` share their snapshot handling
  (`ranker.training.cli`), and both artifact loaders share manifest
  verification.
