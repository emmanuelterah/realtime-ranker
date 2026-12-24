# Evaluation report

- Snapshot `875cd581f131b813` (1,683,829 events, 2015-05-03 to 2015-09-18)
- Config `bd48b492fc35c396`
- Label maturity 99.7%, attribution rate 97.6%, catalog 4,174 items, 909 cold-start users held out

## val / all

16,743 requests with a positive, 90.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4728 | – | – | – |
| global_popularity | 0.0163 [0.0146, 0.0178] | 0.0299 | 0.1250 | 0.0299 | 0.0154 | 0.4916 | 0.0024 | 2.4464 | – |
| context_popularity | 0.0163 [0.0146, 0.0178] | 0.0299 | 0.1250 | 0.0299 | 0.0154 | 0.4916 | 0.0024 | 2.4464 | – |
| two_tower | 0.2526 [0.2478, 0.2572] | 0.4333 | 0.7132 | 0.4334 | 0.2076 | 0.8629 | 0.9720 | 0.8105 | 0.9998 |
| ranker_frozen | 0.3014 [0.2964, 0.3067] | 0.4609 | 0.7132 | 0.4609 | 0.2625 | 0.8594 | 0.9581 | 0.8982 | – |
| ranker | 0.3101 [0.3050, 0.3155] | 0.4716 | 0.7132 | 0.4716 | 0.2702 | 0.8637 | 0.9336 | 0.9094 | – |

## test / all

16,564 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4748 | – | – | – |
| global_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| two_tower | 0.2758 [0.2702, 0.2811] | 0.4644 | 0.7278 | 0.4644 | 0.2273 | 0.8728 | 0.9557 | 0.8769 | 0.9999 |
| ranker_frozen | 0.3268 [0.3204, 0.3329] | 0.4881 | 0.7278 | 0.4881 | 0.2865 | 0.8688 | 0.9449 | 0.9511 | – |
| ranker | 0.3350 [0.3289, 0.3412] | 0.5024 | 0.7278 | 0.5024 | 0.2925 | 0.8750 | 0.9058 | 0.9794 | – |

## test / warm

15,773 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4749 | – | – | – |
| global_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| two_tower | 0.2743 [0.2684, 0.2791] | 0.4623 | 0.7259 | 0.4624 | 0.2260 | 0.8717 | 0.9535 | 0.8855 | 0.9999 |
| ranker_frozen | 0.3266 [0.3201, 0.3321] | 0.4871 | 0.7259 | 0.4872 | 0.2865 | 0.8679 | 0.9406 | 0.9590 | – |
| ranker | 0.3343 [0.3283, 0.3400] | 0.5010 | 0.7259 | 0.5010 | 0.2921 | 0.8744 | 0.9023 | 0.9875 | – |

## test / cold_user

791 requests with a positive, 91.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4723 | – | – | – |
| global_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| two_tower | 0.3041 [0.2762, 0.3260] | 0.5057 | 0.7674 | 0.5057 | 0.2520 | 0.8956 | 0.3522 | 0.7071 | 0.9999 |
| ranker_frozen | 0.3303 [0.3031, 0.3517] | 0.5070 | 0.7674 | 0.5070 | 0.2863 | 0.8874 | 0.3263 | 0.7933 | – |
| ranker | 0.3484 [0.3184, 0.3691] | 0.5297 | 0.7674 | 0.5297 | 0.3020 | 0.8876 | 0.3103 | 0.8178 | – |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| ranker | ndcg@10 | test / all | 0.3350 | two_tower (0.2758) | +21.5% [+20.6%, +22.8%] | +5.0% | PASS |
| ranker | ece | test / all | 0.0008 | – | – | ≤ 0.0500 | PASS |

## ranker_frozen diagnostics (test fit)

- 150 trees trained on 27,991 requests; calibrated on the next 6,878 (validation NDCG@10 0.5739).
- Calibration: ECE 0.0008 over all candidates, 0.0062 over each top 10; mean predicted 0.0071 against a positive rate of 0.0078.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| retrieval_score | 939,671.4 | 0.7802 |
| item_in_history | 234,204.9 | 0.0837 |
| retrieval_rank | 150,703.5 | 0.0389 |
| item_category | 144,908.2 | 0.1336 |
| item_history_position | 135,098.8 | 0.0457 |
| user_category_share | 39,037.8 | 0.2937 |
| user_history_len | 38,404.5 | 0.0669 |
| user_item_count | 30,257.0 | 0.0096 |
| item_view_rate_7d | 16,181.3 | 0.0969 |
| item_impressions_7d | 9,787.0 | 0.0332 |

## ranker diagnostics (test fit)

- 150 trees trained on 27,991 requests; calibrated on the next 6,878 (validation NDCG@10 0.5847).
- Calibration: ECE 0.0008 over all candidates, 0.0061 over each top 10; mean predicted 0.0072 against a positive rate of 0.0078.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| retrieval_score | 975,864.6 | 0.7432 |
| item_in_history | 179,204.9 | 0.0669 |
| retrieval_rank | 155,030.9 | 0.0365 |
| item_category | 153,860.5 | 0.1268 |
| item_history_position | 130,711.5 | 0.0429 |
| item_pop_1d | 52,596.5 | 0.1833 |
| user_category_share | 41,199.6 | 0.2997 |
| item_view_rate_7d | 35,339.3 | 0.1354 |
| user_item_count | 35,165.2 | 0.0088 |
| user_history_len | 27,393.3 | 0.0319 |

`logged_order` is the slate in the order it was shown. Models with history fall back to context popularity for requests without it.
