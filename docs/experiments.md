# Canaries and A/B tests

Hot reload, shadow trials and probation decide whether a new model is safe to
serve: it loads, it answers, it is fast enough, and it ranks broadly like the
model it replaces. None of them can say whether users like it more. The
[outcome monitoring](monitoring.md#outcomes) I built for that showed why a
before-and-after comparison cannot either: in a live run, a planted change of
+8.5 points in click rate measured +30.0, because the two versions served at
different times and attribution moved clicks from one to the other.

The fix is the standard one: serve both versions **at the same time** to
**randomly assigned** users, decide in advance what will count as success and
how much data that needs, and judge the result once. This guide covers the
three parts: serving a canary on every replica, moving it through object
storage, and the analysis.

## Serving a canary

A canary is a small JSON file next to the artifacts:

```json
{"name": "ranker-7", "share": 0.1, "versions": {"ranker": "ranker-7"}}
```

`versions` pins candidate versions of any of `retrieval`, `als`, `ranker` and
`ranker_als`; kinds it does not name come from `LATEST` as usual. While the
file exists, a user is in the **candidate** arm if

    SHA-256("<name>:<user_id>")[first 8 bytes] / 2^64 < share

and in the **control** arm otherwise ([`ranker.common.canary`](../src/ranker/common/canary.py)).
The assignment needs nothing but the experiment name and the user id, so:

- **Every replica agrees** without sharing state or talking to each other.
- **A user stays in one arm** for the whole experiment, on any replica.
- **The analysis can recompute it** from the log, and the tests pin a known
  value so a change to the hash cannot slip in.
- **A new experiment reshuffles users**: with two 20% experiments, 3.9% of
  20,000 users were candidates in both, where independence predicts 4%.

**On the server**, `CanaryController` ([`ranker.serving.canary`](../src/ranker/serving/canary.py))
reads the spec at start-up and then at every hot-reload interval
(`RANKER_CANARY_PATH`, by default `artifacts/canary.json`). A changed spec is
acted on once it has held for one whole interval, like a publish. The candidate
pipeline is built with the pinned versions in a worker thread and must pass the
same checks as a reload candidate: no component the control serves may be
missing, it must pass the smoke test, and it must differ from the control.
A malformed spec, a missing version or a failed check stops the canary, so
every user goes back to the control pipeline; the reason is in `/v1/model`
under `canary.last_error` and in `ranker_canary_changes_total{result}`.

**Per request**, the handler hashes the user, serves candidate users from the
candidate pipeline, adds an `X-Arm` header, and logs `experiment` and `arm` in
the request log. The cache key already includes the model version, so the arms
never share cached lists. Shadow trials and probation only see control
requests, so a canary does not distort their baselines. The candidate pipeline
gets the online features' item refresh too, but no drift monitor: its PSI
gauges would overwrite the control's.

**Guardrails.** `ranker_canary_requests_total{arm, reason}` and
`ranker_canary_latency_seconds{arm}` split traffic, fallbacks and pipeline
latency by arm. `CanaryDegraded` warns when the candidate's share of errors,
deadline misses and skipped ranking is more than 5 points above the control's
over 10 minutes, with at least 100 candidate requests, for 5 minutes. The
releases dashboard shows the running canary, requests, degraded share and p99
by arm.

### Promotion without a gap

Promoting means pointing each pinned kind's `LATEST` at its candidate version
and removing the spec. Each replica then does two things on its own schedule:
hot reload swaps the control pipeline to the candidate's versions, and the
canary controller sees the spec gone. My first live run showed the race: one
replica stopped its canary 46 ms before its control swap finished. For those
46 ms, candidate users were back on the old model. Nobody happened to request
in that window, but at production rates someone would.

So a removed spec whose versions are already what `LATEST` names is treated as
a promotion in progress. The canary keeps serving until the control pipeline
serves those versions, for at most 10 checks. The second live run then showed
the opposite gap: in the two seconds between the control swap and the canary
stopping, 62 control-arm requests were served by the new model and logged as
"control", which would contaminate the analysis. Now a request gets no arm
once the control pipeline serves the candidate's model. In the final run, no
candidate user got the old model after the promote command, and every
request logged with an arm was served by that arm's version.

## Across replicas: the spec in object storage

With artifacts in object storage ([Serving](serving.md#where-artifacts-come-from)),
the operator works on the bucket and every pod's sidecar mirrors it:

```bash
python -m ranker.sync.publish ranker artifacts/ranker --version ranker-7 --stage
python -m ranker.sync.canary start ranker-7 --share 0.1 --pin ranker=ranker-7
python -m ranker.sync.canary status
python -m ranker.sync.canary promote      # or: stop
```

`--stage` uploads a version without moving the bucket's `LATEST`. `start`
refuses a spec that pins a version the bucket does not have. The puller fetches
`canary.json` after the artifact kinds, assembles each pinned version (without
touching `LATEST`) and only then writes the spec, so a server never reads a
spec naming a version it does not have. A spec removed from the bucket is
removed locally. Pinned versions are never pruned. `--local` does the same on
the local artifact roots, for one server or a shared volume.

## The analysis

`python -m ranker.offline.abtest` ([source](../src/ranker/offline/abtest.py))
has two commands.

**`plan`** is run before the canary starts. It sizes the experiment and writes
a plan file:

```bash
python -m ranker.offline.abtest plan ranker-7 --share 0.1 --baseline 0.35 \
    --margin 0.01 --deff 2.1 --out plans/ranker-7.json
```

The primary metric is the list click rate (or list conversion). The margin is
the largest drop I am willing to accept. The design effect is how much one
user's repeated lists inflate the variance over independent lists; every rate
in the outcome report now carries it as `design_effect`, so it can be read
from the control's recent traffic. The number of lists both arms need
together is

    N = (z_0.975 + z_power)^2 · p(1 − p) · deff · (1/s + 1/(1 − s)) / margin^2

For the plan above (10% share, 35% baseline, a 1-point margin, a design effect
of 2.1, power 0.8) that is 416,645 lists. A small share and a tight margin are
expensive: the same margin at a 50% share needs 149,993.

**`analyse`** (`make abtest PLAN=... SERVE_LOG=...`) runs once the plan's lists
are in:

```
plan plans/ranker-7.json sha256 025717fbdc82
control       1382 users     1382 lists  37.12% [34.57, 39.67]
candidate      330 users      330 lists  47.27% [41.88, 52.67]
candidate - control: 10.15% [4.19, 16.12]
sample ratio p = 0.454
decision: promote (the candidate is not worse by 0.02 or more and better)
```

It takes the experiment's lists from the request log, attributes outcomes
exactly as the outcome report does, and leaves out lists whose window is still
open. It prints the plan's SHA-256, so a plan edited after the data came in
shows. Users in the two arms are disjoint, so the interval of the difference
treats them as independent. That was only conservative in the before/after
comparison, where the same users appeared on both sides; here it is right. The
decision follows the plan:

1. **`invalid`** if the users per arm do not fit the planned share (a
   chi-squared sample-ratio test, p < 0.001). That points at a bug in
   assignment, logging or the client, and no rate is trustworthy.
2. **`waiting`** until the arms together have the planned number of lists.
3. **`promote`** if the lower end of the 95% interval of candidate − control
   is above −margin. The candidate may not be better, but it is not worse by
   the margin. "and better" is added when the whole interval is above 0.
4. **`stop`** otherwise.

## Measured

### The decision rule on simulated traffic

I simulated experiments with known rates through `abtest.analyse` itself. Each
had 3,753 users with gamma-distributed click propensities (shape 2) and a
geometric number of lists (mean 6) over two weeks, assigned by the real hash
at a 20% share. Each list had 10 items, clicked with the arm's rate over
log2(position + 1). The plan was for a control rate of 34.5%, a 4-point margin,
power 0.8 and a design effect of 2.6, which gave 18,013 lists. Each run was
analysed at its 18,013th list.

| Truth | Runs | Promote | Stop | Other |
|---|---:|---:|---:|---|
| Same rate in both arms (A/A) | 400 | 89.8% | 10.2% | interval covered 0 in 95.3%; "better" in 3.3% |
| Candidate worse by exactly the margin (34.5% → 30.5%) | 200 | 0.5% | 99.5% | |
| Same, looking at every 10% of the plan and promoting at the first "promote" | 200 | 9.0% | | |

- **Power.** It came out at 90%, not the planned 80%. The difference had a
  standard deviation of 1.28 points across runs, against the 1.43 the plan
  assumed, so the true design effect of this traffic was about 2.1, not 2.6.
  The plan's guess was conservative; a design effect read from real traffic
  makes it exact.
- **False promotion** of a candidate worse by exactly the margin was 0.5%,
  under the 2.5% a one-sided test at this level allows, for the same reason.
- **Peeking** multiplied it by 18. Looking ten times and acting on the first
  good look promoted that worse candidate in 9.0% of runs. That is why the
  decision is only valid at the planned size, and the CLI says `waiting` until
  then.
- **The sample-ratio check is coarse at this size.** Losing 5% of candidate
  users (a client that drops a segment's logs) was never flagged in 200 runs,
  and losing 10% was flagged in 10% of them. With about 750 candidate users it
  catches gross failures, such as a wrong share or an arm that is not logged,
  not subtle ones.
- **Cost.** An analysis of 231,269 events (about 22,500 lists) took 0.37 to 0.50 s.

### Two replicas, live, through object storage

I ran two API replicas with separate artifact directories, each with its own
puller (every 2 s) syncing from a local S3. Both served the RetailRocket models,
with a 1-second reload interval. A load generator sent 40 requests per second
for 180 s, each to a random replica, for 2,000 RetailRocket users. At 40 s it ran
`canary start live-exp --share 0.2 --pin ranker=ranker-live-2`, and at 140 s
`canary promote`. Prometheus scraped both replicas with the alert rules loaded.

- **All 7,200 requests returned 200.**
- **Both replicas started the canary 94 ms apart.** Each served its first
  candidate request 4.1 s after the command: up to 2 s for the pull, then two
  controller checks a second apart, one to see the spec and one to confirm it
  had settled.
- **Assignment agreed across replicas.** 798 users were served by both
  replicas during the canary, and none was given different arms; every `X-Arm`
  header matched the hash. 330 of 1,712 users (19.3%) were candidates, for a
  20% share.
- **Promotion was clean.** Each replica swapped its control to
  `ranker-live-2`, and stopped the canary 1.1 s and 1.9 s later. No candidate
  user was served the old model after the promote command.
- **The dashboard's canary panels returned data** (31.8 control and 8.1
  candidate requests per second; p99 of 5.0 ms in both arms), and
  `CanaryDegraded` stayed quiet.

I then played the client with
[`scripts/simulate_outcomes.py`](../scripts/simulate_outcomes.py), planting
click rates of 0.10 (`ranker-live-1`) and 0.13 (`ranker-live-2`) at position 1.
On the experiment's lists that meant 37.3% and 45.8% expected list click rates,
a difference of +8.5 points:

| Comparison | Control | Candidate | Difference |
|---|---|---|---|
| Before and after, all lists by version | 18.4% | 47.3% | +28.9 [26.8, 31.1] |
| A/B, all experiment lists | 22.9% [21.6, 24.3] | 24.5% [21.8, 27.3] | +1.6 [−1.5, 4.7] |
| A/B, each user's first list | 37.1% [34.6, 39.7] | 47.3% [41.9, 52.7] | +10.2 [4.2, 16.1] |
| A/B, all experiment lists, every click tagged with its list | 36.4% [34.7, 38.1] | 47.2% [43.9, 50.5] | +10.8 [7.0, 14.5] |

The randomized comparison removes the before-and-after bias, but last-touch
attribution still matters. Each user was served about every 50 seconds, and a
simulated click 2 to 300 seconds after a list was often credited to a later
list. That deflates both arms alike and shrinks the difference towards zero
(+1.6 where +8.5 was planted) instead of inflating it. With one list per user
it recovered the planted difference within its interval. In this setting a
canary errs toward "no difference", which with a non-inferiority rule still
gives the right decision. With every click tagged with its list's
`request_id` ([attribution by list](monitoring.md#tagging-clicks-with-their-list)),
the same lists gave both arms' planted rates within their intervals and a
difference of +10.8 [7.0, 14.5], with no need to throw lists away. With half
the clicks tagged the difference was +8.7 [5.1, 12.3], but both arms were
still diluted (31.3% and 40.0%). The tagged runs are new draws of the
simulated clicks over the same served lists.

### Method

- The simulations generated each run's events as Parquet with NumPy and called
  `ranker.offline.abtest.analyse` on them. True rates came from 1 million
  propensity draws; the worse candidate's per-position rate was found by
  bisection so that its list click rate was exactly 4 points lower.
- The live run used moto as the S3 server and Prometheus 3.5, with
  `RANKER_SYNC_INTERVAL_S=2`, `RANKER_RELOAD_INTERVAL_S=1`, no shadow trial,
  no probation and the result cache off. Timings come from the replicas' and
  pullers' log lines and the load generator's clock.

## Alternatives I rejected

- **Assignment by a coordinator or a shared store.** Consistent, but it puts a
  network call or shared state on every request. A hash of the experiment and
  the user is free and needs no coordination.
- **Routing at the load balancer.** Header- or cookie-based routing to a
  canary deployment works for stateless services, but it needs sticky user
  routing in the ingress, and it splits traffic by request rather than by
  user unless the ingress hashes the user id. Splitting inside the service
  also keeps the cache, the logs and the metrics in one place.
- **A canary as a separate deployment.** It isolates crashes better, but this
  service's failure modes are already contained by checks before swap and by
  fallbacks, and a second deployment doubles the pods for a 10% arm.
- **A spec in the configuration (environment variables).** Starting or
  stopping a canary would need a rolling restart, and replicas would disagree
  for the length of the rollout.
- **Sequential tests (always-valid intervals, alpha spending).** They make
  peeking safe, which the measurement shows is worth having. A fixed horizon
  is simpler to get right and to explain, so I started there; a sequential
  rule is in [Not built yet](DESIGN.md#10-not-built-yet).
- **Ramping the share during an experiment.** Moving from 1% to 10% mid-way
  changes who is in each arm over time and breaks the sample-ratio check.
  A new share is a new experiment.

## Limitations

- **One canary at a time.** The spec has one name and one share; there is no
  layering of concurrent experiments.
- **The decision is advisory.** An operator runs `analyse` and then `promote`
  or `stop`; nothing promotes automatically.
- **Promotion moves only the pinned kinds.** A canary that pins a ranker built
  on a new retriever must pin that retriever too, or the ranker is refused
  (its retrieval version would not match) and the canary is stopped.
- **The drift monitor does not cover the candidate arm.**
- **The sample-ratio check counts users seen in the request log.** A user
  whose every list was lost is invisible to it, which is part of why small
  losses are not caught.
