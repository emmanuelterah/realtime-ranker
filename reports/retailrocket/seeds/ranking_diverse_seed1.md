# Evaluation report

- Snapshot `875cd581f131b813` (1,683,829 events, 2015-05-03 to 2015-09-18)
- Config `9881164898150607`
- Label maturity 99.7%, attribution rate 97.6%, catalog 4,174 items, 909 cold-start users held out

## val / all

16,743 requests with a positive, 90.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4728 | – | – | – |
| two_tower | 0.2086 [0.2039, 0.2134] | 0.3553 | 0.6480 | 0.3554 | 0.1749 | 0.8339 | 0.9406 | 1.0145 | 0.9971 |
| ranker | 0.2877 [0.2823, 0.2928] | 0.4282 | 0.6480 | 0.4282 | 0.2533 | 0.8549 | 0.9176 | 0.8780 | – |
| ranker_diverse | 0.2859 [0.2807, 0.2913] | 0.4228 | 0.6480 | 0.4229 | 0.2515 | 0.8549 | 0.9138 | 1.1791 | – |
| ranker_als | 0.3008 [0.2955, 0.3060] | 0.4507 | 0.6938 | 0.4508 | 0.2648 | 0.8623 | 0.9147 | 0.9662 | – |
| ranker_als_diverse | 0.2995 [0.2945, 0.3047] | 0.4477 | 0.6938 | 0.4478 | 0.2628 | 0.8623 | 0.9181 | 1.2111 | – |

## test / all

16,564 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4748 | – | – | – |
| two_tower | 0.2320 [0.2261, 0.2374] | 0.3796 | 0.6526 | 0.3797 | 0.1971 | 0.8400 | 0.9341 | 1.0468 | 0.9979 |
| ranker | 0.3090 [0.3035, 0.3156] | 0.4543 | 0.6526 | 0.4544 | 0.2723 | 0.8699 | 0.8975 | 0.9673 | – |
| ranker_diverse | 0.3069 [0.3015, 0.3130] | 0.4480 | 0.6526 | 0.4481 | 0.2705 | 0.8699 | 0.8886 | 1.2862 | – |
| ranker_als | 0.3250 [0.3192, 0.3311] | 0.4832 | 0.7110 | 0.4833 | 0.2855 | 0.8777 | 0.9001 | 1.0332 | – |
| ranker_als_diverse | 0.3238 [0.3186, 0.3297] | 0.4797 | 0.7110 | 0.4798 | 0.2839 | 0.8777 | 0.8953 | 1.3143 | – |

## test / warm

15,773 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4749 | – | – | – |
| two_tower | 0.2305 [0.2254, 0.2364] | 0.3768 | 0.6492 | 0.3769 | 0.1960 | 0.8385 | 0.9298 | 1.0553 | 0.9979 |
| ranker | 0.3080 [0.3020, 0.3141] | 0.4520 | 0.6492 | 0.4521 | 0.2716 | 0.8689 | 0.8922 | 0.9751 | – |
| ranker_diverse | 0.3059 [0.2999, 0.3119] | 0.4459 | 0.6492 | 0.4460 | 0.2699 | 0.8689 | 0.8833 | 1.2949 | – |
| ranker_als | 0.3243 [0.3184, 0.3295] | 0.4821 | 0.7085 | 0.4822 | 0.2849 | 0.8769 | 0.8946 | 1.0419 | – |
| ranker_als_diverse | 0.3231 [0.3172, 0.3284] | 0.4783 | 0.7085 | 0.4783 | 0.2833 | 0.8769 | 0.8893 | 1.3216 | – |

## test / cold_user

791 requests with a positive, 91.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4723 | – | – | – |
| two_tower | 0.2611 [0.2361, 0.2823] | 0.4349 | 0.7193 | 0.4349 | 0.2190 | 0.8691 | 0.2920 | 0.8774 | 0.9986 |
| ranker | 0.3297 [0.3015, 0.3522] | 0.5000 | 0.7193 | 0.5006 | 0.2860 | 0.8884 | 0.2774 | 0.8104 | – |
| ranker_diverse | 0.3264 [0.2986, 0.3485] | 0.4911 | 0.7193 | 0.4918 | 0.2836 | 0.8884 | 0.2777 | 1.1131 | – |
| ranker_als | 0.3381 [0.3099, 0.3586] | 0.5063 | 0.7623 | 0.5070 | 0.2971 | 0.8938 | 0.2937 | 0.8602 | – |
| ranker_als_diverse | 0.3389 [0.3107, 0.3585] | 0.5089 | 0.7623 | 0.5095 | 0.2956 | 0.8938 | 0.2952 | 1.1678 | – |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| ranker_diverse | diversity@10 | test / all | 1.2862 | ranker (0.9673) | +33.0% [+32.0%, +33.8%] | +0.0% | PASS |
| ranker_diverse | ndcg@10 | test / all | 0.3069 | ranker (0.3090) | -0.7% [-0.9%, -0.5%] | -1.0% | PASS |
| ranker_als_diverse | diversity@10 | test / all | 1.3143 | ranker_als (1.0332) | +27.2% [+26.3%, +27.9%] | +0.0% | PASS |
| ranker_als_diverse | ndcg@10 | test / all | 0.3238 | ranker_als (0.3250) | -0.4% [-0.6%, -0.2%] | -1.0% | PASS |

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

## ranker_als diagnostics (test fit)

- 150 trees trained on 27,991 requests; calibrated on the next 6,878 (validation NDCG@10 0.6142).
- Calibration: ECE 0.0002 over all candidates, 0.0034 over each top 10; mean predicted 0.0078 against a positive rate of 0.0076.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| item_in_history | 628,579.5 | 0.1632 |
| retrieval_rank | 294,053.1 | 0.1776 |
| user_category_share | 270,420.7 | 0.5763 |
| item_category | 167,691.8 | 0.1454 |
| item_history_position | 158,802.1 | 0.0342 |
| retrieval_score | 65,433.5 | 0.4987 |
| user_item_count | 64,739.7 | 0.0154 |
| item_pop_1d | 51,613.3 | 0.1930 |
| user_history_len | 35,798.5 | 0.0755 |
| item_view_rate_7d | 25,730.7 | 0.1049 |

`logged_order` is the slate in the order it was shown. Models with history fall back to context popularity for requests without it.
