# Real-Time Ranking & Personalization Service

**Design and build plan — v0.1**

> A production-shaped recommender: two-tower retrieval, gradient-boosted ranking,
> a point-in-time-correct feature store, and the operational machinery that makes
> it safe to run on live traffic.

---

## 0. How to read this document

This is a design document, not a tutorial. It is written to be defended: every
non-obvious choice has a rationale, a rejected alternative, and a measurable
acceptance criterion. Sections 1–4 are the *what and why*; 5–11 are the
*engineering*; 12–20 are the *operational and delivery* reality.

If you only read one section, read **§7.3 (point-in-time correctness)** and
**§12 (failure modes)**. Those two separate a real system from a notebook.

---

## 1. Problem framing

### 1.1 What we are building

A service that, given a user and a request context, returns a ranked list of
items in under 50 ms at the 99th percentile, and improves that ranking over time
from logged feedback.

```
request ──► retrieve 100 candidates ──► rank 10 ──► respond
                ▲                         ▲
          user/item vectors         ~40 features
```

### 1.2 What we are explicitly *not* building

- Not an LLM wrapper. The hot path is deterministic, cheap, and measurable.
- Not a "recommendation model." A model is ~15% of this project. The other 85%
  is data contracts, feature correctness, serving, rollout, and monitoring.
- Not a research project. We optimize for *defensible engineering* over SOTA.

### 1.3 Why this project, specifically

| Signal it demonstrates | How |
|---|---|
| Distributed-systems judgment | Latency budgets, fallback ladders, caching, backpressure |
| ML depth | Retrieval/ranking decomposition, negative sampling, calibration |
| Data engineering | Event schemas, streaming features, point-in-time joins |
| MLOps maturity | Registry, promotion gates, shadow/canary, drift alerts |
| Product sense | Offline↔online metric alignment, guardrails, A/B power |

The same architecture powers feeds, search ranking, "related items," ad ranking,
and notification targeting. It is the highest-transferability ML system you can
build as a portfolio piece.

### 1.4 Definition of success

Not "it works." Success is a set of measured statements:

- `p99 = 38 ms` at `2,000 RPS` on 4 vCPU, with a documented latency budget.
- `+11% NDCG@10` over the popularity baseline on a held-out future week.
- `+2.3% CTR` in a canary at 95% confidence, with no guardrail regression.
- A drift event was detected and a model rolled back automatically in 90 s.
- A new engineer can reproduce training metrics from a commit hash.

---

## 2. Domain model

Precision here prevents months of schema confusion.

| Entity | Definition | Key fields |
|---|---|---|
| `user` | An actor | `user_id`, `created_at`, attributes |
| `item` | A thing that can be recommended | `item_id`, `created_at`, category, price |
| `impression` | An item was *shown* to a user | `request_id`, `user_id`, `item_id`, `position`, `surface`, `ts` |
| `interaction` | A user *did something* with an item | `user_id`, `item_id`, `type`, `ts` |
| `request` | One API call | `request_id`, `user_id`, `context`, `model_version` |
| `feature` | A named, versioned, timestamped value | `name`, `entity_id`, `value`, `event_ts`, `computed_at` |
| `label` | The target we train on | derived from interactions + impressions |
| `candidate` | An item proposed by retrieval | `item_id`, `score`, `source` |

**Critical distinction:** an impression is not a negative. A shown-but-not-clicked
item is a *weak* negative, biased by position. Treating it as a hard negative is
the single most common cause of a ranker that looks great offline and loses
money online.

---

## 3. System overview

### 3.1 Architecture

```
                 ┌──────────────────────────────────────────────┐
   clients ─────►│  API gateway  (auth, rate limit, request id) │
                 └───────────────────┬──────────────────────────┘
                                     ▼
                 ┌──────────────────────────────────────────────┐
                 │  Ranking service                             │
                 │  ┌──────────┐  ┌───────────┐  ┌──────────┐  │
                 │  │ features │─►│ retrieval │─►│  ranker  │  │
                 │  └────┬─────┘  └─────┬─────┘  └────┬─────┘  │
                 └───────┼──────────────┼─────────────┼────────┘
                         ▼              ▼             ▼
                  ┌────────────┐  ┌───────────┐  ┌────────────┐
                  │ Redis      │  │ ANN index │  │ model file │
                  │ (online    │  │ (HNSW /   │  │ (ONNX /    │
                  │  features) │  │  FAISS)   │  │  LightGBM) │
                  └─────▲──────┘  └─────▲─────┘  └─────▲──────┘
                        │               │              │
                  ┌─────┴───────────────┴──────────────┴──────┐
                  │  feature + model materialization jobs     │
                  └─────▲────────────────────────────▲────────┘
                        │                            │
   events ──► Kafka ────┘                     model registry
     │                                          (MLflow)
     └──► data lake (Parquet/Iceberg) ──► training pipeline
                                              │
                                              └──► evaluation gates
```

### 3.2 Request lifecycle (and its latency budget)

| Step | p99 budget | Notes |
|---|---:|---|
| Gateway, auth, rate limit | 2 ms | Keep off the hot path where possible |
| Feature fetch (parallel) | 8 ms | User, item stats, context; single round trip via pipelining |
| Candidate retrieval (ANN) | 12 ms | Top-100 from HNSW over ~100k items |
| Ranking (100 → 10) | 8 ms | LightGBM, ~300 trees |
| Post-processing (diversity, filters) | 4 ms | MMR or category caps |
| Serialization + network | 2 ms | |
| **Headroom** | **14 ms** | Absorbs GC, tail latency, retries |
| **Total** | **50 ms** | |

The headroom line is not optional. Systems that budget to 100% of their SLO
fail on the first GC pause.

### 3.3 Data lifecycle

1. **Capture** — impressions and interactions emitted with `request_id` and
   `model_version`.
2. **Stream** — Kafka topics, schema-validated at the edge.
3. **Materialize** — streaming job updates online features (Redis); batch job
   writes the offline store (Parquet).
4. **Train** — offline store + time-based splits → candidate model.
5. **Gate** — offline metrics + parity tests + load test must pass.
6. **Serve** — shadow → canary → full.
7. **Observe** — drift, freshness, calibration, business metrics.
8. **Feedback** — logs join predictions to outcomes, closing the loop.

The loop is the product. A recommender without a feedback loop is a static list.

---

## 4. Requirements

### 4.1 Functional

| ID | Requirement | Acceptance criterion |
|---|---|---|
| F1 | Ingest impression/interaction events | At-least-once, schema-versioned, replayable from offset |
| F2 | Point-in-time feature computation | Leakage test passes: no feature timestamp > prediction timestamp |
| F3 | Two-stage retrieval + ranking | Top-100 retrieved, top-10 returned with scores |
| F4 | Reproducible training | Same `git sha` + data snapshot → metrics within ±0.1% |
| F5 | Serving API | `POST /v1/recommend` meets contract in §8.1 |
| F6 | Cold start | Unknown user → contextual/popularity; unknown item → content path |
| F7 | Feedback logging | 100% of responses logged with model version + feature hash |
| F8 | Safe rollout | Shadow, canary, and rollback in < 60 s |
| F9 | Monitoring | Drift, freshness, calibration, coverage dashboards |
| F10 | Degradation | If Redis is down, serve popularity within SLO |

### 4.2 Non-functional

| Attribute | Target | Rationale |
|---|---|---|
| Latency | p99 < 50 ms, p50 < 15 ms | Below the threshold where ranking visibly hurts UX |
| Throughput | 2,000 RPS sustained, 3× burst | Realistic single-region service |
| Availability | 99.9% monthly | ~43 min downtime budget |
| Freshness | User features ≤ 5 min; item ≤ 1 h | Balance of cost and relevance |
| Consistency | Online features match offline within 1e-6 | Parity is a hard gate |
| Cost | < $0.40 per 1k requests | Forces caching and CPU inference |
| Determinism | Same input + version → same output | Debuggability and fair A/B |
| Recovery | Rollback < 60 s; RTO 15 min | Incident containment |

### 4.3 Constraints and assumptions

- Single region, single tenant. Multi-region is a phase-2 concern.
- No GPU in v1. LightGBM on CPU is competitive for tabular ranking and keeps
  unit economics sane.
- Traffic is assumed to have a long tail: caching hot users is worthwhile.
- We control the client, so we can log `position` and `request_id` reliably.
  (If we didn't, position bias correction would be much harder.)

---

## 5. Data design

### 5.1 Event schema (versioned)

```json
{
  "schema_version": 2,
  "event_id": "evt_01J...",
  "event_type": "impression",
  "request_id": "req_01J...",
  "user_id": "u_8812",
  "item_id": "i_441",
  "position": 3,
  "surface": "home_feed",
  "model_version": "ranker-2026.05.3",
  "context": { "device": "mobile", "locale": "en-US" },
  "ts": "2026-05-04T10:14:03.221Z"
}
```

Rules:

- **`request_id` is mandatory** on impressions. Without it you cannot join
  predictions to outcomes, and without that join you cannot debug anything.
- **`schema_version` is mandatory.** Consumers must handle `n` and `n-1`.
- **`model_version` is mandatory.** It enables per-model attribution and
  counterfactual analysis.
- Events are immutable. Corrections are new events, not updates.

### 5.2 Labels

The label is the hard part. Three decisions:

**a) What counts as positive?** Start with click (fast, noisy), then add
add-to-cart and purchase as weighted or multi-task targets. Purchases are sparse
and delayed.

**b) Label window.** A purchase may arrive 24 h after the impression. If you
train on "all purchases known today," recent impressions are systematically
under-labeled. Solutions:

- Only train on impressions older than the label window (maturity cutoff).
- Or use a survival/delayed-feedback model.
- Track **label maturity** as a monitored metric: `% of impressions older than
  window that have a resolved outcome`.

**c) Negative sampling.** For retrieval training, sample negatives:

- In-batch negatives (cheap, strong).
- Hard negatives from the ANN index (items close but not interacted with).
- Avoid treating all non-clicks as negatives equally.

### 5.3 Position bias

An item shown at position 1 gets clicked more *because* it was at position 1.
Two mitigations:

1. **Feature:** include `position` at training time, but **never at serving
   time** (it's unknown). This is a form of privileged information and must be
   handled carefully — often it's cleaner to exclude it and correct instead.
2. **Inverse propensity weighting (IPW):** weight each sample by `1/P(shown at
   position p)`, estimated from a randomization bucket. This is the defensible
   approach and a strong interview talking point.

### 5.4 Splitting

**Time-based only.**

```
|<----------- train (weeks 1–8) ----------->|<-- val (wk 9) -->|<-- test (wk 10) -->|
                                                                     ▲
                                                            "future" holdout
```

Random splits leak: a user's future behavior appears in training and inflates
offline metrics by 20–40% in typical setups. Use `train < val < test` in time,
and additionally hold out a set of users entirely to test cold start.

### 5.5 Dataset options

| Dataset | Size | Impressions? | Best for |
|---|---|---|---|
| MovieLens-25M | 25M ratings | No | Fast start, clean; must synthesize impressions |
| RetailRocket | 2.7M events | Yes | Realistic e-commerce, has negatives |
| OTTO | 12M sessions | Yes | Session-based, strong for retrieval |
| Yoochoose | 33M events | Yes | Click-stream realism |

**Recommendation:** start with MovieLens-25M for pipeline speed, then validate
the same code on RetailRocket to prove it generalizes. Document both.

### 5.6 Data contracts

Each table/topic has an enforceable contract:

| Contract | Check | Action on violation |
|---|---|---|
| Impressions have `request_id` | null rate = 0 | Reject event |
| Event lag | p99 < 60 s | Alert |
| Item catalog completeness | > 99% of impressions reference known items | Alert + drop |
| Duplicate events | dedupe on `event_id`, < 0.1% | Drop |
| Schema compatibility | backward-compatible | Block deploy |

Contracts live in code and run in CI, not in a wiki.

---

## 6. Feature engineering

### 6.1 Taxonomy

| Class | Examples | Freshness |
|---|---|---|
| User | 30-day CTR, category affinity, tenure, price sensitivity | 5 min |
| Item | 7-day CTR, popularity rank, age, price, embedding | 1 h |
| Context | device, hour, surface, locale | per request |
| Cross | user×category affinity, user×price-bucket CTR | 1 h |

Start with ~20 features. A ranker with 20 good features beats one with 200 noisy
ones, and is far easier to debug.

### 6.2 Offline vs online stores

- **Offline:** Parquet on object storage, partitioned by date. Source of truth
  for training. Supports as-of joins.
- **Online:** Redis hashes keyed by entity. Populated by a streaming job.
- **The contract between them:** for any `(entity, feature, timestamp)`, both
  must return the same value. This is *feature parity*, and it is tested in CI.

### 6.3 Point-in-time correctness (the hard part)

**The failure:** a feature like `user_lifetime_purchases` computed today includes
purchases that happen *after* the training example's timestamp. The model learns
from the future and offline metrics lie.

**Concrete example:**

```
Training row: user u1, impression at 2026-02-01
Feature computed naively: SELECT COUNT(*) FROM purchases WHERE user_id='u1'
                          → 12  (includes purchases in February–April)
Correct value at 2026-02-01: 3
```

The model now believes u1 is a heavy buyer. At serving time, u1 has 3 purchases
and gets mis-ranked. Offline NDCG looks great; online CTR drops.

**The fix:** as-of joins. Every feature carries `event_ts`; every training row
joins on `feature.event_ts <= label.ts`.

```sql
-- Correct: as-of join
SELECT l.*, f.value
FROM labels l
ASOF LEFT JOIN features f
  ON l.user_id = f.user_id
 AND l.ts >= f.event_ts
```

**Enforcement:**

1. Feature definitions are code, with an explicit `event_ts` column.
2. A **leakage test** shifts the label timestamp backwards and asserts features
   change accordingly. If they don't, the feature is leaking.
3. A **parity test** compares offline and online values for a sample of users at
   a fixed timestamp.

### 6.4 Parity testing

```
for sample user in 1,000 users:
    t = fixed timestamp
    offline = offline_store.get(user, t)
    online  = online_store.get(user)          # current value
    assert |offline - online| < 1e-6 for time-invariant features
    # for time-varying features, compare at the same materialization boundary
```

Run this on every PR that touches feature code. This test catches the most
expensive class of bug in ML systems.

### 6.5 Feature versioning

- Names are immutable once shipped: `user_ctr_30d_v1`.
- Changes create `_v2` and both are computed during migration.
- The serving code pins feature versions; a model artifact records the versions
  it was trained with. Mismatch = refuse to load.

---

## 7. Modeling

### 7.1 Staged progression (each stage must beat the last)

| Stage | Model | Purpose | Exit criterion |
|---|---|---|---|
| 0 | Global popularity | Non-ML baseline, always-on fallback | Runs end-to-end |
| 1 | Matrix factorization / ALS | Collaborative signal | Recall@100 > popularity |
| 2 | Two-tower retrieval | Scalable candidate generation | Recall@100 +10% over ALS |
| 3 | GBDT ranker | Precision on top-K | NDCG@10 +5% over retrieval order |
| 4 | Calibration + constraints | Usable probabilities, diversity | ECE < 0.05, coverage > 60% |

If stage 3 doesn't beat stage 2, **ship stage 2**. Complexity must pay rent.

### 7.2 Two-tower retrieval

- **User tower:** user features + recent interaction embedding → 128-d vector.
- **Item tower:** item features + content embedding → 128-d vector.
- **Loss:** sampled softmax with in-batch + hard negatives.
- **Index:** HNSW over item vectors; rebuild nightly, incremental upserts hourly.
- **Cold items:** content embedding (category, text, price bucket) places them in
  the same space without interaction history.

Sizing math: 100k items × 128 dims × 4 bytes ≈ **49 MiB**. The index fits
comfortably in memory; retrieval is a non-issue at this scale. (At 10M items you
switch to sharded IVF-PQ or a managed vector store — note this as a scaling
decision, don't build it now.)

### 7.3 The ranker

- **Model:** LightGBM LambdaMART (learning-to-rank objective).
- **Inputs:** ~40 features (user, item, cross, retrieval score, context).
- **Candidates:** 100 from retrieval; labels from impressions.
- **Why GBDT over a DNN:** tabular features, small data, strict latency, easy
  interpretability (SHAP), no GPU. A DNN is a phase-2 experiment, not a v1 need.
- **Output:** raw score → calibrated probability (isotonic or Platt) for
  thresholding and blending.

### 7.4 Cold start

| Case | Strategy |
|---|---|
| New user, no history | Contextual popularity (surface × locale × hour) |
| New user, some context | Content-based similarity to session items |
| New item | Content embedding, exploration slot (ε-greedy) |
| Item with no embedding | Excluded, logged as a data-quality alert |

### 7.5 LLM: where it belongs

| Component | LLM? | Why |
|---|---|---|
| Retrieval | **No** | A trained two-tower is cheaper, faster, and better on behavioral data |
| Ranking | **No** | Latency and cost make it untenable per-request |
| Item cold-start from text | **Optional** | LLM embeds descriptions into the item space |
| Query/intent rewrite | **Optional** | Cached, off the hot path |
| Explanations | **Optional** | Precomputed asynchronously |
| Synthetic negatives / labeling | **Optional** | Offline only, human-reviewed |

**Rule:** an LLM may only enter if it is (a) off the hot path or cached, (b) has a
hard timeout and non-LLM fallback, and (c) moves an online metric. Otherwise it
is cost, non-determinism, and an unmeasurable dependency.

### 7.6 Evaluation

**Offline (per stage):**

- `Recall@100` — does retrieval find the eventual click?
- `NDCG@10` — is the top of the list ordered well?
- `ECE` — are scores calibrated?
- `Coverage` — what fraction of the catalog is ever shown?
- `Diversity` — intra-list category entropy.

**Online:**

- Primary: CTR or conversion rate per session.
- Guardrails: p99 latency, error rate, revenue/session, diversity, complaint rate.
- Counter-metric: session abandonment (optimizing CTR can degrade satisfaction).

**The offline↔online gap:** expect correlation, not equality. If offline says
+5% and online says −2%, the cause is almost always one of:

1. Leakage (check the leakage test).
2. Train/serve skew (check parity).
3. Distribution shift (check drift).
4. Metric mismatch (offline optimizes clicks, online cares about purchases).

Document the gap. Being able to explain it is a senior signal.

---

## 8. Serving architecture

### 8.1 API contract

```http
POST /v1/recommend
Content-Type: application/json
X-Request-ID: req_01J...
```

```json
{
  "user_id": "u_8812",
  "context": { "surface": "home_feed", "device": "mobile", "locale": "en-US" },
  "k": 10,
  "exclude_items": ["i_9"]
}
```

```json
{
  "request_id": "req_01J...",
  "model_version": "ranker-2026.05.3",
  "items": [
    { "item_id": "i_441", "score": 0.83, "rank": 1, "source": "two_tower" }
  ],
  "fallback_used": false,
  "latency_ms": 23
}
```

Rules: `k ≤ 50`; unknown user is **not** a 404 (fallback); `exclude_items` is
applied post-retrieval; response always includes `model_version` for attribution.

### 8.2 Caching

| Layer | What | TTL | Why |
|---|---|---|---|
| CDN/edge | Anonymous/contextual results | 60 s | Absorbs bot and cold traffic |
| Service | Per-user result cache | 5 min | Hot users dominate traffic |
| Feature | User feature hash | 5 min | Avoids Redis round trips |
| Embedding | Item vectors | process memory | Read-mostly |

Invalidation: user cache keyed by `user_id + surface + model_version`. A model
promotion bumps `model_version` and naturally invalidates.

### 8.3 Fallback ladder

```
1. Full pipeline (features + retrieval + ranker)
2. Retrieval only (ranker timeout)          → score = retrieval score
3. Popularity by context (Redis miss)       → cached list
4. Global popularity (static, in-process)   → always available
```

Each step is logged with `fallback_used` and a reason. A rising fallback rate is
an alert, not a silent degradation.

### 8.4 Reliability mechanics

- **Timeouts:** feature 20 ms, retrieval 25 ms, ranking 15 ms. Total budget
  enforced by a request deadline, not by hope.
- **Circuit breakers:** open after 5 consecutive failures, half-open after 10 s.
- **Bulkheads:** separate connection pools for Redis and the index so one can't
  starve the other.
- **Backpressure:** reject with 429 above queue depth; shed load by dropping
  ranking (fallback 2) before dropping requests.
- **No retries on the hot path** unless idempotent and within the deadline.

### 8.5 Model loading

- Artifacts in object storage, referenced by registry version.
- Loaded at startup into memory; hot reload via atomic pointer swap.
- A model that fails its checksum or feature-version check refuses to load, and
  the previous version keeps serving.

---

## 9. Training pipeline & MLOps

### 9.1 Pipeline stages

```
snapshot ─► validate ─► build features ─► train retrieval ─► train ranker
   │            │              │                  │                │
   └── hash ────┴── contracts ─┴── leakage test ──┴── eval ────────┴──► registry
```

Each stage writes an immutable artifact with a content hash. The final model
records: data snapshot hash, code sha, config hash, feature versions, metrics.

### 9.2 Reproducibility

- Pin the environment (container image digest).
- Fix seeds; document non-determinism where it exists (e.g., GPU reductions).
- Snapshot training data by hash, not by "latest."
- `make reproduce MODEL=ranker-2026.05.3` must work.

### 9.3 Promotion gates

A model may move `staging → production` only if:

| Gate | Threshold |
|---|---|
| Offline NDCG@10 | ≥ current production + 0.5% |
| Recall@100 | no regression |
| Calibration ECE | < 0.05 |
| Parity test | pass |
| Load test | p99 < 50 ms at 2× target RPS |
| Fairness/coverage | coverage within 5% of baseline |

### 9.4 Retraining triggers

- **Scheduled:** weekly.
- **Drift:** PSI > 0.25 on a top feature for 24 h.
- **Performance:** online CTR drop > 2σ for 3 days.
- **Data:** catalog change > 20% (new item embeddings needed).

Automatic retraining **never auto-promotes**. It opens a PR-like review with
metrics attached.

### 9.5 CI/CD split

- **Code CI:** lint, types, unit, integration, parity, contract tests.
- **Model CI:** training on a fixed snapshot, metric regression check, artifact
  signing.
- **Deploy CD:** image + model version promoted together; rollback reverts both.

---

## 10. Deployment & release safety

### 10.1 Environments

`local (compose) → staging (replay traffic) → production (shadow → canary)`.

### 10.2 Rollout sequence

| Phase | Traffic | Duration | Gate to proceed |
|---|---|---|---|
| Shadow | 100% mirrored, 0% served | 24 h | No errors, metrics sane, latency OK |
| Canary 1 | 1% | 2 h | No guardrail breach |
| Canary 5 | 5% | 6 h | Primary metric directionally positive |
| Canary 25 | 25% | 24 h | Statistical significance or no harm |
| Full | 100% | — | — |

### 10.3 Rollback triggers (automated)

- p99 > 80 ms for 5 min
- Error rate > 1% for 3 min
- Primary metric drop > 2σ vs control
- Fallback rate > 10%
- Any feature-freshness alert

Rollback = flip the serving pointer to the previous model version. Target < 60 s.

### 10.4 A/B design

Do the power calculation *before* launching, or you will ship noise.

For baseline CTR `p = 0.05`, detecting a 5% relative lift (`δ = 0.0025`),
`α = 0.05`, power `0.8`:

```
n ≈ 15.7 · p(1−p) / δ² ≈ 15.7 · 0.0475 / 6.25e−6 ≈ 119,000 per arm
```

Detecting a 2% relative lift needs ~750,000 per arm. **This is why small-traffic
projects must rely on offline metrics + guardrails, and say so explicitly.**
Faking significance on 5,000 users is a credibility killer.

Rules: one primary metric, pre-registered; guardrails non-inferiority; no
peeking without sequential correction; fixed horizon.

---

## 11. Observability

### 11.1 Golden signals (service)

| Signal | Metric | Alert |
|---|---|---|
| Latency | p50/p95/p99 per stage | p99 > 60 ms for 5 min |
| Traffic | RPS, per surface | Anomaly ±40% |
| Errors | 5xx rate, fallback rate | > 1% / > 10% |
| Saturation | CPU, queue depth, Redis conns | > 80% for 10 min |

### 11.2 ML signals

| Signal | Definition | Alert |
|---|---|---|
| Feature freshness | `now − max(event_ts)` per feature | > 2× SLA |
| Drift (PSI) | `Σ (a−e)·ln(a/e)` over bins | > 0.25 |
| Prediction drift | Distribution of scores vs 7-day baseline | KS p < 0.01 |
| Calibration | Predicted vs observed CTR by decile | ECE > 0.05 |
| Coverage | Unique items shown / catalog | Drop > 10% |
| Fallback rate | Fraction of degraded responses | > 10% |
| Label maturity | Resolved outcomes for old impressions | < 95% |

**PSI interpretation:** < 0.1 stable, 0.1–0.25 monitor, > 0.25 investigate.
Drift is a *signal to look*, not an automatic retrain — input drift without
performance loss is normal.

### 11.3 Logging schema

Every request logs: `request_id`, `user_id` (hashed), `model_version`,
`feature_versions`, `candidate_count`, per-stage latency, `fallback_used`,
top-K item IDs and scores. This is the dataset for offline analysis — treat it
as a product.

---

## 12. Failure modes

This table is the difference between a demo and a service.

| Failure | Detection | Mitigation | Blast radius |
|---|---|---|---|
| Redis down | Connection errors | Fallback ladder → popularity | Degraded relevance |
| ANN index stale | Freshness metric | Nightly rebuild + alert | Stale recs |
| Feature pipeline lag | Freshness alert | Serve last-known-good | Mild staleness |
| Model file corrupt | Checksum on load | Keep previous version | None |
| Traffic spike | Queue depth | Shed ranking, keep retrieval | Higher latency on tail |
| Bad model promoted | Canary guardrails | Auto-rollback | 1–5% of users |
| Schema break upstream | Contract test in CI | Block deploy | None (caught in CI) |
| Embedding dim mismatch | Startup validation | Refuse to load | None |
| Poisoned events | Anomaly detection on labels | Quarantine partition | Localized |
| Clock skew | Event-ts vs ingest-ts delta | Reject far-future events | Data quality |

### 12.1 Incident runbook (example: CTR drop)

1. Check fallback rate — if elevated, the pipeline is degraded, not the model.
2. Check feature freshness — a stale feature can look like model decay.
3. Check drift on top features — sudden shift suggests an upstream change.
4. Compare canary vs control — isolates model vs system.
5. Check label maturity — a logging bug can fake a CTR drop.
6. If model-attributable: roll back, then investigate offline.

---

## 13. Security, privacy, compliance

- **PII:** never log raw user IDs; hash with a rotating salt. No free-text
  context in logs.
- **Retention:** raw events 90 days, aggregates 13 months; document it.
- **Access:** feature store and registry are least-privilege; training data
  access is audited.
- **Model extraction:** rate-limit per API key; don't return raw scores to
  untrusted clients (quantize or bucket).
- **Poisoning:** validate event provenance; cap per-user contribution to
  training; monitor label distribution shifts.
- **Right to deletion:** maintain a deletion queue that removes user rows from
  both stores and triggers a retrain exclusion list.

---

## 14. Cost model

At 2,000 RPS (~5.2M requests/day):

| Component | Assumption | Monthly est. |
|---|---|---|
| Serving compute | 4 × 4 vCPU instances | ~$400 |
| Redis | 8 GB, HA | ~$250 |
| Kafka/managed streaming | 3 brokers, 7-day retention | ~$450 |
| Object storage | 500 GB | ~$15 |
| Training | weekly, 8 vCPU-hours | ~$60 |
| Observability | logs + metrics | ~$150 |
| **Total** | | **~$1,325** |

Unit economics: `$1,325 / (5.2M × 30) ≈ $0.0085 per 1k requests`. The stated
ceiling of $0.40/1k leaves large headroom — which is the point: CPU inference and
caching make this cheap. An LLM per request would blow it by 100×.

Levers: cache hit rate, candidate count, model size, retention.

---

## 15. Testing strategy

| Level | What | Tooling | Runs |
|---|---|---|---|
| Unit | Feature math, scoring, filters | pytest | Every commit |
| Contract | Event schema, API schema | pydantic + JSON schema | Every commit |
| Integration | Compose stack, Redis, Kafka | pytest + testcontainers | Every PR |
| **Parity** | Offline vs online features | custom | Every PR touching features |
| **Leakage** | Future data cannot enter | custom | Every PR touching features |
| Load | p99 at 2× target RPS | k6 / Locust | Every release |
| Chaos | Kill Redis, stale index | toxiproxy | Weekly |
| Model quality | Metric regression vs baseline | training harness | Every model change |

The two bolded rows are the ones most projects skip, and the ones that matter most.

---

## 16. Build plan

| Phase | Duration | Deliverables | Exit criteria |
|---|---|---|---|
| **P0 Skeleton** | 1 wk | Repo, compose, schemas, popularity service, load test | p99 < 20 ms end-to-end |
| **P1 Data** | 2 wk | Ingestion, offline store, time splits, eval harness | Reproducible baseline metrics |
| **P2 Retrieval** | 2 wk | Two-tower, ANN index, recall eval | Recall@100 +10% over popularity |
| **P3 Ranking** | 2 wk | GBDT ranker, calibration, feature importance | NDCG@10 +5% over retrieval |
| **P4 Online features** | 1 wk | Streaming job, Redis, **parity test** | Parity green in CI |
| **P5 Ops** | 1 wk | Dashboards, drift, alerts, runbook | Simulated incident handled |
| **P6 Release** | 1 wk | Shadow, canary, A/B harness | Canary completes with guardrails |

**Critical path:** P4 (parity) is where most projects stall. Budget for it.

---

## 17. Repository structure

```
realtime-ranker/
├── pyproject.toml
├── docker-compose.yml          # redis, kafka, minio, mlflow
├── Makefile                    # up, test, train, serve, loadtest
├── .github/workflows/
│   ├── ci.yml                  # lint, types, unit, integration, parity
│   └── model.yml               # train + quality gate
├── configs/
│   ├── base.yaml
│   ├── dev.yaml
│   └── prod.yaml
├── src/ranker/
│   ├── common/                 # config, logging, metrics, schemas
│   ├── ingestion/              # kafka consumer, validation, dead-letter
│   ├── features/
│   │   ├── definitions.py      # feature specs + versions
│   │   ├── offline.py          # as-of joins
│   │   ├── online.py           # redis client
│   │   └── parity.py           # the test that matters
│   ├── training/
│   │   ├── dataset.py
│   │   ├── retrieval.py        # two-tower
│   │   ├── ranker.py           # lightgbm
│   │   ├── evaluate.py
│   │   └── registry.py
│   ├── serving/
│   │   ├── app.py              # fastapi
│   │   ├── pipeline.py         # retrieve → rank
│   │   ├── cache.py
│   │   ├── fallback.py
│   │   └── models.py           # load, hot-swap
│   └── monitoring/
│       ├── drift.py
│       └── freshness.py
├── tests/
│   ├── unit/ integration/ parity/ load/ quality/
├── notebooks/                  # exploration only, never imported
├── scripts/                    # seed data, replay traffic
├── docs/
│   ├── DESIGN.md               # this file
│   ├── RUNBOOK.md
│   └── adr/                    # architecture decision records
└── data/                       # gitignored
```

---

## 18. Decision records (summary)

| ADR | Decision | Rejected alternative | Why |
|---|---|---|---|
| 001 | No LLM on hot path | LLM reranker | Latency, cost, non-determinism |
| 002 | LightGBM ranker | DNN ranker | Tabular data, small dataset, CPU budget |
| 003 | Redis online store | DynamoDB | Latency, simplicity, cost at this scale |
| 004 | Time-based splits | Random splits | Prevents leakage |
| 005 | Two-stage retrieval+rank | Rank full catalog | Latency at catalog scale |
| 006 | IPW for position bias | Ignore bias | Correctness of learned signal |
| 007 | ONNX/LightGBM native | Triton | Operational simplicity for one model |

---

## 19. Risks

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| No real interaction data | High | High | Public datasets + synthetic impressions; document assumptions |
| Parity work underestimated | High | High | Schedule P4 explicitly; build the test first |
| Offline metrics don't transfer | Medium | High | Shadow + canary; treat offline as a filter, not proof |
| Scope creep into LLM features | Medium | Medium | ADR-001; defer to phase 2 |
| Latency regressions | Medium | Medium | Load test in CI; per-stage budgets |
| Overfitting the test week | Medium | Medium | Single-use holdout; no tuning on it |

---

## 20. Definition of done & how to present it

**Done means:**

- [ ] Runs end-to-end from `docker compose up` + `make seed`
- [ ] Reproducible training from a commit hash
- [ ] Parity and leakage tests green in CI
- [ ] p99 measured under load, with a published latency budget
- [ ] Shadow + canary completed; rollback demonstrated
- [ ] Dashboards for drift, freshness, calibration, coverage
- [ ] Runbook with a real incident postmortem
- [ ] Design doc + ADRs + a 5-minute demo

**Demo script (5 min):**

1. Show the request, the 38 ms p99, and the fallback ladder (kill Redis live).
2. Show the offline↔online metric comparison and explain the gap.
3. Show a drift alert firing and the auto-rollback.
4. Show the parity test failing on a deliberately introduced bug.

That last one is the most persuasive thing you can demo, because almost nobody
builds it.

---

## 21. Open questions

1. **Dataset:** MovieLens-25M (fast) or RetailRocket/OTTO (realistic)?
2. **Traffic target:** laptop-realistic (p99 < 50 ms @ 200 RPS) or production-scale?
3. **LLM cold-start:** include the content-embedding path in v1 or defer?
4. **Cloud:** local-only, or deploy to a real cluster for the canary story?
5. **Timeline:** 6 weeks (P0–P3) or 10 weeks (full)?

---

## Appendix A — Metric formulas

```
DCG@k   = Σ_{i=1..k} (2^{rel_i} − 1) / log2(i + 1)
NDCG@k  = DCG@k / IDCG@k
Recall@k = |relevant ∩ top-k| / |relevant|
ECE     = Σ_b (n_b / N) · |acc_b − conf_b|
PSI     = Σ_b (a_b − e_b) · ln(a_b / e_b)
```

## Appendix B — Sample size

```
n per arm ≈ (z_{1−α/2} + z_{1−β})² · 2p(1−p) / δ²
          ≈ 15.7 · p(1−p) / δ²   for α=0.05, β=0.2
```

## Appendix C — References

- Rendle et al., *BPR: Bayesian Personalized Ranking* (2009)
- Covington et al., *Deep Neural Networks for YouTube Recommendations* (2016)
- Yi et al., *Sampling-Bias-Corrected Neural Modeling* (2019)
- Burges, *From RankNet to LambdaRank to LambdaMART* (2010)
- Sculley et al., *Hidden Technical Debt in Machine Learning Systems* (2015)
- Breck et al., *The ML Test Score* (2017)
