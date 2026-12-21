# Evaluation report

- Snapshot `875cd581f131b813` (1,683,829 events, 2015-05-03 to 2015-09-18)
- Config `0d7c0c0be31191c1`
- Label maturity 99.7%, attribution rate 97.6%, catalog 4,174 items, 909 cold-start users held out

## val / all

16,743 requests with a positive, 90.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4728 | – | – | – |
| random | 0.0011 [0.0008, 0.0015] | 0.0024 | 0.0239 | 0.0024 | 0.0013 | 0.4729 | 1.0000 | 3.1379 | – |
| global_popularity | 0.0163 [0.0146, 0.0178] | 0.0299 | 0.1250 | 0.0299 | 0.0154 | 0.4916 | 0.0024 | 2.4464 | – |
| context_popularity | 0.0163 [0.0146, 0.0178] | 0.0299 | 0.1250 | 0.0299 | 0.0154 | 0.4916 | 0.0024 | 2.4464 | – |
| als | 0.2226 [0.2172, 0.2275] | 0.3879 | 0.6923 | 0.3879 | 0.1846 | 0.8406 | 0.9106 | 0.9370 | – |
| two_tower | 0.2413 [0.2364, 0.2464] | 0.4171 | 0.7092 | 0.4171 | 0.1984 | 0.8610 | 0.9739 | 0.7847 | 0.9994 |

## test / all

16,564 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4748 | – | – | – |
| random | 0.0008 [0.0005, 0.0012] | 0.0019 | 0.0237 | 0.0019 | 0.0011 | 0.4704 | 1.0000 | 3.1385 | – |
| global_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| als | 0.2366 [0.2304, 0.2414] | 0.4081 | 0.7125 | 0.4081 | 0.1962 | 0.8547 | 0.8991 | 0.9923 | – |
| two_tower | 0.2640 [0.2584, 0.2694] | 0.4414 | 0.7165 | 0.4415 | 0.2197 | 0.8683 | 0.9578 | 0.8484 | 0.9994 |

## test / warm

15,773 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4749 | – | – | – |
| random | 0.0009 [0.0005, 0.0012] | 0.0020 | 0.0237 | 0.0020 | 0.0011 | 0.4697 | 1.0000 | 3.1386 | – |
| global_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| als | 0.2356 [0.2297, 0.2403] | 0.4063 | 0.7098 | 0.4063 | 0.1955 | 0.8538 | 0.8924 | 1.0012 | – |
| two_tower | 0.2630 [0.2574, 0.2682] | 0.4395 | 0.7146 | 0.4396 | 0.2190 | 0.8675 | 0.9552 | 0.8563 | 0.9994 |

## test / cold_user

791 requests with a positive, 91.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4723 | – | – | – |
| random | 0.0004 [0.0000, 0.0013] | 0.0013 | 0.0240 | 0.0013 | 0.0007 | 0.4841 | 0.8517 | 3.1375 | – |
| global_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| als | 0.2561 [0.2309, 0.2787] | 0.4437 | 0.7661 | 0.4437 | 0.2116 | 0.8743 | 0.2856 | 0.8145 | – |
| two_tower | 0.2831 [0.2612, 0.3068] | 0.4791 | 0.7535 | 0.4791 | 0.2338 | 0.8843 | 0.3618 | 0.6897 | 0.9996 |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| als | recall@100 | test / all | 0.7125 | global_popularity (0.1488) | +378.9% [+363.0%, +398.2%] | +0.0% | PASS |
| two_tower | recall@100 | test / all | 0.7165 | global_popularity (0.1488) | +381.5% [+366.9%, +399.7%] | +10.0% | PASS |
| two_tower | recall@100 | test / all | 0.7165 | als (0.7125) | +0.6% [+0.0%, +1.1%] | +10.0% | FAIL |

`logged_order` is the slate in the order it was shown. Models with history fall back to context popularity for requests without it.
