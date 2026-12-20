# 0028. Sequential plans with a confidence sequence, and a promotion job

**Status:** Accepted

## Context

A canary's fixed-horizon plan is valid only when judged once, at its planned
size. Simulated experiments showed that looking ten times and acting on the
first good look promoted a candidate worse by the margin 18 times as often as
the single look. A broken candidate kept serving its share until the planned
size, and every decision needed an operator.

## Decision

- **A sequential plan type.** `abtest plan --sequential` writes a plan with a
  maximum size, a first look at a twentieth of it, and the tuning `rho` of a
  normal-mixture confidence sequence (Robbins) for the difference. It promotes
  as soon as the sequence's lower end is above −margin, stops as soon as its
  upper end is below 0, and stops at the maximum otherwise. The maximum is set
  so that an equal candidate clears the margin with the planned power there.
- **Fixed plans stay** as the default, unchanged.
- **A promotion job**, `python -m ranker.offline.promote`, meant for a
  schedule. It refuses a running canary whose name or share differs from the
  plan's, analyses, promotes or stops only with `--apply`, and appends each
  decision, with the plan's hash and bounds, to a log.

## Alternatives considered

- **Group-sequential designs with alpha spending.** Narrower bounds, but they
  need the looks' information fractions in advance, which a job on a clock
  over varying traffic does not have.
- **Acting on a fixed plan before its size.** Measured to about triple false
  promotion.
- **Promoting inside the API.** It does not have the outcomes; they live in
  the event stream and the offline store.

## Consequences

- On 2,000 simulated runs per case, with 20 looks: a candidate worse by the
  margin was promoted 0.6% of the time (fixed plan, one look: 3.05%; looked at
  early: 8.95%). One 8 points worse was stopped after a median 19% of the
  fixed plan's lists; one 4 points better promoted after 29%.
- An equal candidate is promoted somewhat less often (84.0% against 89.0%) and
  later, and 15% of such runs reach the maximum, about 1.9 times the fixed
  size.
- The sample-ratio check repeated at every look raised one false alarm in
  2,000 healthy runs.
- The job needs the request log and events where it runs; log shipping and a
  scheduler manifest are not included.
