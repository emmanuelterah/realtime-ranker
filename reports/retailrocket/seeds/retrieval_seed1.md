# Evaluation report

- Snapshot `875cd581f131b813` (1,683,829 events, 2015-05-03 to 2015-09-18)
- Config `d5175ce822f05800`
- Label maturity 99.7%, attribution rate 97.6%, catalog 4,174 items, 909 cold-start users held out

## val / all

16,743 requests with a positive, 90.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4728 | – | – | – |
| random | 0.0011 [0.0008, 0.0015] | 0.0024 | 0.0239 | 0.0024 | 0.0013 | 0.4729 | 1.0000 | 3.1379 | – |
| global_popularity | 0.0163 [0.0146, 0.0178] | 0.0299 | 0.1250 | 0.0299 | 0.0154 | 0.4916 | 0.0024 | 2.4464 | – |
| context_popularity | 0.0163 [0.0146, 0.0178] | 0.0299 | 0.1250 | 0.0299 | 0.0154 | 0.4916 | 0.0024 | 2.4464 | – |
| als | 0.2220 [0.2169, 0.2268] | 0.3890 | 0.6938 | 0.3891 | 0.1834 | 0.8389 | 0.9138 | 0.9341 | – |
| two_tower | 0.2086 [0.2039, 0.2134] | 0.3553 | 0.6480 | 0.3554 | 0.1749 | 0.8339 | 0.9406 | 1.0145 | 0.9971 |

## test / all

16,564 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4748 | – | – | – |
| random | 0.0008 [0.0005, 0.0012] | 0.0019 | 0.0237 | 0.0019 | 0.0011 | 0.4704 | 1.0000 | 3.1385 | – |
| global_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| als | 0.2375 [0.2322, 0.2424] | 0.4099 | 0.7110 | 0.4099 | 0.1968 | 0.8541 | 0.9025 | 0.9862 | – |
| two_tower | 0.2320 [0.2261, 0.2374] | 0.3796 | 0.6526 | 0.3797 | 0.1971 | 0.8400 | 0.9341 | 1.0468 | 0.9979 |

## test / warm

15,773 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4749 | – | – | – |
| random | 0.0009 [0.0005, 0.0012] | 0.0020 | 0.0237 | 0.0020 | 0.0011 | 0.4697 | 1.0000 | 3.1386 | – |
| global_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| als | 0.2365 [0.2303, 0.2410] | 0.4078 | 0.7085 | 0.4078 | 0.1961 | 0.8530 | 0.8984 | 0.9944 | – |
| two_tower | 0.2305 [0.2254, 0.2364] | 0.3768 | 0.6492 | 0.3769 | 0.1960 | 0.8385 | 0.9298 | 1.0553 | 0.9979 |

## test / cold_user

791 requests with a positive, 91.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4723 | – | – | – |
| random | 0.0004 [0.0000, 0.0013] | 0.0013 | 0.0240 | 0.0013 | 0.0007 | 0.4841 | 0.8517 | 3.1375 | – |
| global_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| als | 0.2588 [0.2343, 0.2804] | 0.4513 | 0.7623 | 0.4513 | 0.2114 | 0.8764 | 0.2892 | 0.8214 | – |
| two_tower | 0.2611 [0.2361, 0.2823] | 0.4349 | 0.7193 | 0.4349 | 0.2190 | 0.8691 | 0.2920 | 0.8774 | 0.9986 |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| als | recall@100 | test / all | 0.7110 | global_popularity (0.1488) | +377.9% [+362.2%, +396.5%] | +0.0% | PASS |
| two_tower | recall@100 | test / all | 0.6526 | global_popularity (0.1488) | +338.6% [+323.5%, +356.2%] | +10.0% | PASS |
| two_tower | recall@100 | test / all | 0.6526 | als (0.7110) | -8.2% [-8.8%, -7.6%] | +10.0% | FAIL |

`logged_order` is the slate in the order it was shown. Models with history fall back to context popularity for requests without it.
