# Evaluation report

- Snapshot `875cd581f131b813` (1,683,829 events, 2015-05-03 to 2015-09-18)
- Config `9219a5d5c92290f7`
- Label maturity 99.7%, attribution rate 97.6%, catalog 4,174 items, 909 cold-start users held out

## val / all

16,743 requests with a positive, 90.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4728 | – | – | – |
| two_tower | 0.2086 [0.2039, 0.2134] | 0.3553 | 0.6480 | 0.3554 | 0.1749 | 0.8339 | 0.9406 | 1.0145 | 0.9971 |
| als | 0.2220 [0.2169, 0.2268] | 0.3890 | 0.6938 | 0.3891 | 0.1834 | 0.8389 | 0.9138 | 0.9341 | – |
| ranker | 0.2877 [0.2823, 0.2928] | 0.4282 | 0.6480 | 0.4282 | 0.2533 | 0.8549 | 0.9176 | 0.8780 | – |
| ranker_als | 0.3008 [0.2955, 0.3060] | 0.4507 | 0.6938 | 0.4508 | 0.2648 | 0.8623 | 0.9147 | 0.9662 | – |

## test / all

16,564 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4748 | – | – | – |
| two_tower | 0.2320 [0.2261, 0.2374] | 0.3796 | 0.6526 | 0.3797 | 0.1971 | 0.8400 | 0.9341 | 1.0468 | 0.9979 |
| als | 0.2375 [0.2322, 0.2424] | 0.4099 | 0.7110 | 0.4099 | 0.1968 | 0.8541 | 0.9025 | 0.9862 | – |
| ranker | 0.3090 [0.3035, 0.3156] | 0.4543 | 0.6526 | 0.4544 | 0.2723 | 0.8699 | 0.8975 | 0.9673 | – |
| ranker_als | 0.3250 [0.3192, 0.3311] | 0.4832 | 0.7110 | 0.4833 | 0.2855 | 0.8777 | 0.9001 | 1.0332 | – |

## test / warm

15,773 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4749 | – | – | – |
| two_tower | 0.2305 [0.2254, 0.2364] | 0.3768 | 0.6492 | 0.3769 | 0.1960 | 0.8385 | 0.9298 | 1.0553 | 0.9979 |
| als | 0.2365 [0.2303, 0.2410] | 0.4078 | 0.7085 | 0.4078 | 0.1961 | 0.8530 | 0.8984 | 0.9944 | – |
| ranker | 0.3080 [0.3020, 0.3141] | 0.4520 | 0.6492 | 0.4521 | 0.2716 | 0.8689 | 0.8922 | 0.9751 | – |
| ranker_als | 0.3243 [0.3184, 0.3295] | 0.4821 | 0.7085 | 0.4822 | 0.2849 | 0.8769 | 0.8946 | 1.0419 | – |

## test / cold_user

791 requests with a positive, 91.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4723 | – | – | – |
| two_tower | 0.2611 [0.2361, 0.2823] | 0.4349 | 0.7193 | 0.4349 | 0.2190 | 0.8691 | 0.2920 | 0.8774 | 0.9986 |
| als | 0.2588 [0.2343, 0.2804] | 0.4513 | 0.7623 | 0.4513 | 0.2114 | 0.8764 | 0.2892 | 0.8214 | – |
| ranker | 0.3297 [0.3015, 0.3522] | 0.5000 | 0.7193 | 0.5006 | 0.2860 | 0.8884 | 0.2774 | 0.8104 | – |
| ranker_als | 0.3381 [0.3099, 0.3586] | 0.5063 | 0.7623 | 0.5070 | 0.2971 | 0.8938 | 0.2937 | 0.8602 | – |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| ranker_als | ndcg@10 | val / all | 0.3008 | ranker (0.2877) | +4.6% [+3.8%, +5.4%] | +0.0% | PASS |
| ranker_als | ndcg@10 | test / all | 0.3250 | ranker (0.3090) | +5.2% [+4.2%, +6.0%] | +0.0% | PASS |
| ranker_als | ndcg@10 | test / all | 0.3250 | two_tower (0.2320) | +40.1% [+38.0%, +42.4%] | +5.0% | PASS |
| ranker_als | ece | test / all | 0.0002 | – | – | ≤ 0.0500 | PASS |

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
