# Evaluation report

- Snapshot `72ec17199eae1dcc` (62,925 events, 2026-05-01 to 2026-05-31)
- Config `327e660f9a94a78d`
- Label maturity 96.3%, attribution rate 100.0%, catalog 400 items, 24 cold-start users held out

## val / all

804 requests with a positive, 99.9% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4385 | – | – | – |
| global_popularity | 0.2200 [0.1987, 0.2419] | 0.4017 | 0.7998 | 0.4017 | 0.1830 | 0.4426 | 0.0250 | 3.3219 | – |
| context_popularity | 0.2262 [0.2068, 0.2451] | 0.4204 | 0.8035 | 0.4204 | 0.1823 | 0.4579 | 0.0650 | 3.2582 | – |
| two_tower | 0.4652 [0.4360, 0.4919] | 0.6505 | 0.9154 | 0.6505 | 0.4191 | 0.6974 | 0.6150 | 1.7547 | 0.9979 |
| ranker | 0.5384 [0.5099, 0.5660] | 0.7102 | 0.9154 | 0.7102 | 0.4959 | 0.7317 | 0.5725 | 1.5661 | – |

## test / all

807 requests with a positive, 100.0% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4263 | – | – | – |
| global_popularity | 0.2023 [0.1827, 0.2242] | 0.3680 | 0.7955 | 0.3680 | 0.1700 | 0.4260 | 0.0250 | 3.3219 | – |
| context_popularity | 0.2033 [0.1843, 0.2246] | 0.3755 | 0.7646 | 0.3755 | 0.1667 | 0.4402 | 0.0675 | 3.2223 | – |
| two_tower | 0.4446 [0.4186, 0.4738] | 0.6183 | 0.9033 | 0.6183 | 0.4032 | 0.6868 | 0.6075 | 1.6488 | 0.9987 |
| ranker | 0.4980 [0.4678, 0.5245] | 0.6815 | 0.9033 | 0.6815 | 0.4510 | 0.7207 | 0.6125 | 1.4377 | – |

## test / warm

770 requests with a positive, 100.0% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4251 | – | – | – |
| global_popularity | 0.2018 [0.1793, 0.2247] | 0.3688 | 0.7948 | 0.3688 | 0.1692 | 0.4251 | 0.0250 | 3.3219 | – |
| context_popularity | 0.2045 [0.1814, 0.2271] | 0.3792 | 0.7675 | 0.3792 | 0.1673 | 0.4408 | 0.0675 | 3.2230 | – |
| two_tower | 0.4490 [0.4199, 0.4777] | 0.6208 | 0.9052 | 0.6208 | 0.4082 | 0.6923 | 0.6050 | 1.6272 | 0.9987 |
| ranker | 0.5013 [0.4700, 0.5320] | 0.6844 | 0.9052 | 0.6844 | 0.4547 | 0.7239 | 0.6000 | 1.4510 | – |

## test / cold_user

37 requests with a positive, 100.0% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4520 | – | – | – |
| global_popularity | 0.2123 [0.1020, 0.3190] | 0.3514 | 0.8108 | 0.3514 | 0.1860 | 0.4444 | 0.0250 | 3.3219 | – |
| context_popularity | 0.1787 [0.0742, 0.2774] | 0.2973 | 0.7027 | 0.2973 | 0.1547 | 0.4292 | 0.0650 | 3.2084 | – |
| two_tower | 0.3511 [0.2148, 0.4706] | 0.5676 | 0.8649 | 0.5676 | 0.2995 | 0.5727 | 0.2000 | 2.0975 | 0.9989 |
| ranker | 0.4295 [0.3161, 0.5273] | 0.6216 | 0.8649 | 0.6216 | 0.3752 | 0.6541 | 0.3200 | 1.1608 | – |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| ranker | ndcg@10 | test / all | 0.4980 | two_tower (0.4446) | +12.0% [+8.6%, +15.4%] | +5.0% | PASS |
| ranker | ece | test / all | 0.0017 | – | – | ≤ 0.0500 | PASS |

## ranker diagnostics (test fit)

- Trained on 1,106 requests, early-stopped on 277 at iteration 63 (validation NDCG@10 0.6720).
- Calibration: ECE 0.0017 over all candidates, 0.0173 over each top 10; mean predicted 0.0107 against a positive rate of 0.0090.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| retrieval_rank | 66,955.5 | 0.1629 |
| user_category_share | 17,287.1 | 0.3484 |
| item_in_history | 14,927.0 | 0.0369 |
| item_impressions_7d | 7,475.7 | 0.1253 |
| item_locale_pop_7d | 6,387.8 | 0.0745 |
| item_pop_7d | 4,500.9 | 0.0470 |
| item_pop_30d | 3,632.6 | 0.0265 |
| item_category | 3,216.9 | 0.0369 |
| user_top_category_match | 2,153.8 | 0.0401 |
| item_surface_pop_7d | 1,922.5 | 0.0165 |

`logged_order` is the slate in the order it was shown. Models with history fall back to context popularity for requests without it.
