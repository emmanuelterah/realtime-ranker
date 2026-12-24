# Evaluation report

- Snapshot `875cd581f131b813` (1,683,829 events, 2015-05-03 to 2015-09-18)
- Config `850af43752c497ed`
- Label maturity 99.7%, attribution rate 97.6%, catalog 4,174 items, 909 cold-start users held out

## val / all

16,743 requests with a positive, 90.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4728 | – | – | – |
| global_popularity | 0.0163 [0.0146, 0.0178] | 0.0299 | 0.1250 | 0.0299 | 0.0154 | 0.4916 | 0.0024 | 2.4464 | – |
| context_popularity | 0.0163 [0.0146, 0.0178] | 0.0299 | 0.1250 | 0.0299 | 0.0154 | 0.4916 | 0.0024 | 2.4464 | – |
| two_tower | 0.2530 [0.2481, 0.2578] | 0.4316 | 0.7156 | 0.4317 | 0.2089 | 0.8635 | 0.9691 | 0.8070 | 0.9999 |
| ranker_frozen | 0.3036 [0.2978, 0.3088] | 0.4612 | 0.7156 | 0.4612 | 0.2654 | 0.8558 | 0.9559 | 0.8875 | – |
| ranker | 0.3107 [0.3048, 0.3164] | 0.4731 | 0.7156 | 0.4732 | 0.2707 | 0.8580 | 0.9262 | 0.8896 | – |

## test / all

16,564 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4748 | – | – | – |
| global_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| two_tower | 0.2761 [0.2707, 0.2814] | 0.4623 | 0.7294 | 0.4624 | 0.2286 | 0.8727 | 0.9576 | 0.8750 | 0.9999 |
| ranker_frozen | 0.3269 [0.3211, 0.3336] | 0.4883 | 0.7294 | 0.4883 | 0.2867 | 0.8702 | 0.9480 | 0.9550 | – |
| ranker | 0.3350 [0.3293, 0.3416] | 0.5023 | 0.7294 | 0.5024 | 0.2928 | 0.8754 | 0.9092 | 0.9756 | – |

## test / warm

15,773 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4749 | – | – | – |
| global_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| two_tower | 0.2756 [0.2694, 0.2800] | 0.4615 | 0.7275 | 0.4615 | 0.2281 | 0.8717 | 0.9540 | 0.8823 | 0.9999 |
| ranker_frozen | 0.3270 [0.3207, 0.3323] | 0.4881 | 0.7275 | 0.4882 | 0.2868 | 0.8692 | 0.9437 | 0.9629 | – |
| ranker | 0.3347 [0.3288, 0.3403] | 0.5014 | 0.7275 | 0.5015 | 0.2927 | 0.8746 | 0.9034 | 0.9839 | – |

## test / cold_user

791 requests with a positive, 91.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4723 | – | – | – |
| global_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| two_tower | 0.2852 [0.2582, 0.3076] | 0.4791 | 0.7674 | 0.4791 | 0.2368 | 0.8915 | 0.3656 | 0.7295 | 0.9999 |
| ranker_frozen | 0.3249 [0.2955, 0.3474] | 0.4905 | 0.7674 | 0.4905 | 0.2848 | 0.8897 | 0.3378 | 0.7969 | – |
| ranker | 0.3397 [0.3105, 0.3627] | 0.5196 | 0.7674 | 0.5196 | 0.2944 | 0.8912 | 0.3177 | 0.8106 | – |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| ranker | ndcg@10 | test / all | 0.3350 | two_tower (0.2761) | +21.3% [+20.2%, +22.5%] | +5.0% | PASS |
| ranker | ece | test / all | 0.0004 | – | – | ≤ 0.0500 | PASS |

## ranker_frozen diagnostics (test fit)

- 150 trees trained on 27,991 requests; calibrated on the next 6,878 (validation NDCG@10 0.5710).
- Calibration: ECE 0.0002 over all candidates, 0.0030 over each top 10; mean predicted 0.0080 against a positive rate of 0.0078.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| retrieval_score | 910,869.1 | 0.7656 |
| item_in_history | 216,007.9 | 0.0852 |
| item_category | 157,524.7 | 0.1529 |
| retrieval_rank | 154,885.7 | 0.0394 |
| item_history_position | 154,088.9 | 0.0414 |
| user_category_share | 69,137.2 | 0.3511 |
| user_item_count | 41,233.2 | 0.0118 |
| user_history_len | 36,144.0 | 0.0701 |
| item_view_rate_7d | 14,746.3 | 0.0819 |
| item_pop_1d | 10,414.3 | 0.0498 |

## ranker diagnostics (test fit)

- 150 trees trained on 27,991 requests; calibrated on the next 6,878 (validation NDCG@10 0.5811).
- Calibration: ECE 0.0004 over all candidates, 0.0024 over each top 10; mean predicted 0.0081 against a positive rate of 0.0078.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| retrieval_score | 978,154.4 | 0.7478 |
| item_category | 167,833.5 | 0.1443 |
| retrieval_rank | 167,232.1 | 0.0417 |
| item_in_history | 148,605.4 | 0.0584 |
| item_history_position | 138,513.0 | 0.0437 |
| user_category_share | 68,679.2 | 0.3325 |
| item_pop_1d | 56,492.8 | 0.1854 |
| user_item_count | 39,919.1 | 0.0108 |
| item_view_rate_7d | 28,509.5 | 0.1174 |
| user_history_len | 26,915.6 | 0.0317 |

`logged_order` is the slate in the order it was shown. Models with history fall back to context popularity for requests without it.
