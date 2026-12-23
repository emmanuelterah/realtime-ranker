# Deploying to Kubernetes

These manifests run the API as a horizontally scaled, non-root deployment
with health probes, autoscaling and a disruption budget, and optionally the
online feature store with its writer. They assume a cluster that already
provides the cache Redis, Kafka for the feature writer, and a registry you can
push to.

## What gets deployed

| Resource | Purpose |
|---|---|
| `Namespace` `ranker` | Isolates everything below |
| `ConfigMap` `ranker-config` | Non-secret settings (`RANKER_*`) |
| `Secret` `ranker-secrets` | Redis URL and the log salt; optional, created by you |
| `Deployment` `ranker-api` | 3 replicas, rolling updates with no unavailable pods |
| `Service` `ranker-api` | ClusterIP, port 80 to container port 8000 |
| `HorizontalPodAutoscaler` | 3 to 12 replicas at 70% CPU |
| `PodDisruptionBudget` | At least 2 pods during voluntary disruptions |

### Probes

| Probe | Path | Why |
|---|---|---|
| Startup | `/healthz`, every 2 s, up to 60 s | Gives the process time to load artifacts before liveness applies |
| Liveness | `/healthz` | Restarts a process that can no longer answer HTTP |
| Readiness | `/readyz` | Keeps a pod out of the Service until its popularity artifact is loaded |

Liveness deliberately does not depend on Redis or the retrieval artifact. A
Redis outage is handled inside the process by the circuit breaker; restarting
pods because of it would turn a degraded service into an unavailable one.

### Scaling

One worker on one core handles about 330 requests per second before latency
climbs. The pod requests 250m CPU and is limited to one core, and the HPA
targets 70% utilisation, which leaves headroom for bursts. Scale-up reacts
within 30 seconds; scale-down waits five minutes to avoid flapping. The HPA
needs `metrics-server`.

### Security

Pods run as UID 10001 with `runAsNonRoot`, a read-only root filesystem, no
privilege escalation and all Linux capabilities dropped. `/tmp` is an
`emptyDir`.

## Steps

### 1. Build and push

```bash
make ranker                      # optional: bake in the two-tower and ranker artifacts
docker build -t ghcr.io/<you>/realtime-ranker:0.1.0 .
docker push ghcr.io/<you>/realtime-ranker:0.1.0
```

Set the image name and tag in `kustomization.yaml`. The image contains
whatever is in `artifacts/` at build time: always the popularity artifact, and
the retrieval and ranker artifacts if you built them. It contains no training
libraries; LightGBM is the one model library it carries, for the ranker.

### 2. Create the secret

```bash
kubectl create namespace ranker
kubectl create secret generic ranker-secrets -n ranker \
  --from-literal=RANKER_REDIS_URL='redis://redis.ranker.svc.cluster.local:6379/0' \
  --from-literal=RANKER_LOG_USER_SALT="$(openssl rand -hex 16)"
```

`secret.example.yaml` documents the keys; do not commit real values. Without
the secret the pods still start, with an in-memory cache and the default log
salt.

### 3. Apply and wait

```bash
kubectl apply -k deploy/k8s
kubectl rollout status deployment/ranker-api -n ranker
```

### 4. Verify

```bash
kubectl port-forward -n ranker svc/ranker-api 8080:80
curl -s localhost:8080/readyz
curl -s localhost:8080/v1/model
curl -s -X POST localhost:8080/v1/recommend \
  -H 'content-type: application/json' \
  -d '{"user_id": "u_000001", "k": 5}'
```

`/v1/model` shows which retrieval and ranker artifacts, if any, each pod loaded.

The base manifests do not deploy the online feature store. Without
`RANKER_FEATURES_REDIS_URL`, pods serve artifact features, as they did before
the store existed. The next section adds it.

## Online features

`online-features/` is a Kustomize component with the feature store and its
writer ([how it works](../../docs/features.md#running-it-in-kubernetes)):

| Resource | Purpose |
|---|---|
| `StatefulSet` `features-redis` | One Redis on a 5 GiB volume: append-only file, `noeviction`, `maxmemory 1gb` in a 2 GiB container, password required |
| `Service` `features-redis` | Headless service for the StatefulSet |
| `Deployment` `feature-writer` | One writer from the `jobs` image, following the topic; `Recreate` on rollout |
| `NetworkPolicy` `features-redis` | Only `ranker-api` and `feature-writer` pods reach port 6379 |
| `ConfigMap` `feature-writer-config` | Kafka bootstrap servers and topic, metrics port 9101 |
| API patch | `RANKER_FEATURES_REDIS_URL` from the `ranker-features` secret |

```bash
docker build --target jobs -t ghcr.io/<you>/realtime-ranker-jobs:0.1.0 .
docker push ghcr.io/<you>/realtime-ranker-jobs:0.1.0
PASSWORD="$(openssl rand -hex 24)"
kubectl create secret generic ranker-features -n ranker \
  --from-literal=REDIS_PASSWORD="$PASSWORD" \
  --from-literal=RANKER_FEATURES_REDIS_URL="redis://:$PASSWORD@features-redis.ranker.svc.cluster.local:6379/0"
kubectl apply -k deploy/k8s/with-features
kubectl rollout status statefulset/features-redis -n ranker
kubectl logs -n ranker deploy/feature-writer
```

Set the Kafka address in `online-features/writer-config.yaml`; the cluster has
to provide Kafka, as it provides the cache Redis. To use the store with the
object-storage overlay, add it there:

```yaml
components:
  - ../online-features
```

On its first start the writer finds the store empty and replays the topic from
its oldest retained event; after that it resumes from its consumer group's
offsets. If the volume is lost, the next start replays again. A store filled
this way has only the topic's retention as history; with the ingester and the
bucket in place, the writer can fill it from the shipped event files first
([Everything together](#everything-together)). The writer
reports Redis memory at each heartbeat, and `FeatureStoreMemoryHigh` warns at
85% of `maxmemory`. Nearly all of the memory is dedupe markers for the events
in the last `RANKER_FEATURES_DEDUPE_TTL_S` seconds (seven days by default),
about 157 bytes per event on RetailRocket, so size `maxmemory` from the event
rate. Keep it at most half
the container limit: an append-only file rewrite forks Redis and can copy
every page. The writer has no liveness probe: a restart cannot fix a Kafka
or Redis outage, and `FeatureWriterDown` pages when its heartbeat stops. Its
metrics are on port 9101, covered by its `prometheus.io` annotations.

When one Redis is not enough, point the store at a Redis Cluster, such as a
managed one with cluster mode on: put a node's URL in `ranker-features` as
`RANKER_FEATURES_REDIS_URL`, and set `RANKER_FEATURES_REDIS_CLUSTER: "true"`
in `feature-writer-config` and `ranker-config`. The store's keys are laid out
for it ([Redis Cluster](../../docs/features.md#redis-cluster)). The
StatefulSet and its NetworkPolicy are then not needed.

## Scheduled promotion

`promotion/` is a Kustomize component that runs the promotion job hourly
([how it works](../../docs/experiments.md#running-it-on-a-schedule-in-kubernetes)).
It needs the bucket, so it goes on top of the object-storage overlay:
`kubectl apply -k deploy/k8s/with-promotion`.

| Resource | Purpose |
|---|---|
| API patch | `RANKER_SERVE_LOG_DIR` on an `emptyDir`, and a native sidecar shipping finished segments, gzipped, to `logs/serve/` and deleting them (metrics on 9104) |
| `Deployment` `ingester` | One ingester from the `jobs` image writing the offline store to a volume, with a native sidecar shipping event files to `logs/events/` (metrics on 9105) |
| `PersistentVolumeClaim` `ingester-offline` | 20 GiB for the offline store |
| `ConfigMap` `ingester-config` | Kafka address and topic, the store's path, metrics port 9102 |
| `CronJob` `promotion` | At minute 17 of every hour: pull 30 days of both prefixes, run the job with `--apply`, store the decision record under `logs/decisions/`; created suspended |

Native sidecars need Kubernetes 1.29 or later. The `jobs` image must be built
from this version of the Dockerfile, which adds boto3 to it. The CronJob starts
suspended; once an experiment is running in the bucket and its plan is
written:

```bash
kubectl create configmap promotion-plan -n ranker --from-file=plan.json=plans/r7.json
kubectl patch cronjob promotion -n ranker -p '{"spec":{"suspend":false}}'
kubectl get jobs -n ranker -l app=promotion
```

A run that finds the experiment does not match the plan exits 2 and fails its
Job, and changes nothing. Replace the ConfigMap for the next experiment's plan.
The ingester runs with `--no-catalog`, so it does not dead-letter events for
unknown items. The shippers serve metrics on ports 9104 and 9105, which the
`prometheus.io` annotations do not cover; [Monitoring](#monitoring) scrapes
them, and `ShippingFailing` depends on them.

Request-log segments are uploaded gzipped. To expire old logs, set lifecycle
rules on the bucket once, from anywhere with its credentials:

```bash
make expire-logs                  # request logs after 90 days
python -m ranker.sync.lifecycle --expire logs/serve/=60 --expire logs/events/=730 --dry-run
```

Keep the request-log expiry longer than the CronJob's 30-day pull.

## Everything together

`full/` applies the object-storage overlay with both components and one more,
`features-from-bucket/`, which starts the writer with
`--bootstrap-bucket logs/events/ --compacted logs/compacted/` and adds a
daily `compact-events` CronJob:

```bash
kubectl apply -k deploy/k8s/full
```

When the writer finds the feature store empty, it downloads the compacted copy
and the event files shipped after it into its `/tmp` (an `emptyDir` of up to
10 GiB), loads them, deletes them, and then replays the topic from its start;
the events in both are counted once. Until the first compaction has run, it
downloads every event file. The CronJob runs at 02:41 UTC from the `jobs`
image, folds the files shipped since its last run into one file under
`logs/compacted/`, and never overlaps itself. When the store has data, it skips all of that and
resumes from its offsets. The writer reads the bucket settings from
`ranker-config` and the credentials from `ranker-sync`, like the other
bucket readers.

## Configuration

`configmap.yaml` sets the model version, log level, cache TTL, request budget
(50 ms), ranker budget (15 ms), in-flight limit (256) and artifact paths, and requires the popularity
artifact (`RANKER_ALLOW_MISSING_ARTIFACT=false`), so a broken image fails its
rollout instead of serving nothing. The full list of settings is in the
[serving guide](../../docs/serving.md#configuration).

Pods carry `prometheus.io/scrape` annotations for `/metrics` on port 8000.

## Monitoring

The `prometheus.io` annotations name one port per pod, but three pods serve
metrics on more than one: the API pod's artifact puller (9100) and request-log
shipper (9104), and the ingester pod's event shipper (9105) are sidecars next
to the main container. Without them, `ArtifactSyncFailing`, `ShippingFailing`
and the artifact-pull panels have no data. Every sidecar's metrics port is
named `<something>-metrics`. There are two ways to scrape everything, depending
on how Prometheus runs in the cluster.

**With the Prometheus Operator**, add the `monitoring` component to the
overlay you apply:

```yaml
components:
  - ../online-features
  - ../promotion
  - ../features-from-bucket
  - ../monitoring
```

It adds a `PodMonitor` for every metrics port of the API, writer and ingester
pods, and a `PrometheusRule` holding `deploy/prometheus/alerts.yml`. The
Operator only picks up monitors and rules whose labels match the selectors of
its `Prometheus` resource; with kube-prometheus-stack that is usually a
`release: <name>` label, which you add to both with a patch in your overlay.
`prometheus-rule.yaml` is generated: after changing `alerts.yml`, run
`python scripts/build_prometheus_rule.py`; a test fails until you do.
The component is not in `full/`, because applying it to a cluster without the
Operator's CRDs fails.

**Without the Operator**, copy the two jobs in
[`deploy/prometheus/kubernetes.yml`](../prometheus/kubernetes.yml) into the
cluster Prometheus's configuration, and its `alerts.yml` next to it.
`ranker-pods` is the usual annotation job, so leave it out if the cluster
already has one; `ranker-sidecars` keeps only ports whose name ends in
`-metrics` and labels each series with its pod and container. The two never
scrape the same port: the annotated ports are named `http` and `metrics`.
The service account Prometheus runs as needs `list` and `watch` on pods in
`ranker`.

## Artifacts and rollback

The base manifests bake the artifacts into the image, so an image tag identifies
a model and rolling back the Deployment rolls back the model with it. That is
simple and atomic, but every retrain needs a new image, and hot reload never
has anything to reload.

The overlay in `object-storage/` pulls them from an S3-compatible bucket
instead ([how it works](../../docs/serving.md#where-artifacts-come-from)):

```bash
docker build --target sync -t ghcr.io/<you>/realtime-ranker-sync:0.1.0 .
docker push ghcr.io/<you>/realtime-ranker-sync:0.1.0
kubectl create secret generic ranker-sync -n ranker \
  --from-literal=AWS_ACCESS_KEY_ID='<key>' --from-literal=AWS_SECRET_ACCESS_KEY='<secret>'
make publish-artifacts           # with RANKER_SYNC_* and AWS credentials for the bucket
kubectl apply -k deploy/k8s/object-storage
```

Each pod gets an `emptyDir` at `/srv/artifacts`, an init container that pulls
the published versions into it before the API starts, and a sidecar that
keeps pulling every 30 seconds. The API's hot reload then picks up each
publish, with its shadow trial and probation if configured. Rolling back a
model is publishing the previous version again; rolling back the code is still
a Deployment rollback. A canary started in the bucket
(`python -m ranker.sync.canary start ...`) reaches every pod the same way: the
sidecar writes `canary.json` next to the artifacts and each replica serves the
same hashed share of users ([Canaries and A/B tests](../../docs/experiments.md)). Set the bucket in `object-storage/configmap-patch.yaml`;
on AWS, leave the keys out of the secret and give the pod an IAM role instead
(the secret is optional). The sidecar serves its metrics on port 9100, which
[Monitoring](#monitoring) scrapes.

## Not included

- **Ingress and TLS.** These depend on the cluster's ingress controller and
  certificate setup.
- **NetworkPolicy for the API.** Only the feature store has one. Add one for
  the API before exposing the service outside the cluster.
- **The cache Redis and Kafka.** The manifests expect the cache at
  `redis.ranker.svc.cluster.local` and Kafka at the address in
  `online-features/writer-config.yaml` and `promotion/ingester-config.yaml`.
  In production, use managed, highly available services. The feature
  store's single Redis pod can be swapped for one, standalone or a cluster,
  as described under [Online features](#online-features).
- **Load-tested resource limits.** The requests and limits are a starting
  point; set them from a load test on your nodes.
