# 0034. Fill an empty feature store from the event files in the bucket, and only an empty one

**Status:** Accepted

## Context

In Kubernetes a new or emptied feature store was filled only by replaying the
topic ([ADR 0031](0031-online-features-in-kubernetes.md)), so its history was
as long as the topic's retention. The ingester's event files were already in
the bucket for the promotion job
([ADR 0032](0032-scheduled-promotion.md)). Separately, `--bootstrap` loaded
the snapshot on every start, and Docker Compose starts the writer with it
every time: once the markers of the first load expired, a restart would have
counted every snapshot event twice.

## Decision

- **A store is filled only when it is empty or its fill was interrupted**,
  from the snapshot (`--bootstrap`) or, new, from the event files under a
  bucket prefix (`--bootstrap-bucket logs/events/`). A `running`/`done`
  bootstrap marker distinguishes a crash mid-fill (resumed, deduplicated)
  from a finished fill; a non-empty store without a marker keeps the old skip
  rule.
- **After a fill the topic is always replayed from its start**, because the
  filled copy can lag the topic; the markers drop the events in both. A
  bootstrap resumed after a crash also replays from the start.
- **The writer downloads the files itself** into its `/tmp`, reads them
  oldest first with duplicate event ids removed, and deletes them after
  loading. A component, `features-from-bucket`, turns this on, and the
  `full` overlay combines it with object storage, online features and
  promotion.

## Alternatives considered

- **An init container that downloads the files.** It would download them on
  every pod start, because only the writer knows whether the store is empty.
- **A compacted snapshot in the bucket.** Faster to fetch than every event
  file, but it needs a job to build and publish it; the shipped files already
  exist.
- **Resuming from the group's offsets after a fill.** Events between the
  bucket copy's newest and the committed offsets would be missing.

## Consequences

- On RetailRocket, a bucket four days behind plus a seven-day topic gave a
  store identical to one filled from the snapshot: all 17,370 users and every
  item feature. From the topic alone, 387 users matched.
- The fill took 67 s against 59 s from a local snapshot.
- A restart after a finished fill skips it, so a Docker Compose restart no
  longer risks counting the snapshot twice; a restart during the fill resumes
  it without double-counting the events already applied.
- A new store downloads the whole `logs/events/` prefix, which grows with
  history; [ADR 0036](0036-compacted-event-copy.md) adds a compacted copy.
