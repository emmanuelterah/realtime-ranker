# Evaluation report

- Snapshot `875cd581f131b813` (1,683,829 events, 2015-05-03 to 2015-09-18)
- Config `ebb8c9615c7760fc`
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
| two_tower | 0.2093 [0.2041, 0.2142] | 0.3563 | 0.6471 | 0.3564 | 0.1755 | 0.8316 | 0.9451 | 0.9806 | 0.9979 |

## test / all

16,564 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4748 | – | – | – |
| random | 0.0008 [0.0005, 0.0012] | 0.0019 | 0.0237 | 0.0019 | 0.0011 | 0.4704 | 1.0000 | 3.1385 | – |
| global_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| als | 0.2366 [0.2304, 0.2414] | 0.4081 | 0.7125 | 0.4081 | 0.1962 | 0.8547 | 0.8991 | 0.9923 | – |
| two_tower | 0.2303 [0.2240, 0.2357] | 0.3809 | 0.6569 | 0.3809 | 0.1945 | 0.8429 | 0.9360 | 1.0499 | 0.9978 |

## test / warm

15,773 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4749 | – | – | – |
| random | 0.0009 [0.0005, 0.0012] | 0.0020 | 0.0237 | 0.0020 | 0.0011 | 0.4697 | 1.0000 | 3.1386 | – |
| global_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| als | 0.2356 [0.2297, 0.2403] | 0.4063 | 0.7098 | 0.4063 | 0.1955 | 0.8538 | 0.8924 | 1.0012 | – |
| two_tower | 0.2282 [0.2228, 0.2334] | 0.3776 | 0.6529 | 0.3777 | 0.1927 | 0.8414 | 0.9327 | 1.0581 | 0.9979 |

## test / cold_user

791 requests with a positive, 91.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4723 | – | – | – |
| random | 0.0004 [0.0000, 0.0013] | 0.0013 | 0.0240 | 0.0013 | 0.0007 | 0.4841 | 0.8517 | 3.1375 | – |
| global_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| als | 0.2561 [0.2309, 0.2787] | 0.4437 | 0.7661 | 0.4437 | 0.2116 | 0.8743 | 0.2856 | 0.8145 | – |
| two_tower | 0.2723 [0.2451, 0.2941] | 0.4463 | 0.7383 | 0.4463 | 0.2299 | 0.8726 | 0.2980 | 0.8854 | 0.9977 |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| als | recall@100 | test / all | 0.7125 | global_popularity (0.1488) | +378.9% [+363.0%, +398.2%] | +0.0% | PASS |
| two_tower | recall@100 | test / all | 0.6569 | global_popularity (0.1488) | +341.5% [+326.4%, +358.9%] | +10.0% | PASS |
| two_tower | recall@100 | test / all | 0.6569 | als (0.7125) | -7.8% [-8.5%, -7.2%] | +10.0% | FAIL |

`logged_order` is the slate in the order it was shown. Models with history fall back to context popularity for requests without it.
