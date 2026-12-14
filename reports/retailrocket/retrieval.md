# Evaluation report

- Snapshot `875cd581f131b813` (1,683,829 events, 2015-05-03 to 2015-09-18)
- Config `c0cf7a61e6f09bbd`
- Label maturity 99.7%, attribution rate 97.6%, catalog 4,174 items, 909 cold-start users held out

## val / all

16,743 requests with a positive, 90.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4728 | – | – | – |
| random | 0.0011 [0.0008, 0.0015] | 0.0024 | 0.0239 | 0.0024 | 0.0013 | 0.4729 | 1.0000 | 3.1379 | – |
| global_popularity | 0.0163 [0.0146, 0.0178] | 0.0299 | 0.1250 | 0.0299 | 0.0154 | 0.4916 | 0.0024 | 2.4464 | – |
| context_popularity | 0.0163 [0.0146, 0.0178] | 0.0299 | 0.1250 | 0.0299 | 0.0154 | 0.4916 | 0.0024 | 2.4464 | – |
| als | 0.1258 [0.1217, 0.1293] | 0.2262 | 0.6023 | 0.2263 | 0.1089 | 0.8123 | 0.3618 | 1.0163 | – |
| two_tower | 0.2119 [0.2068, 0.2169] | 0.3510 | 0.6281 | 0.3511 | 0.1795 | 0.8250 | 0.9423 | 1.1041 | 0.9920 |

## test / all

16,564 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4748 | – | – | – |
| random | 0.0008 [0.0005, 0.0012] | 0.0019 | 0.0237 | 0.0019 | 0.0011 | 0.4704 | 1.0000 | 3.1385 | – |
| global_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| als | 0.1398 [0.1353, 0.1440] | 0.2479 | 0.6099 | 0.2480 | 0.1199 | 0.8236 | 0.3534 | 1.0616 | – |
| two_tower | 0.2327 [0.2275, 0.2386] | 0.3788 | 0.6451 | 0.3789 | 0.1973 | 0.8372 | 0.9334 | 1.1496 | 0.9930 |

## test / warm

15,773 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4749 | – | – | – |
| random | 0.0009 [0.0005, 0.0012] | 0.0020 | 0.0237 | 0.0020 | 0.0011 | 0.4697 | 1.0000 | 3.1386 | – |
| global_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| als | 0.1386 [0.1338, 0.1418] | 0.2465 | 0.6065 | 0.2466 | 0.1186 | 0.8221 | 0.3500 | 1.0659 | – |
| two_tower | 0.2311 [0.2258, 0.2366] | 0.3761 | 0.6413 | 0.3762 | 0.1959 | 0.8353 | 0.9284 | 1.1576 | 0.9932 |

## test / cold_user

791 requests with a positive, 91.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4723 | – | – | – |
| random | 0.0004 [0.0000, 0.0013] | 0.0013 | 0.0240 | 0.0013 | 0.0007 | 0.4841 | 0.8517 | 3.1375 | – |
| global_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| als | 0.1653 [0.1457, 0.1829] | 0.2769 | 0.6776 | 0.2769 | 0.1453 | 0.8543 | 0.1485 | 0.9745 | – |
| two_tower | 0.2653 [0.2403, 0.2866] | 0.4324 | 0.7206 | 0.4324 | 0.2246 | 0.8750 | 0.2928 | 0.9892 | 0.9928 |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| als | recall@100 | test / all | 0.6099 | global_popularity (0.1488) | +309.9% [+296.5%, +325.4%] | +0.0% | PASS |
| two_tower | recall@100 | test / all | 0.6451 | global_popularity (0.1488) | +333.6% [+320.4%, +351.1%] | +10.0% | PASS |
| two_tower | recall@100 | test / all | 0.6451 | als (0.6099) | +5.8% [+4.7%, +6.8%] | +10.0% | FAIL |

`logged_order` is the slate in the order it was shown. Models with history fall back to context popularity for requests without it.
