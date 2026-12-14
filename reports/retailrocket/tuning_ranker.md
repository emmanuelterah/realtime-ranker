# Ranker tuning on the validation split

Held-out NDCG@10 over each request's 100 two-tower candidates, by number of
trees, from `scripts/ranker_rounds.py` on snapshot `875cd581f131b813`: the
ranker's training window before the validation split, cut into 5 contiguous
blocks, each held out in turn, averaged over seeds 13, 1 and 2. Candidates
come from the tuned two-tower settings in `configs/retailrocket/ranking.yaml`.
`ranker.n_estimators` does not affect the curve; `--trees` sets its length.

## 31 leaves (the configured value)

```
uv run python scripts/ranker_rounds.py --root data/retailrocket/offline \
  --catalog data/retailrocket/catalog.json --config configs/retailrocket/ranking.yaml \
  --split val --trees 400
```

```
43,014 requests, 5 blocks, seeds [13, 1, 2]
trees  NDCG@10
    1  0.6270
   10  0.6429
   20  0.6438
   40  0.6453
   60  0.6461
   80  0.6467
  100  0.6477
  120  0.6484
  150  0.6488
  200  0.6491
  300  0.6491
smoothed maximum 0.6493 at 226 trees
within 0.001 of it: 117 to 395 trees
```

## 63 leaves

```
uv run python scripts/ranker_rounds.py --root data/retailrocket/offline \
  --catalog data/retailrocket/catalog.json --config configs/retailrocket/ranking.yaml \
  --split val --trees 300 --set ranker.num_leaves=63
```

```
43,014 requests, 5 blocks, seeds [13, 1, 2]
trees  NDCG@10
    1  0.6306
   10  0.6444
   20  0.6452
   40  0.6461
   60  0.6470
   80  0.6479
  100  0.6483
  120  0.6485
  150  0.6486
  200  0.6487
  300  0.6483
smoothed maximum 0.6487 at 210 trees
within 0.001 of it: 73 to 295 trees
```

## ALS candidates, 31 leaves

The same curve with the ranker re-ordering tuned ALS candidates instead of
two-tower ones. NDCG@10 here is measured within a different candidate set, so
its level is not comparable with the curves above; only its shape is used.

```
uv run python scripts/ranker_rounds.py --root data/retailrocket/offline \
  --catalog data/retailrocket/catalog.json --config configs/retailrocket/ranking.yaml \
  --split val --trees 400 --source als
```

```
43,014 requests, als candidates, 5 blocks, seeds [13, 1, 2]
trees  NDCG@10
    1  0.5666
   10  0.5904
   20  0.5910
   40  0.5929
   60  0.5938
   80  0.5952
  100  0.5960
  120  0.5967
  150  0.5974
  200  0.5977
  300  0.5979
smoothed maximum 0.5980 at 236 trees
within 0.001 of it: 126 to 395 trees
```

Each run took 47 to 50 minutes on two cores. The chosen setting is 31 leaves
and 150 trees, which lies inside the near-maximum range for both candidate
sources, so the two rankers are compared at the same setting.
