# Evaluation report

- Snapshot `875cd581f131b813` (1,683,829 events, 2015-05-03 to 2015-09-18)
- Config `2efa57cfa2f1f7f4`
- Label maturity 99.7%, attribution rate 97.6%, catalog 4,174 items, 909 cold-start users held out

## val / all

16,743 requests with a positive, 90.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4728 | – | – | – |
| global_popularity | 0.0163 [0.0146, 0.0178] | 0.0299 | 0.1250 | 0.0299 | 0.0154 | 0.4916 | 0.0024 | 2.4464 | – |
| context_popularity | 0.0163 [0.0146, 0.0178] | 0.0299 | 0.1250 | 0.0299 | 0.0154 | 0.4916 | 0.0024 | 2.4464 | – |
| two_tower | 0.2119 [0.2068, 0.2169] | 0.3510 | 0.6281 | 0.3511 | 0.1795 | 0.8250 | 0.9423 | 1.1041 | 0.9920 |
| ranker_frozen | 0.2741 [0.2688, 0.2791] | 0.4078 | 0.6281 | 0.4078 | 0.2414 | 0.8378 | 0.9497 | 0.8949 | – |
| ranker | 0.2815 [0.2757, 0.2870] | 0.4188 | 0.6281 | 0.4189 | 0.2474 | 0.8460 | 0.9260 | 0.8917 | – |

## test / all

16,564 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4748 | – | – | – |
| global_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| two_tower | 0.2327 [0.2275, 0.2386] | 0.3788 | 0.6451 | 0.3789 | 0.1973 | 0.8372 | 0.9334 | 1.1496 | 0.9930 |
| ranker_frozen | 0.3008 [0.2952, 0.3069] | 0.4414 | 0.6451 | 0.4415 | 0.2651 | 0.8555 | 0.9274 | 0.9362 | – |
| ranker | 0.3072 [0.3015, 0.3135] | 0.4513 | 0.6451 | 0.4515 | 0.2704 | 0.8602 | 0.8984 | 0.9438 | – |

## test / warm

15,773 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4749 | – | – | – |
| global_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| two_tower | 0.2311 [0.2258, 0.2366] | 0.3761 | 0.6413 | 0.3762 | 0.1959 | 0.8353 | 0.9284 | 1.1576 | 0.9932 |
| ranker_frozen | 0.2999 [0.2929, 0.3056] | 0.4394 | 0.6413 | 0.4395 | 0.2645 | 0.8543 | 0.9214 | 0.9428 | – |
| ranker | 0.3063 [0.2995, 0.3113] | 0.4493 | 0.6413 | 0.4494 | 0.2698 | 0.8589 | 0.8936 | 0.9498 | – |

## test / cold_user

791 requests with a positive, 91.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4723 | – | – | – |
| global_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| two_tower | 0.2653 [0.2403, 0.2866] | 0.4324 | 0.7206 | 0.4324 | 0.2246 | 0.8750 | 0.2928 | 0.9892 | 0.9928 |
| ranker_frozen | 0.3180 [0.2913, 0.3383] | 0.4817 | 0.7206 | 0.4817 | 0.2768 | 0.8801 | 0.2889 | 0.8036 | – |
| ranker | 0.3248 [0.2979, 0.3462] | 0.4911 | 0.7206 | 0.4918 | 0.2825 | 0.8864 | 0.2753 | 0.8254 | – |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| ranker | ndcg@10 | test / all | 0.3072 | two_tower (0.2327) | +32.0% [+30.1%, +33.8%] | +5.0% | PASS |
| ranker | ece | test / all | 0.0002 | – | – | ≤ 0.0500 | PASS |

## ranker_frozen diagnostics (test fit)

- 80 trees trained on 27,991 requests; calibrated on the next 6,878 (validation NDCG@10 0.6582).
- Calibration: ECE 0.0001 over all candidates, 0.0026 over each top 10; mean predicted 0.0069 against a positive rate of 0.0069.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| item_in_history | 746,433.2 | 0.1262 |
| user_category_share | 255,969.9 | 0.6259 |
| retrieval_rank | 156,744.6 | 0.1920 |
| item_history_position | 135,742.7 | 0.0248 |
| item_category | 107,995.7 | 0.1184 |
| user_item_count | 36,633.1 | 0.0080 |
| user_history_len | 33,383.5 | 0.0346 |
| item_view_rate_7d | 14,836.3 | 0.0656 |
| user_top_category_match | 13,958.8 | 0.0288 |
| item_pop_1d | 9,410.0 | 0.0545 |

## ranker diagnostics (test fit)

- 80 trees trained on 27,991 requests; calibrated on the next 6,878 (validation NDCG@10 0.6679).
- Calibration: ECE 0.0002 over all candidates, 0.0016 over each top 10; mean predicted 0.0071 against a positive rate of 0.0069.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| item_in_history | 741,880.5 | 0.1238 |
| user_category_share | 273,841.4 | 0.5999 |
| retrieval_rank | 171,762.8 | 0.1926 |
| item_history_position | 134,805.7 | 0.0252 |
| item_category | 113,014.5 | 0.1025 |
| item_pop_1d | 39,467.8 | 0.1317 |
| user_item_count | 36,050.8 | 0.0080 |
| user_history_len | 24,529.6 | 0.0172 |
| item_view_rate_7d | 22,608.4 | 0.0860 |
| user_hours_since_last | 12,675.3 | 0.0157 |

`logged_order` is the slate in the order it was shown. Models with history fall back to context popularity for requests without it.
