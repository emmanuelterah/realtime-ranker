# Evaluation report

- Snapshot `72ec17199eae1dcc` (62,925 events, 2026-05-01 to 2026-05-31)
- Config `c0cf7a61e6f09bbd`
- Label maturity 96.3%, attribution rate 100.0%, catalog 400 items, 24 cold-start users held out

## val / all

804 requests with a positive, 99.9% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4385 | – | – | – |
| random | 0.0077 [0.0036, 0.0119] | 0.0162 | 0.2649 | 0.0162 | 0.0109 | 0.4380 | 1.0000 | 2.9213 | – |
| global_popularity | 0.2200 [0.1987, 0.2419] | 0.4017 | 0.7998 | 0.4017 | 0.1830 | 0.4426 | 0.0250 | 3.3219 | – |
| context_popularity | 0.2262 [0.2068, 0.2451] | 0.4204 | 0.8035 | 0.4204 | 0.1823 | 0.4579 | 0.0650 | 3.2582 | – |
| als | 0.4903 [0.4605, 0.5197] | 0.6306 | 0.8097 | 0.6306 | 0.4535 | 0.7331 | 0.8225 | 1.3563 | – |
| two_tower | 0.4652 [0.4360, 0.4919] | 0.6505 | 0.9154 | 0.6505 | 0.4191 | 0.6974 | 0.6150 | 1.7547 | 0.9979 |

## test / all

807 requests with a positive, 100.0% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4263 | – | – | – |
| random | 0.0076 [0.0041, 0.0111] | 0.0198 | 0.2540 | 0.0198 | 0.0094 | 0.4256 | 1.0000 | 2.9308 | – |
| global_popularity | 0.2023 [0.1827, 0.2242] | 0.3680 | 0.7955 | 0.3680 | 0.1700 | 0.4260 | 0.0250 | 3.3219 | – |
| context_popularity | 0.2033 [0.1843, 0.2246] | 0.3755 | 0.7646 | 0.3755 | 0.1667 | 0.4402 | 0.0675 | 3.2223 | – |
| als | 0.4258 [0.3979, 0.4529] | 0.5688 | 0.8116 | 0.5688 | 0.3913 | 0.7077 | 0.8075 | 1.4108 | – |
| two_tower | 0.4446 [0.4186, 0.4738] | 0.6183 | 0.9033 | 0.6183 | 0.4032 | 0.6868 | 0.6075 | 1.6488 | 0.9987 |

## test / warm

770 requests with a positive, 100.0% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4251 | – | – | – |
| random | 0.0075 [0.0041, 0.0114] | 0.0195 | 0.2532 | 0.0195 | 0.0094 | 0.4277 | 1.0000 | 2.9313 | – |
| global_popularity | 0.2018 [0.1793, 0.2247] | 0.3688 | 0.7948 | 0.3688 | 0.1692 | 0.4251 | 0.0250 | 3.3219 | – |
| context_popularity | 0.2045 [0.1814, 0.2271] | 0.3792 | 0.7675 | 0.3792 | 0.1673 | 0.4408 | 0.0675 | 3.2230 | – |
| als | 0.4243 [0.3963, 0.4568] | 0.5675 | 0.8117 | 0.5675 | 0.3898 | 0.7083 | 0.8075 | 1.4193 | – |
| two_tower | 0.4490 [0.4199, 0.4777] | 0.6208 | 0.9052 | 0.6208 | 0.4082 | 0.6923 | 0.6050 | 1.6272 | 0.9987 |

## test / cold_user

37 requests with a positive, 100.0% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4520 | – | – | – |
| random | 0.0116 [0.0000, 0.0349] | 0.0270 | 0.2703 | 0.0270 | 0.0109 | 0.3833 | 0.6025 | 2.9205 | – |
| global_popularity | 0.2123 [0.1020, 0.3190] | 0.3514 | 0.8108 | 0.3514 | 0.1860 | 0.4444 | 0.0250 | 3.3219 | – |
| context_popularity | 0.1787 [0.0742, 0.2774] | 0.2973 | 0.7027 | 0.2973 | 0.1547 | 0.4292 | 0.0650 | 3.2084 | – |
| als | 0.4578 [0.3241, 0.5593] | 0.5946 | 0.8108 | 0.5946 | 0.4221 | 0.6956 | 0.3375 | 1.2330 | – |
| two_tower | 0.3511 [0.2148, 0.4706] | 0.5676 | 0.8649 | 0.5676 | 0.2995 | 0.5727 | 0.2000 | 2.0975 | 0.9989 |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| als | recall@100 | test / all | 0.8116 | global_popularity (0.7955) | +2.0% [-1.2%, +5.8%] | +0.0% | PASS |
| two_tower | recall@100 | test / all | 0.9033 | global_popularity (0.7955) | +13.6% [+9.7%, +17.2%] | +10.0% | PASS |
| two_tower | recall@100 | test / all | 0.9033 | als (0.8116) | +11.3% [+7.9%, +14.4%] | +10.0% | PASS |

`logged_order` is the slate in the order it was shown. Models with history fall back to context popularity for requests without it.
