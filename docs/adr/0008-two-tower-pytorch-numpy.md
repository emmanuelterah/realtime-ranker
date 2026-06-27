# 0008. Two-tower retrieval, trained in PyTorch, served in NumPy

**Status:** Accepted

## Context

Retrieval has to find a few hundred good candidates from the whole catalog in
about a millisecond. It must handle users with any history length, items it
has rarely seen, and the request context. The serving image should stay small
and start quickly.

## Decision

A two-tower model. The item tower embeds item id and category; the user tower
pools the embeddings of the last 20 items and adds surface, locale and device.
Both output unit vectors, so retrieval is a nearest-neighbour search by
cosine. Training uses sampled softmax over in-batch items with logQ
correction, duplicate masking, and one ANN-mined hard negative per example
from the third epoch.

Training runs in PyTorch. Serving runs the user tower in NumPy from exported
weights, and item vectors are precomputed into an HNSW index. Every artifact
build checks that NumPy and PyTorch agree within 1e-5 on 256 random inputs.

## Alternatives considered

- **ALS only.** A strong, well-understood baseline, which I kept for
  comparison. It cannot use context or item features, and the two-tower model
  beat it by 11% on Recall@100.
- **Serve with PyTorch or TorchScript.** One implementation instead of two,
  but adds hundreds of megabytes and noticeable start-up time to the image
  for a forward pass of two matrix multiplications.
- **ONNX Runtime.** A reasonable middle ground. It adds a dependency and an
  export step for a model this small; NumPy is enough until the user tower
  grows.
- **A sequence model (GRU, transformer) over history.** Likely stronger on
  real data with long histories, and a natural next step. Mean pooling is a
  solid baseline and much cheaper to serve.

## Consequences

- The serving image has no PyTorch; the user tower runs in about a millisecond
  with the search included.
- Two implementations of the user tower must stay in step. The parity check
  makes drift between them a build failure rather than a silent quality loss.
- PyTorch's CPU wheels come from a separate index; the lock uses PyPI, which
  means the CUDA build on Linux. It runs on CPU but is large.
