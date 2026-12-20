# Deploying to Kubernetes

These manifests run the API as a horizontally scaled, non-root deployment
with health probes, autoscaling and a disruption budget. They assume a cluster
that already provides Redis and a registry you can push to.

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

The online feature store is not deployed by these manifests. Without
`RANKER_FEATURES_REDIS_URL`, pods serve artifact features, as they did before
the store existed. Running it here needs a persistent Redis with
`noeviction` and a Deployment for the feature writer built from the `jobs`
image target; both run in Docker Compose today.

## Configuration

`configmap.yaml` sets the model version, log level, cache TTL, request budget
(50 ms), ranker budget (15 ms), in-flight limit (256) and artifact paths, and requires the popularity
artifact (`RANKER_ALLOW_MISSING_ARTIFACT=false`), so a broken image fails its
rollout instead of serving nothing. The full list of settings is in the
[serving guide](../../docs/serving.md#configuration).

Pods carry `prometheus.io/scrape` annotations for `/metrics` on port 8000.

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
(the secret is optional). The sidecar serves its metrics on port 9100; the
`prometheus.io` annotations cover only the API's port, so scraping it needs a
PodMonitor or a second scrape job.

## Not included

- **Ingress and TLS.** These depend on the cluster's ingress controller and
  certificate setup.
- **NetworkPolicy.** Add one before exposing the service outside the cluster.
- **Redis.** The manifests expect it at `redis.ranker.svc.cluster.local`. In
  production, use a managed, highly available Redis.
- **Load-tested resource limits.** The requests and limits are a starting
  point; set them from a load test on your nodes.
