# 0023. Artifacts from object storage, content-addressed, pulled by a sidecar

**Status:** Accepted

## Context

Hot reload, shadow trials and probation ([ADR 0020](0020-hot-reload.md) to
[ADR 0022](0022-probation-and-rollback.md)) act when the artifact directories
change. In Kubernetes those directories were baked into the image, so a new
model meant building and rolling out an image, and none of that machinery ran.

## Decision

- **An S3-compatible bucket as the source of artifacts.** Blobs stored once by
  SHA-256, each version's existing manifest stored beside them, and a `LATEST`
  pointer per kind.
- **Publish in dependency order, pointer last.** Every local file is checked
  against its manifest before upload; blobs the bucket already holds are
  skipped.
- **A puller next to the server, not inside it.** An init container pulls once
  before the API starts, and a sidecar keeps pulling into a shared `emptyDir`.
  The API only ever reads a local directory, as before.
- **Assemble, verify, then rename.** A new version is built in a hidden
  directory, from local copies of known hashes where possible, every file is
  hashed against its manifest, and only then are the directory and `LATEST`
  renamed into place.
- **Rankers after retrievers.** Kinds are pulled in a fixed order, and hot
  reload's settle period covers the gap between them.

## Alternatives considered

- **The API pulling from the bucket itself.** It would put boto3 and its
  network failures in the serving image and process. A separate container
  keeps the serving image as it was and lets either fail without the other.
- **Mounting the bucket as a file system (s3fs, Mountpoint for S3).** Reads
  during a load would cross the network and could see a half-written version;
  directory renames are not atomic on such mounts. Copying to local disk
  first keeps loads as fast and as safe as with baked-in artifacts.
- **Versions as whole directories in the bucket.** Simpler keys, but every
  version uploads and downloads every file again. Two RetailRocket rankers
  built on the same data share 67% of their bytes.
- **A shared volume (NFS, a ReadWriteMany PVC) written by the build.** It
  needs storage that every node can mount and a writer inside the cluster, and
  a write in progress is visible to readers.
- **Kubernetes native sidecars (an init container with `restartPolicy: Always`).**
  Cleaner, but they need Kubernetes 1.29 or later. An ordinary init container
  and an ordinary sidecar work everywhere.

## Consequences

- On a local S3, a published ranker was pulled 0.69–0.77 s after its publish
  finished and served 1.96–2.80 s after, with checks every second and no
  client errors. With the 30 s defaults, about 1.5 minutes.
- Publishing a retrained ranker uploaded 682 KB of its 2.0 MB; the rest was
  already stored.
- A pod whose bucket is unreadable at start does not start; a running pod keeps
  its last version and raises `ArtifactSyncFailing` after 10 minutes.
- Old blobs are never deleted from the bucket; a lifecycle rule or a cleanup
  job is needed eventually.
- The Docker Compose overlay and the Kubernetes overlay are not exercised by
  CI; only the sync image is built there.
