# Evaluation report

- Snapshot `875cd581f131b813` (1,683,829 events, 2015-05-03 to 2015-09-18)
- Config `10453d5032d690f0`
- Label maturity 99.7%, attribution rate 97.6%, catalog 4,174 items, 909 cold-start users held out

## val / all

16,743 requests with a positive, 90.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4728 | – | – | – |
| global_popularity | 0.0163 [0.0146, 0.0178] | 0.0299 | 0.1250 | 0.0299 | 0.0154 | 0.4916 | 0.0024 | 2.4464 | – |
| context_popularity | 0.0163 [0.0146, 0.0178] | 0.0299 | 0.1250 | 0.0299 | 0.0154 | 0.4916 | 0.0024 | 2.4464 | – |
| two_tower | 0.2391 [0.2343, 0.2440] | 0.4152 | 0.7064 | 0.4152 | 0.1964 | 0.8615 | 0.9744 | 0.7603 | 0.9994 |
| ranker_frozen | 0.3023 [0.2965, 0.3076] | 0.4566 | 0.7064 | 0.4566 | 0.2649 | 0.8596 | 0.9633 | 0.8122 | – |
| ranker | 0.3107 [0.3050, 0.3159] | 0.4677 | 0.7064 | 0.4678 | 0.2722 | 0.8656 | 0.9396 | 0.8220 | – |

## test / all

16,564 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4748 | – | – | – |
| global_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| two_tower | 0.2613 [0.2557, 0.2665] | 0.4397 | 0.7211 | 0.4398 | 0.2169 | 0.8696 | 0.9617 | 0.8395 | 0.9996 |
| ranker_frozen | 0.3261 [0.3206, 0.3333] | 0.4841 | 0.7211 | 0.4841 | 0.2867 | 0.8676 | 0.9459 | 0.8809 | – |
| ranker | 0.3334 [0.3280, 0.3401] | 0.4959 | 0.7211 | 0.4960 | 0.2926 | 0.8764 | 0.9075 | 0.9034 | – |

## test / warm

15,773 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4749 | – | – | – |
| global_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| two_tower | 0.2602 [0.2547, 0.2650] | 0.4376 | 0.7190 | 0.4376 | 0.2161 | 0.8686 | 0.9605 | 0.8460 | 0.9996 |
| ranker_frozen | 0.3259 [0.3196, 0.3312] | 0.4833 | 0.7190 | 0.4834 | 0.2866 | 0.8667 | 0.9435 | 0.8872 | – |
| ranker | 0.3330 [0.3270, 0.3387] | 0.4950 | 0.7190 | 0.4951 | 0.2924 | 0.8756 | 0.9046 | 0.9098 | – |

## test / cold_user

791 requests with a positive, 91.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4723 | – | – | – |
| global_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| two_tower | 0.2828 [0.2590, 0.3053] | 0.4823 | 0.7636 | 0.4829 | 0.2332 | 0.8904 | 0.3701 | 0.7095 | 0.9995 |
| ranker_frozen | 0.3304 [0.3012, 0.3530] | 0.4994 | 0.7636 | 0.4994 | 0.2888 | 0.8860 | 0.3378 | 0.7551 | – |
| ranker | 0.3402 [0.3134, 0.3642] | 0.5126 | 0.7636 | 0.5133 | 0.2975 | 0.8933 | 0.3155 | 0.7766 | – |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| ranker | ndcg@10 | test / all | 0.3334 | two_tower (0.2613) | +27.6% [+26.3%, +29.3%] | +5.0% | PASS |
| ranker | ece | test / all | 0.0005 | – | – | ≤ 0.0500 | PASS |

## ranker_frozen diagnostics (test fit)

- 150 trees trained on 27,991 requests; calibrated on the next 6,878 (validation NDCG@10 0.5820).
- Calibration: ECE 0.0003 over all candidates, 0.0028 over each top 10; mean predicted 0.0079 against a positive rate of 0.0077.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| item_in_history | 572,156.1 | 0.1254 |
| retrieval_score | 440,775.3 | 0.6661 |
| retrieval_rank | 240,187.6 | 0.0657 |
| item_history_position | 158,598.7 | 0.0435 |
| item_category | 154,251.3 | 0.1609 |
| user_category_share | 101,057.2 | 0.4049 |
| user_item_count | 39,719.2 | 0.0105 |
| user_history_len | 30,503.3 | 0.0363 |
| item_view_rate_7d | 15,848.2 | 0.0890 |
| item_pop_1d | 9,779.0 | 0.0522 |

## ranker diagnostics (test fit)

- 150 trees trained on 27,991 requests; calibrated on the next 6,878 (validation NDCG@10 0.5913).
- Calibration: ECE 0.0005 over all candidates, 0.0027 over each top 10; mean predicted 0.0081 against a positive rate of 0.0077.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| retrieval_score | 600,912.2 | 0.6392 |
| item_in_history | 368,561.7 | 0.1081 |
| retrieval_rank | 294,048.3 | 0.0753 |
| item_category | 164,526.2 | 0.1540 |
| item_history_position | 137,495.3 | 0.0409 |
| user_category_share | 93,094.2 | 0.3975 |
| item_pop_1d | 54,216.3 | 0.2088 |
| user_item_count | 47,149.3 | 0.0100 |
| user_history_len | 26,632.1 | 0.0172 |
| item_view_rate_7d | 25,189.1 | 0.1082 |

`logged_order` is the slate in the order it was shown. Models with history fall back to context popularity for requests without it.
