# Evaluation report

- Snapshot `875cd581f131b813` (1,683,829 events, 2015-05-03 to 2015-09-18)
- Config `9ba967c2ba3166eb`
- Label maturity 99.7%, attribution rate 97.6%, catalog 4,174 items, 909 cold-start users held out

## val / all

16,743 requests with a positive, 90.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4728 | – | – | – |
| global_popularity | 0.0163 [0.0146, 0.0178] | 0.0299 | 0.1250 | 0.0299 | 0.0154 | 0.4916 | 0.0024 | 2.4464 | – |
| context_popularity | 0.0163 [0.0146, 0.0178] | 0.0299 | 0.1250 | 0.0299 | 0.0154 | 0.4916 | 0.0024 | 2.4464 | – |
| two_tower | 0.2086 [0.2039, 0.2134] | 0.3553 | 0.6480 | 0.3554 | 0.1749 | 0.8339 | 0.9406 | 1.0145 | 0.9971 |
| ranker_frozen | 0.2799 [0.2745, 0.2853] | 0.4158 | 0.6480 | 0.4159 | 0.2473 | 0.8477 | 0.9408 | 0.8819 | – |
| ranker | 0.2877 [0.2823, 0.2928] | 0.4282 | 0.6480 | 0.4282 | 0.2533 | 0.8549 | 0.9176 | 0.8780 | – |

## test / all

16,564 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4748 | – | – | – |
| global_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| two_tower | 0.2320 [0.2261, 0.2374] | 0.3796 | 0.6526 | 0.3797 | 0.1971 | 0.8400 | 0.9341 | 1.0468 | 0.9979 |
| ranker_frozen | 0.3018 [0.2957, 0.3082] | 0.4418 | 0.6526 | 0.4419 | 0.2667 | 0.8590 | 0.9286 | 0.9488 | – |
| ranker | 0.3090 [0.3035, 0.3156] | 0.4543 | 0.6526 | 0.4544 | 0.2723 | 0.8699 | 0.8975 | 0.9673 | – |

## test / warm

15,773 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4749 | – | – | – |
| global_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| two_tower | 0.2305 [0.2254, 0.2364] | 0.3768 | 0.6492 | 0.3769 | 0.1960 | 0.8385 | 0.9298 | 1.0553 | 0.9979 |
| ranker_frozen | 0.3011 [0.2948, 0.3071] | 0.4402 | 0.6492 | 0.4402 | 0.2662 | 0.8580 | 0.9231 | 0.9566 | – |
| ranker | 0.3080 [0.3020, 0.3141] | 0.4520 | 0.6492 | 0.4521 | 0.2716 | 0.8689 | 0.8922 | 0.9751 | – |

## test / cold_user

791 requests with a positive, 91.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4723 | – | – | – |
| global_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| two_tower | 0.2611 [0.2361, 0.2823] | 0.4349 | 0.7193 | 0.4349 | 0.2190 | 0.8691 | 0.2920 | 0.8774 | 0.9986 |
| ranker_frozen | 0.3161 [0.2861, 0.3385] | 0.4753 | 0.7193 | 0.4753 | 0.2767 | 0.8780 | 0.2882 | 0.7930 | – |
| ranker | 0.3297 [0.3015, 0.3522] | 0.5000 | 0.7193 | 0.5006 | 0.2860 | 0.8884 | 0.2774 | 0.8104 | – |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| ranker | ndcg@10 | test / all | 0.3090 | two_tower (0.2320) | +33.2% [+31.6%, +34.9%] | +5.0% | PASS |
| ranker | ece | test / all | 0.0003 | – | – | ≤ 0.0500 | PASS |

## ranker_frozen diagnostics (test fit)

- 150 trees trained on 27,991 requests; calibrated on the next 6,878 (validation NDCG@10 0.6390).
- Calibration: ECE 0.0001 over all candidates, 0.0040 over each top 10; mean predicted 0.0070 against a positive rate of 0.0070.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| item_in_history | 698,857.7 | 0.1318 |
| retrieval_score | 231,311.0 | 0.4885 |
| item_history_position | 189,446.3 | 0.0547 |
| user_category_share | 177,394.9 | 0.6576 |
| item_category | 150,054.7 | 0.1927 |
| retrieval_rank | 92,822.0 | 0.0506 |
| user_item_count | 57,932.2 | 0.0126 |
| user_history_len | 41,430.7 | 0.0516 |
| item_view_rate_7d | 13,372.6 | 0.0703 |
| item_pop_1d | 9,614.4 | 0.0619 |

## ranker diagnostics (test fit)

- 150 trees trained on 27,991 requests; calibrated on the next 6,878 (validation NDCG@10 0.6490).
- Calibration: ECE 0.0003 over all candidates, 0.0030 over each top 10; mean predicted 0.0072 against a positive rate of 0.0070.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| item_in_history | 668,750.5 | 0.1339 |
| user_category_share | 233,557.0 | 0.6596 |
| retrieval_score | 215,407.8 | 0.4731 |
| item_history_position | 179,618.7 | 0.0454 |
| item_category | 160,187.2 | 0.1905 |
| retrieval_rank | 100,052.9 | 0.0604 |
| user_item_count | 58,659.8 | 0.0121 |
| item_pop_1d | 49,679.6 | 0.2302 |
| user_history_len | 29,976.0 | 0.0237 |
| item_view_rate_7d | 22,274.5 | 0.1144 |

`logged_order` is the slate in the order it was shown. Models with history fall back to context popularity for requests without it.
