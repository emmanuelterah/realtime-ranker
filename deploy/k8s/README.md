# Cluster deployment

## Prerequisites

- A cluster with `metrics-server` (the HPA depends on it).
- An image pushed to a registry you can pull from.

## 1. Build and push

```bash
docker build -t ghcr.io/yourorg/realtime-ranker:0.1.0 .
docker push ghcr.io/yourorg/realtime-ranker:0.1.0
```

Update `deploy/k8s/kustomization.yaml` if your registry or tag differs.

## 2. Create the secret

```bash
kubectl create namespace ranker
kubectl create secret generic ranker-secrets -n ranker \
  --from-literal=RANKER_REDIS_URL='redis://redis.ranker.svc.cluster.local:6379/0'
```

`secret.example.yaml` is a template only — do not apply it with real values
committed.

## 3. Apply

```bash
kubectl apply -k deploy/k8s
kubectl rollout status deployment/ranker-api -n ranker
```

## 4. Verify

```bash
kubectl port-forward -n ranker svc/ranker-api 8080:80
curl -s localhost:8080/readyz
curl -s -X POST localhost:8080/v1/recommend \
  -H 'content-type: application/json' \
  -d '{"user_id":"u_000001","k":5}'
```

## Artifact strategy

P0 bakes `artifacts/popularity.json` into the image, which makes rollbacks
atomic (image tag == model version). That does not scale: retraining would
require a rebuild.

The production path (P5) is:

1. Train job writes the artifact to object storage with a content hash.
2. The Deployment references the artifact URI in a ConfigMap.
3. An init container pulls it into an `emptyDir` before the API starts.
4. Rollback changes the URI, not the image.

## What is intentionally missing

- Ingress / TLS: environment-specific.
- NetworkPolicy: add before exposing outside the cluster.
- Redis: this manifest assumes it exists at `redis.ranker.svc.cluster.local`.
  In production use a managed Redis with HA.
- Vertical sizing: the limits here are a starting point, not a benchmark.
