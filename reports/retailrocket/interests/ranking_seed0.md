# Evaluation report

- Snapshot `875cd581f131b813` (1,683,829 events, 2015-05-03 to 2015-09-18)
- Config `fcd69ff6a07aa592`
- Label maturity 99.7%, attribution rate 97.6%, catalog 4,174 items, 909 cold-start users held out

## val / all

16,743 requests with a positive, 90.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4728 | – | – | – |
| global_popularity | 0.0163 [0.0146, 0.0178] | 0.0299 | 0.1250 | 0.0299 | 0.0154 | 0.4916 | 0.0024 | 2.4464 | – |
| context_popularity | 0.0163 [0.0146, 0.0178] | 0.0299 | 0.1250 | 0.0299 | 0.0154 | 0.4916 | 0.0024 | 2.4464 | – |
| two_tower | 0.2525 [0.2478, 0.2569] | 0.4311 | 0.7149 | 0.4311 | 0.2083 | 0.8634 | 0.9703 | 0.8101 | 0.9998 |
| ranker_frozen | 0.3006 [0.2954, 0.3062] | 0.4587 | 0.7149 | 0.4588 | 0.2621 | 0.8599 | 0.9609 | 0.9044 | – |
| ranker | 0.3104 [0.3051, 0.3161] | 0.4720 | 0.7149 | 0.4720 | 0.2706 | 0.8640 | 0.9334 | 0.9172 | – |

## test / all

16,564 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4748 | – | – | – |
| global_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| two_tower | 0.2716 [0.2668, 0.2775] | 0.4587 | 0.7274 | 0.4588 | 0.2238 | 0.8715 | 0.9526 | 0.8646 | 0.9998 |
| ranker_frozen | 0.3259 [0.3198, 0.3329] | 0.4868 | 0.7274 | 0.4869 | 0.2859 | 0.8684 | 0.9451 | 0.9440 | – |
| ranker | 0.3349 [0.3290, 0.3416] | 0.5023 | 0.7274 | 0.5024 | 0.2926 | 0.8749 | 0.9044 | 0.9618 | – |

## test / warm

15,773 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4749 | – | – | – |
| global_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| two_tower | 0.2708 [0.2650, 0.2759] | 0.4573 | 0.7258 | 0.4573 | 0.2231 | 0.8706 | 0.9492 | 0.8722 | 0.9998 |
| ranker_frozen | 0.3257 [0.3196, 0.3313] | 0.4855 | 0.7258 | 0.4856 | 0.2860 | 0.8675 | 0.9408 | 0.9523 | – |
| ranker | 0.3343 [0.3280, 0.3398] | 0.5010 | 0.7258 | 0.5011 | 0.2921 | 0.8740 | 0.8996 | 0.9706 | – |

## test / cold_user

791 requests with a positive, 91.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4723 | – | – | – |
| global_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| two_tower | 0.2877 [0.2636, 0.3090] | 0.4874 | 0.7585 | 0.4880 | 0.2370 | 0.8902 | 0.3548 | 0.7121 | 0.9999 |
| ranker_frozen | 0.3302 [0.3010, 0.3518] | 0.5120 | 0.7585 | 0.5120 | 0.2841 | 0.8869 | 0.3349 | 0.7789 | – |
| ranker | 0.3475 [0.3174, 0.3692] | 0.5278 | 0.7585 | 0.5284 | 0.3010 | 0.8924 | 0.3115 | 0.7857 | – |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| ranker | ndcg@10 | test / all | 0.3349 | two_tower (0.2716) | +23.3% [+22.1%, +24.7%] | +5.0% | PASS |
| ranker | ece | test / all | 0.0001 | – | – | ≤ 0.0500 | PASS |

## ranker_frozen diagnostics (test fit)

- 150 trees trained on 27,991 requests; calibrated on the next 6,878 (validation NDCG@10 0.5701).
- Calibration: ECE 0.0002 over all candidates, 0.0037 over each top 10; mean predicted 0.0077 against a positive rate of 0.0078.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| retrieval_score | 1,046,609.8 | 0.7983 |
| item_in_history | 180,594.6 | 0.0689 |
| item_history_position | 139,907.5 | 0.0427 |
| item_category | 139,475.6 | 0.1260 |
| retrieval_rank | 79,358.5 | 0.0239 |
| user_category_share | 50,509.5 | 0.3366 |
| user_history_len | 40,644.2 | 0.0693 |
| user_item_count | 37,941.9 | 0.0106 |
| item_view_rate_7d | 16,558.5 | 0.0892 |
| item_impressions_7d | 9,855.9 | 0.0275 |

## ranker diagnostics (test fit)

- 150 trees trained on 27,991 requests; calibrated on the next 6,878 (validation NDCG@10 0.5793).
- Calibration: ECE 0.0001 over all candidates, 0.0035 over each top 10; mean predicted 0.0078 against a positive rate of 0.0078.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| retrieval_score | 1,071,079.5 | 0.7614 |
| item_history_position | 154,868.4 | 0.0574 |
| item_category | 151,511.6 | 0.1222 |
| item_in_history | 131,582.6 | 0.0388 |
| retrieval_rank | 81,109.4 | 0.0228 |
| user_category_share | 57,810.6 | 0.3285 |
| item_pop_1d | 57,015.7 | 0.1785 |
| user_item_count | 38,434.6 | 0.0099 |
| item_view_rate_7d | 32,869.2 | 0.1292 |
| user_history_len | 28,581.8 | 0.0387 |

`logged_order` is the slate in the order it was shown. Models with history fall back to context popularity for requests without it.
