# 0009. faiss HNSW for nearest-neighbour search

**Status:** Accepted

## Context

Given a user vector, retrieval needs the closest item vectors. Exact search is
a matrix multiplication over the whole catalog: trivial at 400 items, too slow
per request at hundreds of thousands. The library must also run on Windows,
macOS and Linux without a compiler, because the project is developed on all
three.

## Decision

faiss `IndexHNSWFlat` with inner product on unit vectors, `M=32`,
`efConstruction=200`, `efSearch=128`. The index is built single-threaded so
the same vectors always give the same graph, and its file is checksummed like
every other artifact file.

## Alternatives considered

- **Exact search (NumPy or faiss `IndexFlatIP`).** Perfect recall and simple.
  Still used offline to measure the index's recall, but does not scale on the
  request path.
- **hnswlib.** Clean API and the same algorithm, but it ships mostly as a
  source distribution and needs a C++ toolchain on Windows.
- **IVF-PQ.** Far less memory at tens of millions of items, at some cost in
  recall. Unnecessary at this catalog size; the switch would be a config
  change within faiss.
- **A vector database.** Adds a network hop and a service to operate for an
  index that fits in memory many times over.

## Consequences

- The index returns 99.9% of the exact top 100 on the synthetic catalog, and
  the evaluation reports that number on every run.
- faiss's Python bindings expose a generic `Index` type, so some parameters
  are set through `ParameterSpace` rather than typed attributes.
- The index is rebuilt with every artifact. Incremental upserts for new items
  are not implemented.
