# Evaluation report

- Snapshot `72ec17199eae1dcc` (62,925 events, 2026-05-01 to 2026-05-31)
- Config `2efa57cfa2f1f7f4`
- Label maturity 96.3%, attribution rate 100.0%, catalog 400 items, 24 cold-start users held out

## val / all

804 requests with a positive, 99.9% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4385 | – | – | – |
| global_popularity | 0.2200 [0.1987, 0.2419] | 0.4017 | 0.7998 | 0.4017 | 0.1830 | 0.4426 | 0.0250 | 3.3219 | – |
| context_popularity | 0.2262 [0.2068, 0.2451] | 0.4204 | 0.8035 | 0.4204 | 0.1823 | 0.4579 | 0.0650 | 3.2582 | – |
| two_tower | 0.4652 [0.4360, 0.4919] | 0.6505 | 0.9154 | 0.6505 | 0.4191 | 0.6974 | 0.6150 | 1.7547 | 0.9979 |
| ranker_frozen | 0.5388 [0.5114, 0.5658] | 0.7127 | 0.9154 | 0.7127 | 0.4959 | 0.7373 | 0.6550 | 1.5107 | – |
| ranker | 0.5387 [0.5088, 0.5668] | 0.7164 | 0.9154 | 0.7164 | 0.4947 | 0.7364 | 0.7125 | 1.4616 | – |

## test / all

807 requests with a positive, 100.0% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4263 | – | – | – |
| global_popularity | 0.2023 [0.1827, 0.2242] | 0.3680 | 0.7955 | 0.3680 | 0.1700 | 0.4260 | 0.0250 | 3.3219 | – |
| context_popularity | 0.2033 [0.1843, 0.2246] | 0.3755 | 0.7646 | 0.3755 | 0.1667 | 0.4402 | 0.0675 | 3.2223 | – |
| two_tower | 0.4446 [0.4186, 0.4738] | 0.6183 | 0.9033 | 0.6183 | 0.4032 | 0.6868 | 0.6075 | 1.6488 | 0.9987 |
| ranker_frozen | 0.4974 [0.4671, 0.5236] | 0.6840 | 0.9033 | 0.6840 | 0.4493 | 0.7211 | 0.6125 | 1.4537 | – |
| ranker | 0.4954 [0.4655, 0.5232] | 0.6815 | 0.9033 | 0.6815 | 0.4481 | 0.7197 | 0.5350 | 1.5528 | – |

## test / warm

770 requests with a positive, 100.0% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4251 | – | – | – |
| global_popularity | 0.2018 [0.1793, 0.2247] | 0.3688 | 0.7948 | 0.3688 | 0.1692 | 0.4251 | 0.0250 | 3.3219 | – |
| context_popularity | 0.2045 [0.1814, 0.2271] | 0.3792 | 0.7675 | 0.3792 | 0.1673 | 0.4408 | 0.0675 | 3.2230 | – |
| two_tower | 0.4490 [0.4199, 0.4777] | 0.6208 | 0.9052 | 0.6208 | 0.4082 | 0.6923 | 0.6050 | 1.6272 | 0.9987 |
| ranker_frozen | 0.5006 [0.4695, 0.5318] | 0.6870 | 0.9052 | 0.6870 | 0.4529 | 0.7244 | 0.5975 | 1.4693 | – |
| ranker | 0.4983 [0.4656, 0.5271] | 0.6831 | 0.9052 | 0.6831 | 0.4514 | 0.7228 | 0.5275 | 1.5536 | – |

## test / cold_user

37 requests with a positive, 100.0% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4520 | – | – | – |
| global_popularity | 0.2123 [0.1020, 0.3190] | 0.3514 | 0.8108 | 0.3514 | 0.1860 | 0.4444 | 0.0250 | 3.3219 | – |
| context_popularity | 0.1787 [0.0742, 0.2774] | 0.2973 | 0.7027 | 0.2973 | 0.1547 | 0.4292 | 0.0650 | 3.2084 | – |
| two_tower | 0.3511 [0.2148, 0.4706] | 0.5676 | 0.8649 | 0.5676 | 0.2995 | 0.5727 | 0.2000 | 2.0975 | 0.9989 |
| ranker_frozen | 0.4295 [0.3161, 0.5273] | 0.6216 | 0.8649 | 0.6216 | 0.3751 | 0.6525 | 0.3300 | 1.1280 | – |
| ranker | 0.4364 [0.3117, 0.5344] | 0.6486 | 0.8649 | 0.6486 | 0.3788 | 0.6554 | 0.2725 | 1.5357 | – |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| ranker | ndcg@10 | test / all | 0.4954 | two_tower (0.4446) | +11.4% [+8.2%, +14.9%] | +5.0% | PASS |
| ranker | ece | test / all | 0.0012 | – | – | ≤ 0.0500 | PASS |

## ranker_frozen diagnostics (test fit)

- 80 trees trained on 1,106 requests; calibrated on the next 277 (validation NDCG@10 0.6676).
- Calibration: ECE 0.0017 over all candidates, 0.0178 over each top 10; mean predicted 0.0108 against a positive rate of 0.0090.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| retrieval_rank | 68,079.8 | 0.1980 |
| user_category_share | 18,419.5 | 0.4219 |
| item_in_history | 15,801.2 | 0.0441 |
| item_impressions_7d | 8,130.5 | 0.1902 |
| item_locale_pop_7d | 6,515.2 | 0.0765 |
| item_pop_7d | 4,813.0 | 0.0512 |
| item_pop_30d | 3,835.6 | 0.0341 |
| item_category | 3,540.1 | 0.0431 |
| item_pop_1d | 2,162.0 | 0.0519 |
| user_top_category_match | 2,153.8 | 0.0401 |

## ranker diagnostics (test fit)

- 80 trees trained on 1,106 requests; calibrated on the next 277 (validation NDCG@10 0.6596).
- Calibration: ECE 0.0012 over all candidates, 0.0113 over each top 10; mean predicted 0.0098 against a positive rate of 0.0090.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| retrieval_rank | 67,873.7 | 0.1858 |
| user_category_share | 18,214.6 | 0.4259 |
| item_in_history | 16,478.5 | 0.0436 |
| item_impressions_7d | 8,892.3 | 0.2504 |
| item_pop_7d | 8,220.6 | 0.0798 |
| item_locale_pop_7d | 5,214.0 | 0.0767 |
| item_pop_30d | 4,611.0 | 0.0310 |
| item_category | 3,453.3 | 0.0556 |
| user_top_category_match | 2,147.5 | 0.0413 |
| item_pop_1d | 2,085.5 | 0.0334 |

`logged_order` is the slate in the order it was shown. Models with history fall back to context popularity for requests without it.
