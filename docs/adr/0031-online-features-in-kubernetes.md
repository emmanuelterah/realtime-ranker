# 0031. The online feature store in Kubernetes: one persistent Redis, one writer, replay into an empty store

**Status:** Accepted

## Context

The online feature store and its writer ran only in Docker Compose, so a
Kubernetes deployment served artifact features. Kubernetes changes three
things that Compose hides. Pods are killed and rescheduled, so the store's
state has to survive on a volume. Containers have memory limits, so a store
that must never evict needs a ceiling below the limit, sized from data. And
the writer's Compose bootstrap reads the offline snapshot from a local
directory that no Kubernetes workload has.

## Decision

- **A Kustomize component**, `deploy/k8s/online-features`, that any overlay can
  include, with `deploy/k8s/with-features` applying it to the base.
- **One Redis in a StatefulSet** on a persistent volume, with an append-only
  file fsynced every second, `noeviction`, and `maxmemory` at half the
  container limit for fork headroom during rewrites. A password from the
  `ranker-features` secret, and a NetworkPolicy admitting only the API and the
  writer.
- **One writer, `Recreate` on rollout**, so two writers never split the topic
  and halve each other's outcome counts.
- **Replay into an empty store.** A writer that finds the store without a
  reference instant rewinds every partition to the oldest retained event,
  ignoring committed offsets. Each partition is rewound at most once per
  process.
- **The writer reports Redis memory** at each heartbeat, and
  `FeatureStoreMemoryHigh` warns at 85% of `maxmemory`.
- **The dedupe window is a setting**, `RANKER_FEATURES_DEDUPE_TTL_S`, because it
  decides almost all of the store's memory.

## Alternatives considered

- **Bootstrapping from the offline snapshot.** It needs the offline store in
  the cluster, which the ingester does not write there yet. Replaying the
  topic needs nothing new, at the cost of history limited to the topic's
  retention.
- **A Deployment with a volume claim.** A rollout could start the new pod
  before the old one released a ReadWriteOnce volume, and the pod has no
  stable name. A StatefulSet of one handles both.
- **Redis with replicas and Sentinel, or a managed Redis.** Better for
  availability, and the right choice in production; the manifests would then
  only need the URL. One pod keeps the component self-contained, and
  serving already falls back to artifact features when the store is down.
- **`appendfsync always`.** It closes the loss of up to a second of
  acknowledged writes on a node crash, for 5% more load time on local disk
  here and an unmeasured cost on network volumes. Pod kills lose nothing
  with `everysec`.
- **`allkeys-lru` or `volatile-lru`.** Evicting a user's history or an item
  counter changes rankings silently; refusing writes stops the writer
  loudly and loses nothing once memory is raised.
- **A Redis exporter sidecar for memory.** Another image to maintain for two
  numbers the writer can read with `INFO memory`.

## Consequences

- Loading the RetailRocket snapshot (1,683,829 events) used 234.7 MB, of
  which 217.0 MB were dedupe markers at 128.9 bytes per event. Memory follows
  the events in the dedupe window, so 1 GiB holds about 8 million events in a
  seven-day window.
- Under `noeviction` a full Redis refuses events whole. An integration test
  replays everything after the limit is raised and gets the features of a
  clean write.
- After `SIGKILL` mid-load, Redis reloaded its file in 0.93 s; replaying gave
  a store identical, key for key, to a clean load. Across four runs no
  acknowledged event was missing after a kill.
- A new or emptied store gets only the topic's retained history, so 30-day
  counters start short if retention is shorter.
  [ADR 0034](0034-fill-the-feature-store-from-the-bucket.md) fills it from the
  bucket first.
- The manifests are checked by unit tests that parse them; I have not
  applied them to a cluster.
