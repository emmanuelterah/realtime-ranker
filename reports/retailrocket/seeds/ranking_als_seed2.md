# Evaluation report

- Snapshot `875cd581f131b813` (1,683,829 events, 2015-05-03 to 2015-09-18)
- Config `9ab77dbc16aacb75`
- Label maturity 99.7%, attribution rate 97.6%, catalog 4,174 items, 909 cold-start users held out

## val / all

16,743 requests with a positive, 90.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4728 | – | – | – |
| two_tower | 0.2386 [0.2331, 0.2431] | 0.4138 | 0.7044 | 0.4138 | 0.1962 | 0.8606 | 0.9748 | 0.7905 | 0.9994 |
| als | 0.2221 [0.2172, 0.2267] | 0.3895 | 0.6946 | 0.3895 | 0.1834 | 0.8388 | 0.9104 | 0.9368 | – |
| ranker | 0.3104 [0.3046, 0.3159] | 0.4694 | 0.7044 | 0.4694 | 0.2713 | 0.8644 | 0.9363 | 0.8429 | – |
| ranker_als | 0.3004 [0.2951, 0.3052] | 0.4522 | 0.6946 | 0.4522 | 0.2637 | 0.8628 | 0.9169 | 0.9608 | – |

## test / all

16,564 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4748 | – | – | – |
| two_tower | 0.2564 [0.2511, 0.2618] | 0.4346 | 0.7189 | 0.4347 | 0.2124 | 0.8693 | 0.9617 | 0.8614 | 0.9994 |
| als | 0.2367 [0.2306, 0.2417] | 0.4097 | 0.7102 | 0.4097 | 0.1958 | 0.8542 | 0.9027 | 0.9872 | – |
| ranker | 0.3335 [0.3282, 0.3402] | 0.4971 | 0.7189 | 0.4972 | 0.2924 | 0.8777 | 0.9102 | 0.9305 | – |
| ranker_als | 0.3252 [0.3194, 0.3311] | 0.4844 | 0.7102 | 0.4845 | 0.2854 | 0.8769 | 0.9032 | 1.0218 | – |

## test / warm

15,773 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4749 | – | – | – |
| two_tower | 0.2556 [0.2503, 0.2604] | 0.4326 | 0.7168 | 0.4327 | 0.2119 | 0.8682 | 0.9588 | 0.8682 | 0.9994 |
| als | 0.2354 [0.2294, 0.2401] | 0.4080 | 0.7076 | 0.4080 | 0.1947 | 0.8532 | 0.8987 | 0.9946 | – |
| ranker | 0.3328 [0.3265, 0.3385] | 0.4954 | 0.7168 | 0.4955 | 0.2919 | 0.8769 | 0.9068 | 0.9372 | – |
| ranker_als | 0.3246 [0.3184, 0.3299] | 0.4832 | 0.7076 | 0.4833 | 0.2849 | 0.8761 | 0.8970 | 1.0307 | – |

## test / cold_user

791 requests with a positive, 91.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4723 | – | – | – |
| two_tower | 0.2729 [0.2487, 0.2931] | 0.4741 | 0.7598 | 0.4741 | 0.2228 | 0.8912 | 0.3687 | 0.7250 | 0.9993 |
| als | 0.2610 [0.2337, 0.2809] | 0.4437 | 0.7623 | 0.4437 | 0.2173 | 0.8726 | 0.2837 | 0.8381 | – |
| ranker | 0.3479 [0.3215, 0.3717] | 0.5303 | 0.7598 | 0.5310 | 0.3012 | 0.8946 | 0.3186 | 0.7976 | – |
| ranker_als | 0.3373 [0.3089, 0.3587] | 0.5076 | 0.7623 | 0.5082 | 0.2958 | 0.8927 | 0.2897 | 0.8453 | – |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| ranker_als | ndcg@10 | val / all | 0.3004 | ranker (0.3104) | -3.2% [-4.0%, -2.5%] | +0.0% | FAIL |
| ranker_als | ndcg@10 | test / all | 0.3252 | ranker (0.3335) | -2.5% [-3.1%, -1.9%] | +0.0% | FAIL |
| ranker_als | ndcg@10 | test / all | 0.3252 | two_tower (0.2564) | +26.8% [+25.3%, +28.4%] | +5.0% | PASS |
| ranker_als | ece | test / all | 0.0003 | – | – | ≤ 0.0500 | PASS |

## ranker diagnostics (test fit)

- 150 trees trained on 27,991 requests; calibrated on the next 6,878 (validation NDCG@10 0.5911).
- Calibration: ECE 0.0005 over all candidates, 0.0046 over each top 10; mean predicted 0.0073 against a positive rate of 0.0077.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| retrieval_score | 524,659.8 | 0.6610 |
| item_in_history | 419,561.3 | 0.1079 |
| retrieval_rank | 343,683.1 | 0.0798 |
| item_category | 157,464.1 | 0.1485 |
| item_history_position | 119,697.7 | 0.0376 |
| user_category_share | 96,554.7 | 0.3764 |
| item_pop_1d | 55,039.1 | 0.2181 |
| user_item_count | 35,959.7 | 0.0095 |
| item_view_rate_7d | 29,528.3 | 0.1188 |
| user_history_len | 26,031.3 | 0.0162 |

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
