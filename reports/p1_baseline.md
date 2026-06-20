# P1 baseline report

- Snapshot `72ec17199eae1dcc` (62,925 events, 2026-05-01 to 2026-05-31)
- Config `bf049de42204558c`
- Label maturity 96.3%, attribution rate 100.0%, catalog 400 items, 26 cold-start users held out

## val / all (783 requests with a positive)

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4394 | – | – |
| random | 0.0083 [0.0042, 0.0132] | 0.0179 | 0.2733 | 0.0179 | 0.0115 | 0.4458 | 1.0000 | 2.9196 |
| global_popularity | 0.2155 [0.1936, 0.2340] | 0.3985 | 0.8059 | 0.3985 | 0.1787 | 0.4409 | 0.0250 | 3.3219 |
| context_popularity | 0.2249 [0.2022, 0.2462] | 0.4138 | 0.8110 | 0.4138 | 0.1828 | 0.4618 | 0.0675 | 3.2576 |

## test / all (807 requests with a positive)

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4263 | – | – |
| random | 0.0076 [0.0041, 0.0111] | 0.0198 | 0.2540 | 0.0198 | 0.0094 | 0.4256 | 1.0000 | 2.9308 |
| global_popularity | 0.2026 [0.1831, 0.2246] | 0.3680 | 0.7856 | 0.3680 | 0.1700 | 0.4247 | 0.0250 | 3.3219 |
| context_popularity | 0.2039 [0.1825, 0.2255] | 0.3742 | 0.7584 | 0.3742 | 0.1678 | 0.4432 | 0.0700 | 3.1950 |

## test / warm (758 requests with a positive)

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4235 | – | – |
| random | 0.0070 [0.0038, 0.0116] | 0.0185 | 0.2533 | 0.0185 | 0.0090 | 0.4243 | 1.0000 | 2.9314 |
| global_popularity | 0.2020 [0.1824, 0.2231] | 0.3668 | 0.7876 | 0.3668 | 0.1697 | 0.4245 | 0.0250 | 3.3219 |
| context_popularity | 0.2040 [0.1806, 0.2246] | 0.3707 | 0.7652 | 0.3707 | 0.1691 | 0.4443 | 0.0700 | 3.1937 |

## test / cold_user (49 requests with a positive)

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4691 | – | – |
| random | 0.0181 [0.0000, 0.0464] | 0.0408 | 0.2653 | 0.0408 | 0.0163 | 0.4462 | 0.7100 | 2.9213 |
| global_popularity | 0.2120 [0.1382, 0.2897] | 0.3878 | 0.7551 | 0.3878 | 0.1741 | 0.4292 | 0.0250 | 3.3219 |
| context_popularity | 0.2021 [0.1394, 0.2816] | 0.4286 | 0.6531 | 0.4286 | 0.1475 | 0.4251 | 0.0600 | 3.2158 |

`logged_order` is the slate as it was shown, so its rerank NDCG is the bar a P3 ranker must clear on the same impressions.
