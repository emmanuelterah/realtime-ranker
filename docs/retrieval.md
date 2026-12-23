# Retrieval

Retrieval narrows the whole catalog to a few hundred candidates per request,
fast enough to sit on the request path. The aim is recall: if the item a user
wants is not among the candidates, nothing downstream can recover it.

I built two learned retrievers. ALS is the collaborative-filtering baseline;
the two-tower model is the one that serves. Both are evaluated against
popularity on the same splits, and the two-tower model has to clear explicit
gates before its artifact is used.

## ALS

`ranker/training/als.py` implements implicit-feedback ALS (Hu, Koren and
Volinsky, 2008). The interaction matrix holds a confidence `1 + α · count` for
each user-item pair; the model alternates closed-form solves for user and item
factors.

| Setting | Value |
|---|---|
| Factors | 32 |
| Iterations | 10 |
| Regularisation λ | 0.1 |
| Confidence α | 10 |

The per-row solves are batched: rows are grouped so each group touches at most
20,000 non-zeros, their normal equations are accumulated with `np.add.at`, and
`np.linalg.solve` handles the whole group at once. A Python loop per user
would be far too slow at RetailRocket's 1.4 million users.

At request time the user is **folded in**: one least-squares solve against the
fixed item factors, using the user's history before the request. This lets ALS
score users it never trained on, including the cold-start holdout, on the same
footing as the two-tower model.

## Two-tower model

`ranker/training/two_tower.py` trains the model in PyTorch.

```
item tower                                user tower
──────────                                ──────────
item id ─► embedding (32) ─┐              last 20 items ─► shared item embedding ─► masked mean (32)
category ─► embedding (32) ─┴► MLP ─► 64 ─► L2      surface, locale, device ─► embeddings (3 × 8)
                                                    has-history flag (1)
                                                    └────────────► MLP ─► 64 ─► L2
score = cosine(user, item)
```

The item-id embedding is shared between the item tower and the user tower's
history pooling, so an item's identity means the same thing on both sides.
Index 0 is reserved for unknown and padding and is never trained, so an item
that never appeared in training is embedded from its category alone. That is
the cold-item path.

### Training examples

Every positive interaction (view, add to cart, transaction) before the cutoff
becomes one example: the target is the item, and the history is the user's
earlier positive items, most recent first, up to 20. The context is the
event's surface, locale and device. Examples whose target equals the most
recent history item are skipped: in this data they are the add-to-cart or
purchase that follows a view, and keeping them mostly teaches the model to
repeat the last item.

### Loss

Sampled softmax over the other targets in the batch, with two corrections:

- **logQ correction** (Yi et al., 2019). Popular items appear as in-batch
  negatives far more often than rare ones, which pushes the model to suppress
  them. Subtracting `log q(item)`, the item's share of training targets, from
  each logit removes that bias.
- **Duplicate masking.** If the same item is the target of two rows in a
  batch, it is masked out as a negative for the other row.

From the third epoch, each example also gets one **hard negative**. Before the
epoch I embed every item and every example's user, build an HNSW index, take
the top 20 items for each user, and pick one at random that is neither the
target nor in the history. In-batch negatives are mostly easy; hard negatives
teach the model to separate items that are already close.

| Setting | Value |
|---|---|
| Embedding dimension | 64 |
| Id and category embeddings | 32 |
| Context embeddings | 8 each |
| Hidden layer | 128 |
| Temperature | 0.05 |
| Optimiser | Adam, learning rate 0.005, weight decay 1e-6 |
| Batch size | 256 |
| Epochs | 8, hard negatives from epoch 3 |

Training is deterministic: fixed seeds, `torch.use_deterministic_algorithms`,
one thread, and a single-threaded index build. The test suite checks that two
runs produce identical item vectors.

### User-tower options

Four options change how the user tower reads history, one changes the loss
and one adds item features. Each is a config field whose default is the model
above, so existing configs, artifacts and report hashes are unchanged:

| Field | Values | What it does |
|---|---|---|
| `pooling` | `mean`, `position`, `attention` | `position` learns one weight per history position (most recent first) and pools with their softmax, so recent items can count more than old ones; `attention` runs one pre-norm transformer layer (`attention_heads` heads, learned position embeddings) over the history and reads it at the most recent position |
| `history_space` | `id`, `item` | `item` pools the item tower's output vectors, the space candidates are searched in, instead of the raw id embedding |
| `residual` | `false`, `true` | adds the pooled history, times a learned scale, to the user tower's output before normalising (needs `item`) |
| `softmax` | `sampled`, `full` | `full` scores every item in the catalog instead of in-batch negatives |
| `item_tokens` | a JSON path, or empty | the item tower averages an embedding of each item's property tokens alongside its id and category |

They came from a diagnosis on the RetailRocket validation split. A third of
the positives (32.6%) are items already in the user's history. ALS found 95.5%
of those in its top 100, the two-tower model 88.7%. The gap also grew with
history length: 2.6 points of Recall@100 for users with one prior item, 7.6
points for users with 20 or more. Mean pooling dilutes long histories, and an
id-embedding average sits in a different space from the items it is matched
against.

Recency weighting answers the first, and pooling item vectors with a residual
answers the second: with the residual, a user whose history is a few items
starts out near those items and the MLP learns how far to move away. On that
validation split ([tuning](retailrocket.md#tuning)), recency weighting alone
lifted Recall@100 from 0.647 to 0.677, the item-space residual alone to 0.681,
and both together to 0.709. Full softmax over the 4,174 items changed nothing
(0.647).

The same diagnosis on the new model shows where the gain came from:

| Validation | ALS | Two-tower, mean of ids | Two-tower, new tower |
|---|---:|---:|---:|
| Repeat positives found in the top 100 | 95.5% | 88.7% | 93.9% |
| New positives found in the top 100 | 56.5% | 53.1% | 59.8% |
| Recall@100, 1 prior item (1,517 requests) | 0.751 | 0.725 | 0.784 |
| Recall@100, 2–4 prior items (4,893) | 0.817 | 0.789 | 0.838 |
| Recall@100, 5–19 prior items (5,838) | 0.800 | 0.738 | 0.806 |
| Recall@100, 20 or more (2,897) | 0.526 | 0.451 | 0.558 |

It now finds more new items than ALS and leads it in every history band. It
still finds slightly fewer repeats.

**Attention and item properties did not help.** Two further changes were
the obvious next steps, and I built both and measured them on the same
validation split. Attention lets the tower weigh history items by each
other, not only by position. Property tokens give the item tower something
beyond an id and a category: RetailRocket hashes every property value except
the category, but a hashed value shared by several items still says they have
something in common. `python -m ranker.data.item_tokens` takes each item's
earliest value of each property, as the catalog does for the category, splits
values into tokens, keeps those on 5 to 50% of the items and caps each item at
64, rarest first: 6,022 tokens, 47 per item at the median, for 4,022 of the
4,174 items.

| Validation | Recall@100 | NDCG@10 (95% CI) | Fit |
|---|---:|---|---:|
| Position weights (the configured model) | **0.709** | 0.241 [0.236, 0.246] | 79 s |
| Attention, one layer, two heads | 0.700 | 0.235 [0.230, 0.240] | 134 s |
| Attention, 50 items of history | 0.697 | 0.237 [0.232, 0.242] | 199 s |
| Attention, 16 epochs | 0.697 | 0.245 [0.240, 0.249] | 254 s |
| Attention, 16 epochs, learning rate 0.003 | 0.694 | 0.245 [0.240, 0.250] | 248 s |
| Attention, four heads | 0.699 | 0.238 [0.233, 0.243] | 139 s |
| Attention without the residual | 0.689 | 0.206 [0.201, 0.210] | 129 s |
| Position weights with property tokens | 0.708 | 0.240 [0.235, 0.245] | 280 s |
| Attention with property tokens | 0.700 | 0.238 [0.233, 0.243] | 314 s |

Every attention variant finds fewer of the positives in its top 100 than
position weights, which is the measure retrieval is chosen on. Trained
longer, it orders its top 10 slightly better (NDCG@10 0.245 against 0.241),
with overlapping intervals; the ranker re-orders those candidates anyway. A
history in this data is short and mostly recent views of related items, and
the position weights already capture how much recency matters; what attention
adds, items weighed by each other, has little to work with here, and it costs
1.7 to 3.2 times the training time. Property tokens leave Recall@100 level
(0.708 against 0.709) and raise top-10 catalog coverage slightly (0.979
against 0.974). The subset keeps only items with enough events, so few test
positives are items the id embedding has not learned; tokens would matter
more for new items, which this split barely has. Both options stay available
and tested, and the configured model is unchanged.

The RetailRocket configs use `position`, `item` and the residual; the
synthetic configs keep the defaults.

Serving mirrors each option in NumPy: the artifact stores the position
weights or the attention layer, the item-tower vector of every history token
and the residual scale, and loads older artifacts without them. A history
longer than the position weights or embeddings is cut to their length.
Property tokens need nothing at serving time, because item vectors are
computed when the artifact is built. The parity check covers every
combination.

### Why PyTorch for training and NumPy for serving

Autograd, embedding layers and an optimiser make the training loop short and
standard, so PyTorch is the obvious choice for training. Serving needs only
the user tower's forward pass: a mean, three lookups, two small matrix
multiplications and a normalisation. Running that in NumPy keeps PyTorch, and
its size and start-up cost, out of the serving image.

The cost of two implementations is the risk that they disagree. I handle that
with a parity check: at every artifact build, 256 random inputs go through both
towers, and the build fails if any output differs by more than 1e-5. The
current artifact matches within 9e-8. The same check runs in the test suite.

## Index

The item vectors go into a faiss `IndexHNSWFlat` with inner product as the
metric. Because vectors are unit length, inner product is cosine similarity.

| Setting | Value | Effect |
|---|---|---|
| `M` | 32 | Graph degree: memory and recall |
| `efConstruction` | 200 | Build quality |
| `efSearch` | 128 | Query breadth: recall against latency |

On the synthetic catalog the index returns 99.9% of the exact top 100. The
build is single-threaded so the index is identical across runs.

## Artifact

`python -m ranker.training.build_retrieval` trains on the whole snapshot,
including held-out users, and writes:

```
artifacts/retrieval/two_tower-72ec1719-cf6e3d0d/
  manifest.json      version, snapshot id, config hash, training range, losses, checksums
  vocab.json         catalog order and the tower's vocabularies
  item_vectors.npy   one row per catalog item
  index.faiss        HNSW index over item_vectors
  user_tower.npz     NumPy weights for the user tower
  histories.npz      each user's last 20 items, in CSR form
artifacts/retrieval/LATEST
```

The version combines the snapshot id and the config hash, so it identifies
exactly what the model was trained on and how. The manifest stores a SHA-256
for every file. `load` recomputes all of them and raises `ArtifactError` on any
mismatch; the API then logs the error and serves popularity rather than a
damaged model.

## Serving

`Retriever.retrieve(user_id, context, n)` looks up the user's stored history,
runs the NumPy user tower with the request's surface, locale and device,
searches the index, and returns `(item_id, cosine)` pairs. A user with no
stored history gets `None`, and the pipeline serves popularity with
`no_history`. See the [serving guide](serving.md) for the rest of the path.

The stored history is as of the last artifact build. When the online feature
store is enabled, the pipeline passes the user's current history from Redis
instead, so a new click changes the next retrieval and a user who arrived
after the build is retrieved from their first positive event. See
[Online features](features.md).

## Results

Test split, synthetic data, 807 requests. Full tables in
[`reports/retrieval.md`](../reports/retrieval.md).

| Model | Recall@100 | Recall@10 | NDCG@10 | Rerank NDCG@10 | Coverage@10 |
|---|---:|---:|---:|---:|---:|
| Global popularity | 0.796 | 0.368 | 0.202 | 0.426 | 0.025 |
| Context popularity | 0.765 | 0.376 | 0.203 | 0.440 | 0.068 |
| ALS | 0.812 | 0.569 | 0.426 | 0.708 | 0.808 |
| Two-tower | 0.903 | 0.618 | 0.445 | 0.687 | 0.608 |

Two-tower leads on Recall@100, the metric retrieval exists for, by 13.6% over
popularity and 11.3% over ALS. Across training seeds 1, 2 and 3 its
Recall@100 was 0.910, 0.917 and 0.913, so the lead is not a lucky
initialisation.

ALS is better at re-ordering the shown slate and covers more of the catalog.
On the 37 cold-start requests, two-tower has the higher Recall@100 (0.865
against 0.811) while ALS has the higher NDCG@10 (0.458 against 0.351), with
wide intervals at that sample size. These are reasons to keep ALS in the
evaluation, and they are the kind of signal a learned ranker over the
retrieved candidates would use.

## Limitations

- The synthetic data has a strong category structure that any personalised
  model can exploit. On RetailRocket, with both models tuned on the
  validation split, the two-tower model is level with ALS on Recall@100
  (0.717 against 0.712, +0.6% [+0.0%, +1.1%]) and ahead on NDCG@10 (0.264
  against 0.237), far from the 10% lead the gate asks for; see
  [Real-data evaluation](retailrocket.md).
- The user tower sees only the last 20 items and three context fields, and
  weights history by position only, not by which items appear together. An
  attention-based sequence model is not built.
- Pooling history in item space runs the item tower over the whole
  vocabulary in every training batch, so a fit takes 79 s on RetailRocket
  against 15 s with id pooling. With a much larger catalog this would need
  sampling. Item
  features beyond category, and user features such as tenure or price
  sensitivity, are not used yet.
- Histories are static between builds, as described above.
- Scores are cosine similarities mapped to [0, 1], not calibrated
  probabilities.
