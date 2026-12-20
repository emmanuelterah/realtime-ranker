# 0029. Concurrent experiments in layers, with serving parameters

**Status:** Accepted

## Context

The canary spec held one experiment. Each test of a model waited for the one
before it, and nothing but artifact versions could be tested, so there was no
way to test a ranker and the diversity setting at the same time.

## Decision

- **A spec is a list of experiments in layers.** A user's position in a layer
  is SHA-256 of the layer name and the user id. Experiments in a layer take
  consecutive ranges, so they exclude each other and share the layer's
  remainder as control; layers hash independently, so their experiments
  overlap at random.
- **Layers may not change the same thing.** Pinning one artifact family
  (retrieval with its ranker) or setting one parameter from two layers is
  refused when the spec is written.
- **Experiments may set serving parameters**, `category_decay` and
  `retrieval_candidates`, as well as pin versions.
- **One pipeline per combination** of candidate arms, at most one per layer,
  sharing loaded artifacts, capped at 16 pipelines per spec.
- **Arms are logged per request** as a map, the analysis judges each
  experiment against its own control, and a plan records its control's share.
- **Promotion is per experiment.** Versions are promoted through `LATEST`;
  parameters must be set in the deployment, and the tools say which.
- **The single-experiment spec still reads**, as one experiment in a layer of
  its own name, with the same hashing as before.

## Alternatives considered

- **All experiments overlapping.** Two rankers would meet in the same users.
- **All experiments exclusive.** Every experiment takes traffic from the rest.
- **Promoting parameters through the bucket.** It would make the spec part of
  the deployment's configuration for good; parameters stay deployment
  settings.

## Consequences

- In a live run with two replicas and three experiments in two layers, all
  6,000 requests were served by the variant the hash gave, the mix matched
  the shares, and each experiment's planted effect was inside its interval.
- Five extra pipelines cost 43 MB on a replica; assigning a user to two
  layers takes 2.5 µs.
- The request log's `experiment` and `arm` fields became `arms`; the analysis
  still reads the old fields. `X-Arm` lists `name=arm` pairs.
