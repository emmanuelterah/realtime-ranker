# Evaluation report

- Snapshot `875cd581f131b813` (1,683,829 events, 2015-05-03 to 2015-09-18)
- Config `7f6e9dfbf9a0fe03`
- Label maturity 99.7%, attribution rate 97.6%, catalog 4,174 items, 909 cold-start users held out

## val / all

16,743 requests with a positive, 90.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4728 | – | – | – |
| two_tower | 0.2413 [0.2364, 0.2464] | 0.4171 | 0.7092 | 0.4171 | 0.1984 | 0.8610 | 0.9739 | 0.7847 | 0.9994 |
| ranker | 0.3101 [0.3049, 0.3157] | 0.4685 | 0.7092 | 0.4685 | 0.2713 | 0.8631 | 0.9365 | 0.8485 | – |
| ranker_diverse | 0.3082 [0.3028, 0.3138] | 0.4626 | 0.7092 | 0.4626 | 0.2696 | 0.8631 | 0.9317 | 1.1137 | – |
| ranker_als | 0.2994 [0.2943, 0.3050] | 0.4506 | 0.6923 | 0.4506 | 0.2630 | 0.8645 | 0.9195 | 0.9653 | – |
| ranker_als_diverse | 0.2988 [0.2941, 0.3041] | 0.4490 | 0.6923 | 0.4490 | 0.2619 | 0.8645 | 0.9193 | 1.1315 | – |

## test / all

16,564 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4748 | – | – | – |
| two_tower | 0.2640 [0.2584, 0.2694] | 0.4414 | 0.7165 | 0.4415 | 0.2197 | 0.8683 | 0.9578 | 0.8484 | 0.9994 |
| ranker | 0.3355 [0.3294, 0.3426] | 0.4999 | 0.7165 | 0.5000 | 0.2937 | 0.8778 | 0.9111 | 0.9241 | – |
| ranker_diverse | 0.3340 [0.3282, 0.3416] | 0.4954 | 0.7165 | 0.4955 | 0.2925 | 0.8778 | 0.9027 | 1.1705 | – |
| ranker_als | 0.3256 [0.3199, 0.3317] | 0.4847 | 0.7125 | 0.4848 | 0.2859 | 0.8779 | 0.9008 | 1.0321 | – |
| ranker_als_diverse | 0.3247 [0.3192, 0.3306] | 0.4817 | 0.7125 | 0.4818 | 0.2849 | 0.8779 | 0.8994 | 1.2360 | – |

## test / warm

15,773 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4749 | – | – | – |
| two_tower | 0.2630 [0.2574, 0.2682] | 0.4395 | 0.7146 | 0.4396 | 0.2190 | 0.8675 | 0.9552 | 0.8563 | 0.9994 |
| ranker | 0.3346 [0.3287, 0.3399] | 0.4981 | 0.7146 | 0.4982 | 0.2931 | 0.8770 | 0.9054 | 0.9313 | – |
| ranker_diverse | 0.3331 [0.3271, 0.3385] | 0.4936 | 0.7146 | 0.4937 | 0.2919 | 0.8770 | 0.8972 | 1.1770 | – |
| ranker_als | 0.3249 [0.3189, 0.3300] | 0.4835 | 0.7098 | 0.4835 | 0.2852 | 0.8770 | 0.8946 | 1.0407 | – |
| ranker_als_diverse | 0.3240 [0.3183, 0.3292] | 0.4803 | 0.7098 | 0.4804 | 0.2842 | 0.8770 | 0.8929 | 1.2432 | – |

## test / cold_user

791 requests with a positive, 91.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4723 | – | – | – |
| two_tower | 0.2831 [0.2612, 0.3068] | 0.4791 | 0.7535 | 0.4791 | 0.2338 | 0.8843 | 0.3618 | 0.6897 | 0.9996 |
| ranker | 0.3536 [0.3255, 0.3779] | 0.5354 | 0.7535 | 0.5360 | 0.3063 | 0.8933 | 0.3203 | 0.7818 | – |
| ranker_diverse | 0.3514 [0.3206, 0.3749] | 0.5303 | 0.7535 | 0.5310 | 0.3040 | 0.8933 | 0.3208 | 1.0392 | – |
| ranker_als | 0.3401 [0.3102, 0.3607] | 0.5089 | 0.7661 | 0.5095 | 0.2988 | 0.8959 | 0.2877 | 0.8614 | – |
| ranker_als_diverse | 0.3401 [0.3111, 0.3609] | 0.5089 | 0.7661 | 0.5095 | 0.2979 | 0.8959 | 0.2930 | 1.0932 | – |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| ranker_diverse | diversity@10 | test / all | 1.1705 | ranker (0.9241) | +26.7% [+25.8%, +27.3%] | +0.0% | PASS |
| ranker_diverse | ndcg@10 | test / all | 0.3340 | ranker (0.3355) | -0.4% [-0.6%, -0.3%] | -1.0% | PASS |
| ranker_als_diverse | diversity@10 | test / all | 1.2360 | ranker_als (1.0321) | +19.8% [+19.2%, +20.3%] | +0.0% | PASS |
| ranker_als_diverse | ndcg@10 | test / all | 0.3247 | ranker_als (0.3256) | -0.3% [-0.5%, -0.1%] | -1.0% | PASS |

## ranker diagnostics (test fit)

- 150 trees trained on 27,991 requests; calibrated on the next 6,878 (validation NDCG@10 0.5912).
- Calibration: ECE 0.0003 over all candidates, 0.0047 over each top 10; mean predicted 0.0076 against a positive rate of 0.0077.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| retrieval_score | 616,143.5 | 0.6731 |
| item_in_history | 410,077.1 | 0.1120 |
| retrieval_rank | 264,803.2 | 0.0676 |
| item_category | 153,655.8 | 0.1376 |
| item_history_position | 118,717.2 | 0.0315 |
| user_category_share | 93,763.6 | 0.3914 |
| item_pop_1d | 53,304.2 | 0.1890 |
| user_item_count | 43,256.6 | 0.0110 |
| item_view_rate_7d | 31,503.6 | 0.1528 |
| user_history_len | 24,982.3 | 0.0130 |

## ranker_als diagnostics (test fit)

- 150 trees trained on 27,991 requests; calibrated on the next 6,878 (validation NDCG@10 0.6073).
- Calibration: ECE 0.0003 over all candidates, 0.0034 over each top 10; mean predicted 0.0078 against a positive rate of 0.0077.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| item_in_history | 661,063.2 | 0.1656 |
| retrieval_rank | 293,619.3 | 0.1754 |
| user_category_share | 243,523.5 | 0.5617 |
| item_history_position | 162,562.4 | 0.0355 |
| item_category | 160,334.9 | 0.1358 |
| retrieval_score | 66,175.0 | 0.5029 |
| item_pop_1d | 48,882.7 | 0.1842 |
| user_item_count | 48,112.4 | 0.0134 |
| user_history_len | 34,306.6 | 0.0721 |
| item_view_rate_7d | 24,988.8 | 0.1107 |

`logged_order` is the slate in the order it was shown. Models with history fall back to context popularity for requests without it.
