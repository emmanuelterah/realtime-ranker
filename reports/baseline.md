# Evaluation report

- Snapshot `72ec17199eae1dcc` (62,925 events, 2026-05-01 to 2026-05-31)
- Config `e1c6a367c72684ba`
- Label maturity 96.3%, attribution rate 100.0%, catalog 400 items, 24 cold-start users held out

## val / all

804 requests with a positive, 99.9% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4385 | – | – | – |
| random | 0.0077 [0.0036, 0.0119] | 0.0162 | 0.2649 | 0.0162 | 0.0109 | 0.4380 | 1.0000 | 2.9213 | – |
| global_popularity | 0.2200 [0.1987, 0.2419] | 0.4017 | 0.7998 | 0.4017 | 0.1830 | 0.4426 | 0.0250 | 3.3219 | – |
| context_popularity | 0.2262 [0.2068, 0.2451] | 0.4204 | 0.8035 | 0.4204 | 0.1823 | 0.4579 | 0.0650 | 3.2582 | – |

## test / all

807 requests with a positive, 100.0% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4263 | – | – | – |
| random | 0.0076 [0.0041, 0.0111] | 0.0198 | 0.2540 | 0.0198 | 0.0094 | 0.4256 | 1.0000 | 2.9308 | – |
| global_popularity | 0.2023 [0.1827, 0.2242] | 0.3680 | 0.7955 | 0.3680 | 0.1700 | 0.4260 | 0.0250 | 3.3219 | – |
| context_popularity | 0.2033 [0.1843, 0.2246] | 0.3755 | 0.7646 | 0.3755 | 0.1667 | 0.4402 | 0.0675 | 3.2223 | – |

## test / warm

770 requests with a positive, 100.0% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4251 | – | – | – |
| random | 0.0075 [0.0041, 0.0114] | 0.0195 | 0.2532 | 0.0195 | 0.0094 | 0.4277 | 1.0000 | 2.9313 | – |
| global_popularity | 0.2018 [0.1793, 0.2247] | 0.3688 | 0.7948 | 0.3688 | 0.1692 | 0.4251 | 0.0250 | 3.3219 | – |
| context_popularity | 0.2045 [0.1814, 0.2271] | 0.3792 | 0.7675 | 0.3792 | 0.1673 | 0.4408 | 0.0675 | 3.2230 | – |

## test / cold_user

37 requests with a positive, 100.0% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4520 | – | – | – |
| random | 0.0116 [0.0000, 0.0349] | 0.0270 | 0.2703 | 0.0270 | 0.0109 | 0.3833 | 0.6025 | 2.9205 | – |
| global_popularity | 0.2123 [0.1020, 0.3190] | 0.3514 | 0.8108 | 0.3514 | 0.1860 | 0.4444 | 0.0250 | 3.3219 | – |
| context_popularity | 0.1787 [0.0742, 0.2774] | 0.2973 | 0.7027 | 0.2973 | 0.1547 | 0.4292 | 0.0650 | 3.2084 | – |

`logged_order` is the slate in the order it was shown. Models with history fall back to context popularity for requests without it.
