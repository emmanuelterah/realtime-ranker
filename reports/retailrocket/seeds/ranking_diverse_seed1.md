# Evaluation report

- Snapshot `875cd581f131b813` (1,683,829 events, 2015-05-03 to 2015-09-18)
- Config `bf3aafb93eab0c93`
- Label maturity 99.7%, attribution rate 97.6%, catalog 4,174 items, 909 cold-start users held out

## val / all

16,743 requests with a positive, 90.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4728 | – | – | – |
| two_tower | 0.2391 [0.2343, 0.2440] | 0.4152 | 0.7064 | 0.4152 | 0.1964 | 0.8615 | 0.9744 | 0.7603 | 0.9994 |
| ranker | 0.3107 [0.3050, 0.3159] | 0.4677 | 0.7064 | 0.4678 | 0.2722 | 0.8656 | 0.9396 | 0.8220 | – |
| ranker_diverse | 0.3091 [0.3035, 0.3147] | 0.4633 | 0.7064 | 0.4634 | 0.2707 | 0.8656 | 0.9384 | 1.0402 | – |
| ranker_als | 0.3008 [0.2955, 0.3060] | 0.4507 | 0.6938 | 0.4508 | 0.2648 | 0.8623 | 0.9147 | 0.9662 | – |
| ranker_als_diverse | 0.3001 [0.2951, 0.3053] | 0.4489 | 0.6938 | 0.4490 | 0.2636 | 0.8623 | 0.9176 | 1.1339 | – |

## test / all

16,564 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4748 | – | – | – |
| two_tower | 0.2613 [0.2557, 0.2665] | 0.4397 | 0.7211 | 0.4398 | 0.2169 | 0.8696 | 0.9617 | 0.8395 | 0.9996 |
| ranker | 0.3334 [0.3280, 0.3401] | 0.4959 | 0.7211 | 0.4960 | 0.2926 | 0.8764 | 0.9075 | 0.9034 | – |
| ranker_diverse | 0.3320 [0.3264, 0.3387] | 0.4917 | 0.7211 | 0.4918 | 0.2913 | 0.8764 | 0.9003 | 1.1769 | – |
| ranker_als | 0.3250 [0.3192, 0.3311] | 0.4832 | 0.7110 | 0.4833 | 0.2855 | 0.8777 | 0.9001 | 1.0332 | – |
| ranker_als_diverse | 0.3245 [0.3192, 0.3303] | 0.4819 | 0.7110 | 0.4819 | 0.2845 | 0.8777 | 0.8972 | 1.2348 | – |

## test / warm

15,773 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4749 | – | – | – |
| two_tower | 0.2602 [0.2547, 0.2650] | 0.4376 | 0.7190 | 0.4376 | 0.2161 | 0.8686 | 0.9605 | 0.8460 | 0.9996 |
| ranker | 0.3330 [0.3270, 0.3387] | 0.4950 | 0.7190 | 0.4951 | 0.2924 | 0.8756 | 0.9046 | 0.9098 | – |
| ranker_diverse | 0.3317 [0.3256, 0.3373] | 0.4908 | 0.7190 | 0.4909 | 0.2911 | 0.8756 | 0.8967 | 1.1831 | – |
| ranker_als | 0.3243 [0.3184, 0.3295] | 0.4821 | 0.7085 | 0.4822 | 0.2849 | 0.8769 | 0.8946 | 1.0419 | – |
| ranker_als_diverse | 0.3237 [0.3181, 0.3291] | 0.4806 | 0.7085 | 0.4806 | 0.2839 | 0.8769 | 0.8912 | 1.2419 | – |

## test / cold_user

791 requests with a positive, 91.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4723 | – | – | – |
| two_tower | 0.2828 [0.2590, 0.3053] | 0.4823 | 0.7636 | 0.4829 | 0.2332 | 0.8904 | 0.3701 | 0.7095 | 0.9995 |
| ranker | 0.3402 [0.3134, 0.3642] | 0.5126 | 0.7636 | 0.5133 | 0.2975 | 0.8933 | 0.3155 | 0.7766 | – |
| ranker_diverse | 0.3386 [0.3104, 0.3616] | 0.5089 | 0.7636 | 0.5095 | 0.2953 | 0.8933 | 0.3182 | 1.0534 | – |
| ranker_als | 0.3381 [0.3099, 0.3586] | 0.5063 | 0.7623 | 0.5070 | 0.2971 | 0.8938 | 0.2937 | 0.8602 | – |
| ranker_als_diverse | 0.3386 [0.3108, 0.3580] | 0.5076 | 0.7623 | 0.5082 | 0.2963 | 0.8938 | 0.2952 | 1.0925 | – |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| ranker_diverse | diversity@10 | test / all | 1.1769 | ranker (0.9034) | +30.3% [+29.3%, +31.1%] | +0.0% | PASS |
| ranker_diverse | ndcg@10 | test / all | 0.3320 | ranker (0.3334) | -0.4% [-0.6%, -0.2%] | -1.0% | PASS |
| ranker_als_diverse | diversity@10 | test / all | 1.2348 | ranker_als (1.0332) | +19.5% [+18.9%, +20.0%] | +0.0% | PASS |
| ranker_als_diverse | ndcg@10 | test / all | 0.3245 | ranker_als (0.3250) | -0.2% [-0.3%, +0.0%] | -1.0% | PASS |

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
