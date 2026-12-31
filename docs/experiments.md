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
`ranker_als`; kinds it does not name come from `LATEST` as usual. One
experiment cannot mix the two-tower (`retrieval`/`ranker`) and ALS
(`als`/`ranker_als`) families, and overlapping layers cannot mix them either,
since a user could then receive a ranker on a retriever it was not trained
for. Pinning a retriever loads only that source at the pinned version; a pin
naming only a ranker selects the matching source's `LATEST`, and an invalid
pin fails closed rather than falling back to another family. While the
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
Permanent rejections are remembered until the spec changes; a transient
failure (for example building a variant while a dependency is unavailable) is
retried on the next check, and the controller's loop survives an unexpected
check exception.

**Per request**, the handler hashes the user, serves candidate users from the
candidate pipeline, adds an `X-Arm` header (`ranker-7=candidate`), and logs the
user's arms as `arms` (`{"ranker-7": "candidate"}`) in the request log. The
cache key includes the model version, device, artifact versions, source,
parameters, candidate count and the user's candidate experiments, so the arms
never share cached lists. Shadow trials and probation only see control
requests, so a canary does not distort their baselines. The candidate pipeline
gets the online features' item refresh too, but no drift monitor: its PSI
gauges would overwrite the control's.

**Guardrails.** `ranker_canary_requests_total{experiment, arm, reason}` and
`ranker_canary_latency_seconds{experiment, arm}` split traffic, fallbacks and
pipeline latency by experiment and arm. `CanaryDegraded` warns, per
experiment, when the candidate's share of errors,
deadline misses and skipped ranking is more than 5 points above the control's
over 10 minutes, with at least 100 candidate requests, for 5 minutes. The
releases dashboard shows the running experiments, and requests, degraded share
and p99 by experiment and arm.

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

## Several experiments at once

One canary at a time makes every test wait for the one before it, and a test
of a new ranker and a test of the diversity setting have nothing to do with
each other. The spec therefore holds a list of experiments, in **layers**:

```json
{"experiments": [
  {"name": "r7", "share": 0.15, "layer": "ranking", "versions": {"ranker": "ranker-7"}},
  {"name": "r8", "share": 0.15, "layer": "ranking", "versions": {"ranker": "ranker-8"}},
  {"name": "div", "share": 0.3, "params": {"category_decay": 0.7}}
]}
```

- **Within a layer, experiments exclude each other.** A user's position in the
  layer is SHA-256 of the layer name and the user id. The experiments take
  consecutive ranges of it, and the users in none of them are the layer's
  control, **shared** by every experiment in the layer. Above, `r7` and `r8`
  each get 15% and are both compared with the same 70%: two candidate rankers
  tested at once, for the traffic of one control.
- **Across layers, experiments overlap at random.** Each layer hashes with
  its own name, so `div`'s 30% is spread evenly across the ranking layer's
  arms, and its effect is measured against its own control with the ranking
  arms balanced on both sides.
- **Layers may not change the same thing.** Two layers pinning the same family
  of artifacts (two-tower retrieval and its ranker, or ALS and its ranker,
  since a ranker is bound to its retriever) or setting the same parameter are
  refused when the spec is written; such experiments go in one layer, where
  they exclude each other. Without this rule a user in both would get a
  combination nobody tested, such as a ranker on a retriever it was not
  trained for.
- **Experiments can set serving parameters** as well as pin versions:
  `category_decay` (the [diversity](ranking.md#category-diversity) setting) and
  `retrieval_candidates`. That is what makes overlapping layers useful here,
  since a model and a setting can be tested independently.
- **One pipeline per combination.** The controller builds a pipeline for every
  combination of candidate arms a user can be in, at most one per layer; the
  spec above needs five besides the control (`r7`, `r8`, `div`, `r7+div`,
  `r8+div`). Pipelines built for one spec share loaded artifacts, and a spec
  needing more than 16 pipelines is refused.
- **A spec written by the earlier single-experiment form** is read as one
  experiment in a layer named after it, which hashes exactly as before.

The command line adds, replaces, stops and promotes experiments by name:

```bash
python -m ranker.sync.canary start r7 --share 0.15 --layer ranking --pin ranker=ranker-7
python -m ranker.sync.canary start div --share 0.3 --param category_decay=0.7
python -m ranker.sync.canary promote r7
python -m ranker.sync.canary stop div
```

Promoting `r7` points `LATEST` at its versions and removes it from the spec;
the other experiments keep running. An experiment that sets parameters cannot
be promoted this way, because parameters are deployment settings: `promote`
refuses and names the setting to change (`RANKER_CATEGORY_DECAY=0.7`), and the
promotion job records that as a manual action. The A/B analysis reads each
list's arms from the request log, so it judges each experiment separately; a
plan for an experiment that shares its layer records the control's share
(`plan --control-share 0.7`), which the sample-ratio check and the sample size
use.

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
from the control's recent traffic. It grows with the number of lists each user
contributes, so it should be read over as long a period as the experiment will
run: in the simulations below, the same traffic had a design effect of about
2.1 over a sample with about 4.8 lists per user, and 1.7 over one with 2.4. The number of lists both arms need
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

A zero standard error (for example every list in both arms clicked) is a known
difference, not a missing estimate: its bounds equal the estimate and the plan
still decides at its planned sample size. A plan rejects a negative or
out-of-range candidate or control share before any data is read.

### Sequential plans

A fixed plan wastes time when the answer is obvious: a candidate that is
clearly broken keeps serving its share of users until the planned size, and a
clearly better one waits just as long. Looking early with a fixed plan is not
an option, as measured below. A **sequential plan** (`plan ... --sequential`)
may be judged at any look, as often as wanted.

It replaces the 95% interval with a **confidence sequence**
([`ranker.offline.sequential`](../src/ranker/offline/sequential.py)): bounds
that hold at every look at once, with probability at least 95%. For an
estimate with standard error se, information I = 1/se², Robbins' normal
mixture gives the half-width

    sqrt((I + ρ) · log((I + ρ) / (ρ · α²))) / I

ρ sets where the sequence is tightest. The plan picks it for its maximum
size, where the half-width is 3.04 standard errors against 1.96 for a single
look. That width is the price of looking freely. The plan's maximum is sized
so that an equal candidate's lower bound clears −margin with the planned power
at the maximum: (3.04 + z_power)·se = margin, about 1.9 times the lists of the
fixed plan. The first look waits for a twentieth of the maximum, so the
normal approximation has data to stand on. From there:

- **promote** as soon as the sequence's lower end is above −margin;
- **stop** as soon as its upper end is below 0: the candidate is worse;
- **stop** at the maximum if neither happened;
- **waiting** otherwise, and **invalid** on a sample ratio mismatch, as before.

### The promotion job

`python -m ranker.offline.promote` (`make promote` for a dry run) turns the
decision into an action. It is meant to run on a schedule, every hour say,
wherever the request log and the events are:

```
live-exp: promote (the candidate is not worse by 0.02 or more and better); would promote
live-exp: promote (the candidate is not worse by 0.02 or more and better); promoted
live-exp: refused (experiment 'live-exp' is not running); none
```

1. It reads the running experiments from the bucket (or `--local`) and
   refuses, with exit code 2, if the plan's experiment is not running or its
   share, control's share, parameters or pinned versions differ from what was
   planned. A plan written for one experiment can never promote another.
2. It runs the analysis against the plan.
3. It refuses if the served candidate arm did not run the experiment's pinned
   ranker, if the control arm also served that pinned version, or (for a
   parameter experiment) if candidate and control served different ranker
   versions. It also re-reads the spec before acting and refuses if the
   experiment changed while it was being judged.
4. On `promote` it promotes the experiment, and on `stop` it stops it, both
   only with `--apply`; without it, it says what it would do. An experiment
   that sets parameters is reported as a manual action instead. `waiting` and
   `invalid` change nothing.
5. It appends one JSON line per run to the decision log (`logs/decisions.jsonl`
   by default): the time, the plan's SHA-256, the decision and its reason, the
   difference and the bounds used, and the action.

The output above is from a check on the tagged clicks of the live canary run
below: a sequential plan for a 2-point margin, 3,964 lists, the confidence
sequence [+2.9, +18.6] points, promoted with `--apply`, and refused on the next
run because the canary was gone. A fixed plan judged by the job acts only once
the planned size is reached, so the job is safe to schedule for either kind.

### Running it on a schedule in Kubernetes

The promotion job needs two things that, in Kubernetes, live in other pods:
every replica's request log and the events. The component in
`deploy/k8s/promotion` brings both to the bucket the artifacts already use and
runs the job hourly ([ADR 0032](adr/0032-scheduled-promotion.md)):

```
API pod:       recommend records -> segment files (emptyDir) -> ship sidecar -> logs/serve/
ingester pod:  topic -> offline store (volume) -> ship sidecar -> logs/events/
CronJob:       pull logs/serve/ and logs/events/ -> promote --apply --log-to-bucket
```

- **Request-log segments.** With `RANKER_SERVE_LOG_DIR` set, the API's logging
  thread also writes each `recommend` record, the same JSON line it prints to
  stdout, to `<pod>-<start>-<n>.jsonl.part`. A segment is finished, renamed to
  `.jsonl`, after 5 minutes or 64 MiB when the next record arrives, and at
  shutdown: the app's lifespan finishes it, because uvicorn exits on SIGTERM
  by raising the signal again, which skips `atexit`. A segment left open by a
  killed process is finished when the next process starts in that directory.
- **Shipping.** `python -m ranker.sync.ship push` uploads finished files that
  are not yet in the bucket every 30 seconds, keyed by their path, and makes a
  last pass on SIGTERM. Both shippers are native sidecars (init containers
  with `restartPolicy: Always`, Kubernetes 1.29 or later), which Kubernetes
  stops only after the main container has exited, so the API's last segment
  exists before the final pass. The API's shipper gzips each segment as it
  uploads it (`--gzip`, key `….jsonl.gz`) and deletes what it has shipped;
  the job reads `.jsonl` and `.jsonl.gz` alike. The ingester's shipper keeps
  its files, which are the ingester's own copy, and does not gzip them:
  Parquet is already compressed. A failed upload is kept and retried, and
  `ShippingFailing` warns when a stream has not shipped everything for 15
  minutes.
- **Expiry.** `python -m ranker.sync.lifecycle` sets a lifecycle rule per
  prefix on the bucket, replacing the rules it wrote before and keeping any
  other rule. `make expire-logs` expires request logs after 90 days, three
  times the job's 30-day pull. Event files are the offline store's copy that
  training and snapshots read, at 13.3 bytes per event, so they do not expire
  by default; `--expire logs/events/=DAYS` adds a rule. Decision records do
  not expire either: they are the audit trail of what the job did, under 500
  bytes a run.
- **The CronJob.** Init containers pull the last 30 days of both prefixes
  (`ship pull`, by upload time) into an `emptyDir`. The job then runs with
  `--apply`, and `--log-to-bucket` stores each decision record as
  `logs/decisions/<experiment>/<time>.json`, because the pod's own log file
  disappears with it. `concurrencyPolicy: Forbid` keeps two runs from acting
  at once, and a refused run fails its Job. The CronJob is created suspended,
  because it has no plan until one is written for an experiment; the plan is
  a ConfigMap. `--serve-log` now accepts a directory, meaning every `.jsonl`
  file under it.

**Checked end to end.** I ran the pipeline locally with moto as S3: the
artifacts and a parameter experiment (`category_decay=0.8`, 20% share) in the
bucket, two API replicas with 15-second segments, each with its own shipper,
and 20 requests per second to each for 120 seconds. I stopped the replicas,
then the shippers, as Kubernetes would. The client simulator turned the
stdout logs into 51,476 events with the candidate's clicks planted 30% higher,
the ingester wrote them to Parquet, and a shipper uploaded the 11 event files.
The CronJob's steps then pulled both prefixes and ran the job.

- **No record was lost or doubled.** The replicas printed 4,900 `recommend`
  records to stdout; the 16 shipped segments held the same 4,900 request ids,
  none twice. Each replica's open segment was finished at shutdown and
  shipped by the final pass, and nothing was left on disk.
- **The decision is the one from local files.** The job judged the pulled
  data exactly as it judged the stdout logs and the local offline store: the
  same record apart from its time (a sequential plan with a 10-point margin,
  4,900 lists, a difference of +9.6 points, sequence [+4.4, +14.9], promote,
  sample-ratio p 0.63). The record was in the bucket.
- **Cost.** Writing a segment line takes 10.3 µs on the logging thread, off
  the request path; at the 330 requests per second one worker handles, that
  is 0.3% of a core. A line is about 725 bytes, 66 gzipped, so a replica at
  200 requests per second ships about 47 MB an hour instead of 520. Event
  files were 13.3 bytes per event. Latency during the run was 6.4 ms at p99 for 20 requests per
  second per replica on a two-core machine.

**Compressing the request log.** I gzipped the 16 segments of that run (3.6
MB, 4,900 records) at three levels, each segment on its own as the shipper
does:

| gzip level | Smaller by | Bytes per record | Speed |
|---:|---:|---:|---:|
| 1 | 8.4× | 87.5 | 489 MB/s |
| 6 | 11.2× | 66.0 | 236 MB/s |
| 9 | 10.8× | 68.5 | 123 MB/s |

Level 6 compresses best here and twice as fast as 9, so the shipper uses it;
at 200 requests per second a replica produces 145 KB of log a second, which
level 6 compresses in under a millisecond. Records repeat most field names
and many item ids, which is why the ratio is high. The gzip header's time is
set to zero, so the same segment always uploads the same bytes. I then reran
the whole local check with `--gzip`: the 16 uploaded segments were 321 KB
against 3.6 MB, all 4,900 records arrived once each, and the job's decision
from the pulled files again equalled its decision from the local files,
field for field apart from the time.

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
  assumed, so the design effect of that sample was about 2.1, not 2.6. The
  plan's guess was conservative; a design effect read from real traffic over
  the experiment's length makes it close to exact.
- **False promotion** of a candidate worse by exactly the margin was 0.5%,
  under the 2.5% a one-sided test at this level allows, for the same reason.
- **Peeking** multiplied it by 18. Looking ten times and acting on the first
  good look promoted that worse candidate in 9.0% of runs. That is why a fixed
  plan's decision is only valid at the planned size, and the CLI says
  `waiting` until then. A [sequential plan](#sequential-plans) is the way to
  look early.
- **The sample-ratio check is coarse at this size.** Losing 5% of candidate
  users (a client that drops a segment's logs) was never flagged in 200 runs,
  and losing 10% was flagged in 10% of them. With about 750 candidate users it
  catches gross failures, such as a wrong share or an arm that is not logged,
  not subtle ones.
- **Cost.** An analysis of 231,269 events (about 22,500 lists) took 0.37 to 0.50 s.

### Sequential against fixed plans

The same kind of simulated traffic, 2,000 runs per row, with the true design
effect at the planned size about 1.7 against the 2.1 both plans were sized
for. Both plans targeted a 4-point margin at power 0.8 and a 20% share: the
fixed plan needs 14,549 lists; the sequential plan looks 20 times, evenly
from 1,393 lists to its maximum of 27,859. Each row is a true difference in
list click rate from a control at 34.5%.

| Truth | Fixed plan | Sequential plan | Lists to the sequential decision (median) |
|---|---|---|---:|
| Equal | promote 89.0% | promote 84.0%, stop as worse 0.9%, stop at maximum 15.2% | 11,143 |
| Better by 4 points | promote 100% | promote 99.95% (one run invalid) | 4,178 |
| Worse by 4 points (the margin) | promote 3.05%; 8.95% when peeked at | promote 0.6%, stop as worse 86.6%, stop at maximum 12.8% | 11,143 |
| Worse by 8 points | stop 100% | stop as worse 100% | 2,785 |

- **Looking early is safe.** At 20 looks, the sequential plan promoted a
  candidate worse by the margin in 0.6% of runs, against 3.05% for the fixed
  plan at its single look and 8.95% for the fixed plan looked at the same way.
- **Clear answers come early.** A candidate 8 points worse was stopped after a
  median of 2,785 lists, 19% of the fixed plan's size; one 4 points better was
  promoted after 4,178, 29%.
- **Close calls cost more.** An equal candidate was promoted less often
  (84.0% against 89.0%), and when it was, the decision came after a median of
  11,143 lists, 77% of the fixed size; 15.2% ran to the maximum of 1.9 times
  the fixed size and were stopped. That is the price of the wider bounds.
- **Repeated sample-ratio checks can false-alarm.** Checked at every look,
  the p < 0.001 test flagged one healthy run in 2,000.

The decision code here is the module's own (`ratio`, `bounds`, `decide`,
`srm_p_value`), fed per-user counts computed with NumPy instead of the DuckDB
attribution, which the tests and the live run cover. Each simulated run, with
its fixed, peeked and up to 20 sequential decisions, took about 12 ms.

### Three experiments in two layers

I ran two API replicas over one local artifact directory with the spec above,
pinning copies of the RetailRocket ranker as `ranker-live-2` (`r7`) and
`ranker-live-3` (`r8`) against `ranker-live-1` on `LATEST`, and set
`div` to a category decay of 0.7. A load generator sent 40 requests per second
for 150 s to random replicas, for 2,000 RetailRocket users.

- **Every request was served by the variant the hash gave.** All 6,000
  returned 200, and for every one the served model version and the `X-Arm`
  header matched what `Experiments.assign` computes offline; 1,199 users were
  served by both replicas.
- **The mix matched the shares.** Requests fell 49.2% in no candidate arm,
  20.3% in `div` only, 10.6% in `r8` only, 10.6% in `r7` only, 4.7% in `r7` and
  `div`, and 4.6% in `r8` and `div`, against 49%, 21%, 10.5%, 10.5%, 4.5% and
  4.5% for independent layers.
- **Cost.** The five candidate pipelines added 43 MB to the replica (196 MB to
  239 MB resident). Assigning a user to the two layers takes 2.5 µs, against
  0.65 µs for the single hash of one experiment.

I then simulated clicks, every one tagged with its list, with planted click
rates of 0.10, 0.12 and 0.13 for the three ranker versions and a factor of
1.15 for users in `div`'s candidate arm (`simulate_outcomes.py --arm-effect`),
and analysed each experiment against its own plan:

| Experiment | Control | Candidate | Difference | Planted |
|---|---|---|---|---:|
| `r7` (shares control with `r8`) | 37.6% [36.2, 39.0] | 45.8% [42.5, 49.2] | +8.2 [4.6, 11.8] | +6.0 |
| `r8` (shares control with `r7`) | 37.6% [36.2, 39.0] | 45.3% [42.0, 48.6] | +7.7 [4.1, 11.3] | +8.7 |
| `div` (other layer) | 39.5% [38.0, 40.9] | 41.4% [39.0, 43.7] | +1.9 [−0.8, 4.7] | +4.6 |

Each interval contains its planted difference, `div`'s only just; the sample
ratio checks passed (p = 0.66, 0.30 and 0.62).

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
- **Group-sequential designs (alpha spending, O'Brien-Fleming bounds).**
  Narrower bounds than a confidence sequence, but they assume the number and
  timing of looks, or their information fractions, are fixed in advance. The
  promotion job runs on a clock while traffic varies, so the information at
  each look is not known beforehand; a confidence sequence holds for any
  number of looks at any times.
- **Always promoting at the first good look of a fixed plan.** Measured
  above: it about triples the rate of promoting a worse candidate.
- **Every experiment overlapping every other.** Simplest, but two rankers
  tested at once would then meet in the same users, who would get a
  combination neither test measured.
- **Every experiment excluding every other.** Safe, but each new experiment
  takes users from the rest, and a model test and a settings test that could
  run on the same users would need twice the traffic.
- **Ramping the share during an experiment.** Moving from 1% to 10% mid-way
  changes who is in each arm over time and breaks the sample-ratio check.
  A new share is a new experiment.

## Limitations

- **Parameters are not promoted through the bucket.** A winning parameter has
  to be set in the deployment by hand.
- **Each combination of candidate arms is a pipeline.** Memory grows with the
  number of combinations; 16 is the cap. Artifacts are shared across one
  spec's variants but not with the control pipeline.
- **Every run pulls 30 days.** The CronJob downloads both prefixes again on
  each run, so an experiment longer than that needs a larger
  `--max-age-days`, and a busy service a narrower pull. Lifecycle expiry
  must stay longer than the pull, or the job judges with data missing.
- **Ages are upload times.** `--max-age-days` filters by when a file reached
  the bucket, not by the events in it.
- **A sequential plan's maximum is about twice a fixed plan's size.** It
  pays off when the true difference is large, and costs time when it is close
  to the margin.
- **Promotion moves only the pinned kinds.** A canary that pins a ranker built
  on a new retriever must pin that retriever too, or the ranker is refused
  (its retrieval version would not match) and the canary is stopped.
- **The drift monitor does not cover the candidate arm.**
- **The sample-ratio check counts users seen in the request log.** A user
  whose every list was lost is invisible to it, which is part of why small
  losses are not caught.
