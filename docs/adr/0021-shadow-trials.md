# 0021. Shadow trials that gate a reloaded model on live traffic

**Status:** Accepted

## Context

Hot reload ([ADR 0020](0020-hot-reload.md)) refuses a candidate that cannot
load or cannot answer twenty smoke requests. A candidate that loads and
answers, but differently from the model serving now, went straight to every
user. On RetailRocket, a ranker built without the catalog file has the same
validation NDCG@10 as the serving one (0.669), so the evaluation gates do not
catch it either.

## Decision

- **A trial between check and swap.** When `RANKER_SHADOW_REQUESTS` is above 0,
  a candidate that passes the reload checks becomes a `ShadowTrial` instead of
  serving.
- **Live requests, after the response.** One in `RANKER_SHADOW_SAMPLE_EVERY`
  freshly ranked, undegraded requests is ranked again by the candidate as a
  background task after its response is sent, with the same inputs.
- **Four measures and fixed bounds.** Error rate, mean overlap of the top k,
  PSI of the candidate's scores in deciles of the served scores, and p99
  ranking time, each with a configured bound. A trial that times out short of
  requests fails.
- **The reloader decides.** Its next check after the trial completes swaps the
  candidate in or rejects it; a rejection is reported like any other refused
  reload. A newer publish replaces a running trial.
- **Off by default, 1 in 4 when on.** A trial's length depends on traffic, and
  sampling every request saturated a one-core worker at 200 requests per
  second.

## Alternatives considered

- **Shadow ranking before the response is sent.** It would add the candidate's
  time to every sampled request's latency.
- **A separate shadow deployment fed a copy of the traffic.** That isolates the
  CPU cost, but needs traffic mirroring and a second deployment, and compares
  across processes. In process, both models see exactly the same inputs,
  including the online features read for that request.
- **Replaying logged requests offline instead.** The request log has no online
  features, and the replay would be one more job to run on every publish.
- **Judging quality (NDCG on live outcomes).** Outcomes arrive minutes to days
  after the request and need joining to it. The trial asks a narrower question
  that can be answered in seconds: does the candidate behave like the serving
  model?
- **Overlap alone.** The catalog-less ranker overlapped 84% with the serving
  one, close to the 85% of a merely underfit ranker. Its scores were what gave
  it away.

## Consequences

- On RetailRocket, retrains that differ only by seed overlap 95% with score
  PSI 0.15–0.19 and pass; the catalog-less ranker has score PSI 0.92 and fails.
- An underfit 5-tree ranker passes: the trial cannot tell a slightly worse
  model from a different one.
- A deliberate change of model can fail the trial, and the bound has to be
  loosened for that rollout.
- At 1 in 4 sampled, serving latency during five trials was unchanged.
- Each replica runs its own trial on its own traffic and may decide at a
  different time, or differently. A coordinated canary across replicas is
  not built.
