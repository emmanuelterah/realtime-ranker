# 0020. Hot reload by polling, with a settle period, checks and one-assignment swaps

**Status:** Accepted

## Context

Artifacts were loaded once, at start-up. A retrained model therefore needed a
restart, which also emptied the result cache and the drift windows, and a
publish that turned out broken was only discovered by the next process to
start. Docker Compose already mounts the artifacts directory into the API, so
a running service could see a new version the moment a build wrote it.

## Decision

- **Poll a cheap signature.** Every `RANKER_RELOAD_INTERVAL_S` (30 s; 0 is off),
  read the popularity file's size and modification time and the four `LATEST`
  pointers.
- **Act on a change only once it has held for an interval.** A retriever and
  the ranker trained on it are published by two writes; loading between them
  would pair the new retriever with the old ranker.
- **Build with the start-up code, in a worker thread.** `build_pipeline` is
  shared, so a reload applies the same checksums, feature-list check and
  ranker-to-retriever matching.
- **Refuse anything worse.** Reject a candidate that lacks a component the
  serving pipeline has, or that fails a smoke test of 20 known users. Skip one
  whose versions are all unchanged.
- **Swap with one assignment.** Give the candidate a new drift monitor and the
  online features' current item aggregates, then replace `app.state.pipeline`.
  Requests read it once, so in-flight requests finish on the old version.
- **Keep serving on refusal, and say so.** Log it, count it by result, show it
  in `/v1/model`, raise `ModelReloadRefused`, and do not retry the same
  signature.

## Alternatives considered

- **Restarts or rolling deploys only.** Simple and always clean, and still
  needed for code changes. But in Kubernetes the artifacts are in the image,
  so each model means an image, and each restart costs the caches and drift
  windows. Reloading does not replace deploys; it removes the need for one per
  model.
- **File-system notifications (inotify, watchdog).** Another dependency, and
  unreliable on network file systems and on Kubernetes volumes that swap a
  symlink. A handful of `stat` calls every 30 s costs nothing.
- **An admin endpoint that triggers a reload.** It needs authentication and is
  one more thing to call after every publish. Polling has no API surface; an
  endpoint can be added on top later.
- **Swapping components one at a time.** The ranker is tied to one retrieval
  version; rebuilding the whole pipeline keeps that check in one place.
- **Accepting a degraded candidate, as start-up does.** At start-up anything is
  better than nothing. At reload, the current pipeline is the alternative.
- **Loading in a separate process.** Python objects cannot be handed between
  processes, so the worker would still have to load them itself.

## Consequences

- Under 200 requests per second, a publish was serving 1.5–1.75 s later with
  a 1 s interval, with no errors and no degraded responses in eight runs.
- On RetailRocket artifacts, the p99 of the reload window ranged from 20 to
  158 ms (median 34 ms), against 8 to 146 ms (median 11 ms) for windows of the
  same length without a reload: the 75 ms of CPU to build and check a
  candidate is taken from requests on a one-core worker.
- Memory grew by about 40 MB at the first reloads and then stayed at 235 MB
  through 20 reloads; replaced pipelines are garbage collected.
- With the default interval, a publish takes effect within about a minute.
- Removing a component, such as the ranker, takes a restart.
- The online features handler is created at start-up only, so a service that
  started without retrieval does not start feature refresh when retrieval
  appears later.
