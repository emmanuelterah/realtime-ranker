# 0037. Scraping sidecar metrics in Kubernetes by port name

**Status:** Accepted

## Context

In Kubernetes, three processes serve Prometheus metrics from a sidecar rather
than a pod of their own: the artifact puller (port 9100) and the request-log
shipper (9104) in each API pod, and the event shipper (9105) in the ingester
pod. The pods carried `prometheus.io` annotations, and that convention names
one port per pod, so the annotation job scraped only the main containers. The
alerts `ArtifactSyncFailing` and `ShippingFailing`, and the three artifact-pull
panels, had no data in a cluster. Neither scraping method loaded the alert rules
in the cluster either.

## Decision

- **Sidecar metrics ports are named `<something>-metrics`**
  (`sync-metrics`, `ship-metrics`); main containers keep `http` and `metrics`.
- **Without the Prometheus Operator**, `deploy/prometheus/kubernetes.yml` has
  two pod-discovery jobs: the usual annotation job, and `ranker-sidecars`,
  which keeps only ports whose name ends in `-metrics` on annotated pods and
  labels each series with pod and container. It loads `alerts.yml`.
- **With the Operator**, an opt-in `monitoring` component has a `PodMonitor`
  listing the four port names, and a `PrometheusRule` generated from
  `alerts.yml` by `scripts/build_prometheus_rule.py`.
- **Tests read the manifests and the scrape config.** One applies the jobs'
  relabel rules to the pods as the full overlay runs them and checks that each
  metrics server is scraped exactly once; another checks that the PodMonitor
  names exactly those ports; a third checks that the PrometheusRule is current.

## Alternatives considered

- **One scrape job keeping ports named `http`, `metrics` or `*-metrics`.**
  It drops the annotations, but `http` is too common a name to mean "serves
  metrics", and clusters often already run the annotation job.
- **A ServiceMonitor.** It scrapes through a Service, so every sidecar port
  would have to be on one, and the writer and ingester have no Service.
- **Serving the sidecars' metrics from the main process.** It would couple a
  sidecar's health to the API's and need a channel between processes, which
  is the reason for separate processes in the first place.
- **The PodMonitor in `full/`.** Applying it fails on a cluster without the
  Operator's CRDs, so it is opt-in.

## Consequences

- In a run against Prometheus 3.5 with the pods served by a fake Kubernetes
  API, the annotation job alone found 3 targets and none of the 38 sync and
  ship series; with both jobs it found 6 targets, each once, including the
  native sidecars, which Prometheus discovers as init containers.
- The two alerts take the minimum over the series that exist, and a sidecar
  that is not running exports none, so they cover only running sidecars.
- The promotion and compaction Jobs serve no metrics, so neither method
  scrapes them; failed Jobs are visible only through Kubernetes.
- I have not run either method in a real cluster.
