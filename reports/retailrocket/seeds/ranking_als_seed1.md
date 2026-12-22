# Evaluation report

- Snapshot `875cd581f131b813` (1,683,829 events, 2015-05-03 to 2015-09-18)
- Config `990797e86d8ff87a`
- Label maturity 99.7%, attribution rate 97.6%, catalog 4,174 items, 909 cold-start users held out

## val / all

16,743 requests with a positive, 90.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4728 | – | – | – |
| two_tower | 0.2391 [0.2343, 0.2440] | 0.4152 | 0.7064 | 0.4152 | 0.1964 | 0.8615 | 0.9744 | 0.7603 | 0.9994 |
| als | 0.2220 [0.2169, 0.2268] | 0.3890 | 0.6938 | 0.3891 | 0.1834 | 0.8389 | 0.9138 | 0.9341 | – |
| ranker | 0.3107 [0.3050, 0.3159] | 0.4677 | 0.7064 | 0.4678 | 0.2722 | 0.8656 | 0.9396 | 0.8220 | – |
| ranker_als | 0.3008 [0.2955, 0.3060] | 0.4507 | 0.6938 | 0.4508 | 0.2648 | 0.8623 | 0.9147 | 0.9662 | – |

## test / all

16,564 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4748 | – | – | – |
| two_tower | 0.2613 [0.2557, 0.2665] | 0.4397 | 0.7211 | 0.4398 | 0.2169 | 0.8696 | 0.9617 | 0.8395 | 0.9996 |
| als | 0.2375 [0.2322, 0.2424] | 0.4099 | 0.7110 | 0.4099 | 0.1968 | 0.8541 | 0.9025 | 0.9862 | – |
| ranker | 0.3334 [0.3280, 0.3401] | 0.4959 | 0.7211 | 0.4960 | 0.2926 | 0.8764 | 0.9075 | 0.9034 | – |
| ranker_als | 0.3250 [0.3192, 0.3311] | 0.4832 | 0.7110 | 0.4833 | 0.2855 | 0.8777 | 0.9001 | 1.0332 | – |

## test / warm

15,773 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4749 | – | – | – |
| two_tower | 0.2602 [0.2547, 0.2650] | 0.4376 | 0.7190 | 0.4376 | 0.2161 | 0.8686 | 0.9605 | 0.8460 | 0.9996 |
| als | 0.2365 [0.2303, 0.2410] | 0.4078 | 0.7085 | 0.4078 | 0.1961 | 0.8530 | 0.8984 | 0.9944 | – |
| ranker | 0.3330 [0.3270, 0.3387] | 0.4950 | 0.7190 | 0.4951 | 0.2924 | 0.8756 | 0.9046 | 0.9098 | – |
| ranker_als | 0.3243 [0.3184, 0.3295] | 0.4821 | 0.7085 | 0.4822 | 0.2849 | 0.8769 | 0.8946 | 1.0419 | – |

## test / cold_user

791 requests with a positive, 91.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4723 | – | – | – |
| two_tower | 0.2828 [0.2590, 0.3053] | 0.4823 | 0.7636 | 0.4829 | 0.2332 | 0.8904 | 0.3701 | 0.7095 | 0.9995 |
| als | 0.2588 [0.2343, 0.2804] | 0.4513 | 0.7623 | 0.4513 | 0.2114 | 0.8764 | 0.2892 | 0.8214 | – |
| ranker | 0.3402 [0.3134, 0.3642] | 0.5126 | 0.7636 | 0.5133 | 0.2975 | 0.8933 | 0.3155 | 0.7766 | – |
| ranker_als | 0.3381 [0.3099, 0.3586] | 0.5063 | 0.7623 | 0.5070 | 0.2971 | 0.8938 | 0.2937 | 0.8602 | – |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| ranker_als | ndcg@10 | val / all | 0.3008 | ranker (0.3107) | -3.2% [-4.0%, -2.5%] | +0.0% | FAIL |
| ranker_als | ndcg@10 | test / all | 0.3250 | ranker (0.3334) | -2.5% [-3.2%, -1.9%] | +0.0% | FAIL |
| ranker_als | ndcg@10 | test / all | 0.3250 | two_tower (0.2613) | +24.4% [+23.1%, +26.0%] | +5.0% | PASS |
| ranker_als | ece | test / all | 0.0002 | – | – | ≤ 0.0500 | PASS |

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
