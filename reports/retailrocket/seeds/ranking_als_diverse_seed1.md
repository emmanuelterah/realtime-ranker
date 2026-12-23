# Evaluation report

- Snapshot `875cd581f131b813` (1,683,829 events, 2015-05-03 to 2015-09-18)
- Config `ec5cd4c6b22fa61d`
- Label maturity 99.7%, attribution rate 97.6%, catalog 4,174 items, 909 cold-start users held out

## val / all

16,743 requests with a positive, 90.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4728 | – | – | – |
| ranker_als | 0.3008 [0.2955, 0.3060] | 0.4507 | 0.6938 | 0.4508 | 0.2648 | 0.8623 | 0.9147 | 0.9662 | – |
| ranker_als_diverse | 0.2995 [0.2945, 0.3047] | 0.4477 | 0.6938 | 0.4478 | 0.2628 | 0.8623 | 0.9181 | 1.2111 | – |

## test / all

16,564 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4748 | – | – | – |
| ranker_als | 0.3250 [0.3192, 0.3311] | 0.4832 | 0.7110 | 0.4833 | 0.2855 | 0.8777 | 0.9001 | 1.0332 | – |
| ranker_als_diverse | 0.3238 [0.3186, 0.3297] | 0.4797 | 0.7110 | 0.4798 | 0.2839 | 0.8777 | 0.8953 | 1.3143 | – |

## test / warm

15,773 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4749 | – | – | – |
| ranker_als | 0.3243 [0.3184, 0.3295] | 0.4821 | 0.7085 | 0.4822 | 0.2849 | 0.8769 | 0.8946 | 1.0419 | – |
| ranker_als_diverse | 0.3231 [0.3172, 0.3284] | 0.4783 | 0.7085 | 0.4783 | 0.2833 | 0.8769 | 0.8893 | 1.3216 | – |

## test / cold_user

791 requests with a positive, 91.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4723 | – | – | – |
| ranker_als | 0.3381 [0.3099, 0.3586] | 0.5063 | 0.7623 | 0.5070 | 0.2971 | 0.8938 | 0.2937 | 0.8602 | – |
| ranker_als_diverse | 0.3389 [0.3107, 0.3585] | 0.5089 | 0.7623 | 0.5095 | 0.2956 | 0.8938 | 0.2952 | 1.1678 | – |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| ranker_als_diverse | diversity@10 | test / all | 1.3143 | ranker_als (1.0332) | +27.2% [+26.3%, +27.9%] | +0.0% | PASS |
| ranker_als_diverse | ndcg@10 | test / all | 0.3238 | ranker_als (0.3250) | -0.4% [-0.6%, -0.2%] | -1.0% | PASS |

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
