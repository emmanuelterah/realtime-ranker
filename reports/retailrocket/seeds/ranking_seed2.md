# Evaluation report

- Snapshot `875cd581f131b813` (1,683,829 events, 2015-05-03 to 2015-09-18)
- Config `0fd04ca24def5098`
- Label maturity 99.7%, attribution rate 97.6%, catalog 4,174 items, 909 cold-start users held out

## val / all

16,743 requests with a positive, 90.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4728 | – | – | – |
| global_popularity | 0.0163 [0.0146, 0.0178] | 0.0299 | 0.1250 | 0.0299 | 0.0154 | 0.4916 | 0.0024 | 2.4464 | – |
| context_popularity | 0.0163 [0.0146, 0.0178] | 0.0299 | 0.1250 | 0.0299 | 0.0154 | 0.4916 | 0.0024 | 2.4464 | – |
| two_tower | 0.2386 [0.2331, 0.2431] | 0.4138 | 0.7044 | 0.4138 | 0.1962 | 0.8606 | 0.9748 | 0.7905 | 0.9994 |
| ranker_frozen | 0.3015 [0.2953, 0.3069] | 0.4591 | 0.7044 | 0.4592 | 0.2629 | 0.8572 | 0.9629 | 0.8260 | – |
| ranker | 0.3104 [0.3046, 0.3159] | 0.4694 | 0.7044 | 0.4694 | 0.2713 | 0.8644 | 0.9363 | 0.8429 | – |

## test / all

16,564 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4748 | – | – | – |
| global_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| two_tower | 0.2564 [0.2511, 0.2618] | 0.4346 | 0.7189 | 0.4347 | 0.2124 | 0.8693 | 0.9617 | 0.8614 | 0.9994 |
| ranker_frozen | 0.3263 [0.3207, 0.3328] | 0.4832 | 0.7189 | 0.4833 | 0.2873 | 0.8701 | 0.9466 | 0.9045 | – |
| ranker | 0.3335 [0.3282, 0.3402] | 0.4971 | 0.7189 | 0.4972 | 0.2924 | 0.8777 | 0.9102 | 0.9305 | – |

## test / warm

15,773 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4749 | – | – | – |
| global_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| two_tower | 0.2556 [0.2503, 0.2604] | 0.4326 | 0.7168 | 0.4327 | 0.2119 | 0.8682 | 0.9588 | 0.8682 | 0.9994 |
| ranker_frozen | 0.3260 [0.3196, 0.3317] | 0.4816 | 0.7168 | 0.4816 | 0.2874 | 0.8689 | 0.9442 | 0.9117 | – |
| ranker | 0.3328 [0.3265, 0.3385] | 0.4954 | 0.7168 | 0.4955 | 0.2919 | 0.8769 | 0.9068 | 0.9372 | – |

## test / cold_user

791 requests with a positive, 91.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4723 | – | – | – |
| global_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| two_tower | 0.2729 [0.2487, 0.2931] | 0.4741 | 0.7598 | 0.4741 | 0.2228 | 0.8912 | 0.3687 | 0.7250 | 0.9993 |
| ranker_frozen | 0.3328 [0.3036, 0.3564] | 0.5171 | 0.7598 | 0.5171 | 0.2852 | 0.8938 | 0.3416 | 0.7606 | – |
| ranker | 0.3479 [0.3215, 0.3717] | 0.5303 | 0.7598 | 0.5310 | 0.3012 | 0.8946 | 0.3186 | 0.7976 | – |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| ranker | ndcg@10 | test / all | 0.3335 | two_tower (0.2564) | +30.1% [+28.7%, +31.8%] | +5.0% | PASS |
| ranker | ece | test / all | 0.0005 | – | – | ≤ 0.0500 | PASS |

## ranker_frozen diagnostics (test fit)

- 150 trees trained on 27,991 requests; calibrated on the next 6,878 (validation NDCG@10 0.5824).
- Calibration: ECE 0.0006 over all candidates, 0.0049 over each top 10; mean predicted 0.0072 against a positive rate of 0.0077.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| item_in_history | 597,372.6 | 0.1269 |
| retrieval_score | 475,249.7 | 0.6898 |
| retrieval_rank | 203,769.6 | 0.0551 |
| item_history_position | 164,062.4 | 0.0446 |
| item_category | 147,608.5 | 0.1530 |
| user_category_share | 76,029.5 | 0.3784 |
| user_item_count | 32,877.3 | 0.0105 |
| user_history_len | 31,765.2 | 0.0371 |
| item_view_rate_7d | 17,069.9 | 0.0934 |
| item_impressions_7d | 10,810.8 | 0.0328 |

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

`logged_order` is the slate in the order it was shown. Models with history fall back to context popularity for requests without it.
