# Evaluation report

- Snapshot `875cd581f131b813` (1,683,829 events, 2015-05-03 to 2015-09-18)
- Config `462938579cc72325`
- Label maturity 99.7%, attribution rate 97.6%, catalog 4,174 items, 909 cold-start users held out

## val / all

16,743 requests with a positive, 90.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4728 | – | – | – |
| ranker_als | 0.3004 [0.2951, 0.3052] | 0.4522 | 0.6946 | 0.4522 | 0.2637 | 0.8628 | 0.9169 | 0.9608 | – |
| ranker_als_diverse | 0.2986 [0.2934, 0.3038] | 0.4472 | 0.6946 | 0.4472 | 0.2618 | 0.8628 | 0.9176 | 1.1974 | – |

## test / all

16,564 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4748 | – | – | – |
| ranker_als | 0.3252 [0.3194, 0.3311] | 0.4844 | 0.7102 | 0.4845 | 0.2854 | 0.8769 | 0.9032 | 1.0218 | – |
| ranker_als_diverse | 0.3237 [0.3183, 0.3301] | 0.4799 | 0.7102 | 0.4800 | 0.2837 | 0.8769 | 0.8970 | 1.3010 | – |

## test / warm

15,773 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4749 | – | – | – |
| ranker_als | 0.3246 [0.3184, 0.3299] | 0.4832 | 0.7076 | 0.4833 | 0.2849 | 0.8761 | 0.8970 | 1.0307 | – |
| ranker_als_diverse | 0.3230 [0.3170, 0.3283] | 0.4784 | 0.7076 | 0.4785 | 0.2832 | 0.8761 | 0.8910 | 1.3087 | – |

## test / cold_user

791 requests with a positive, 91.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4723 | – | – | – |
| ranker_als | 0.3373 [0.3089, 0.3587] | 0.5076 | 0.7623 | 0.5082 | 0.2958 | 0.8927 | 0.2897 | 0.8453 | – |
| ranker_als_diverse | 0.3375 [0.3080, 0.3583] | 0.5089 | 0.7623 | 0.5095 | 0.2940 | 0.8927 | 0.2925 | 1.1484 | – |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| ranker_als_diverse | diversity@10 | test / all | 1.3010 | ranker_als (1.0218) | +27.3% [+26.6%, +27.9%] | +0.0% | PASS |
| ranker_als_diverse | ndcg@10 | test / all | 0.3237 | ranker_als (0.3252) | -0.5% [-0.7%, -0.2%] | -1.0% | PASS |

## ranker_als diagnostics (test fit)

- 150 trees trained on 27,991 requests; calibrated on the next 6,878 (validation NDCG@10 0.6118).
- Calibration: ECE 0.0003 over all candidates, 0.0032 over each top 10; mean predicted 0.0078 against a positive rate of 0.0076.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| item_in_history | 594,586.1 | 0.1651 |
| retrieval_rank | 366,750.7 | 0.1696 |
| user_category_share | 244,815.3 | 0.5805 |
| item_category | 156,994.4 | 0.1383 |
| item_history_position | 154,014.0 | 0.0324 |
| retrieval_score | 71,466.9 | 0.4835 |
| item_pop_1d | 52,007.3 | 0.1908 |
| user_item_count | 36,282.5 | 0.0126 |
| user_history_len | 36,013.7 | 0.0794 |
| item_view_rate_7d | 26,235.2 | 0.1166 |

`logged_order` is the slate in the order it was shown. Models with history fall back to context popularity for requests without it.
