# 0026. Canaries by hashed user, synced as a spec file, judged by a fixed-horizon plan

**Status:** Accepted

## Context

Shadow trials and probation check that a new model is safe to serve, on each
replica separately. Outcome monitoring measures click-through per version, but
only before and after a swap, and a live run showed that comparison inflating
a planted +8.5-point change to +30. Deciding whether a model is better needs
both versions serving at once to randomly assigned users, on every replica
alike, and a decision rule fixed before the data arrives.

## Decision

- **A canary is a spec file** (`canary.json`: name, share, pinned versions)
  next to the artifacts. Hot reload's interval drives a `CanaryController`
  that builds the candidate pipeline from the pinned versions, checks it like
  a reload candidate, and serves it to the candidate arm. A bad spec or a
  failed check stops the canary.
- **Users are assigned by SHA-256 of the experiment name and the user id.**
  Every replica, and the analysis, computes the same arm with no shared
  state. The request log records `experiment` and `arm`.
- **Object storage carries the spec.** `publish --stage` uploads a version
  without moving `LATEST`; `python -m ranker.sync.canary start|stop|promote`
  edits the bucket; each sidecar pulls the pinned versions, then the spec.
- **Promotion has no gap.** A removed spec whose versions `LATEST` already
  names keeps the canary serving until the control pipeline has swapped, and
  a request gets no arm once control serves the candidate's model.
- **A fixed-horizon, non-inferiority plan.** `abtest plan` sizes the
  experiment from the baseline, margin, share and design effect and writes a
  plan; `abtest analyse` prints the plan's hash and decides `invalid` (sample
  ratio mismatch), `waiting`, `promote` (the interval's lower end above
  −margin) or `stop`.
- **A guardrail alert**, `CanaryDegraded`, on the candidate arm's share of
  errors and degraded results against control's.

## Alternatives considered

- **A coordinator or shared store for assignment.** A call per request for
  what a hash gives for free.
- **Routing at the load balancer or a separate canary deployment.** Needs
  user-sticky ingress, splits cache, logs and metrics, and doubles pods.
- **Environment variables for the spec.** Every change becomes a rolling
  restart, during which replicas disagree.
- **Sequential testing.** Makes peeking safe; more to get right. The fixed
  horizon came first.

## Consequences

- In a live run with two replicas syncing through S3, both started the canary
  94 ms apart; 798 users served by both replicas never got different arms;
  19.3% of users were candidates for a 20% share; promotion left no candidate
  user on the old model.
- On simulated experiments the decision rule promoted a candidate worse by
  exactly the margin 0.5% of the time at the planned size, and 9.0% when
  peeking at every tenth of it. It promoted an equal candidate 89.8% of the
  time, against a planned power of 80%, because the true design effect was
  about 2.1 rather than the planned 2.6.
- The sample-ratio check catches gross mismatches only: at about 750
  candidate users it flagged a 10% loss of candidate users in 10% of runs and
  a 5% loss never.
- Last-touch attribution still dilutes both arms when users are served often;
  the randomized difference shrinks towards zero instead of being inflated.
- One canary at a time, and an operator decides; nothing promotes on its own.
