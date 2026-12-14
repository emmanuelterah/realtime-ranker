# Evaluation report

- Snapshot `875cd581f131b813` (1,683,829 events, 2015-05-03 to 2015-09-18)
- Config `f6806f9410613c2b`
- Label maturity 99.7%, attribution rate 97.6%, catalog 4,174 items, 909 cold-start users held out

## val / all

16,743 requests with a positive, 90.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4728 | – | – | – |
| two_tower | 0.2093 [0.2041, 0.2142] | 0.3563 | 0.6471 | 0.3564 | 0.1755 | 0.8316 | 0.9451 | 0.9806 | 0.9979 |
| als | 0.2226 [0.2172, 0.2275] | 0.3879 | 0.6923 | 0.3879 | 0.1846 | 0.8406 | 0.9106 | 0.9370 | – |
| ranker | 0.2871 [0.2820, 0.2928] | 0.4287 | 0.6471 | 0.4288 | 0.2524 | 0.8579 | 0.9231 | 0.8668 | – |
| ranker_als | 0.2994 [0.2943, 0.3050] | 0.4506 | 0.6923 | 0.4506 | 0.2630 | 0.8645 | 0.9195 | 0.9653 | – |

## test / all

16,564 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4748 | – | – | – |
| two_tower | 0.2303 [0.2240, 0.2357] | 0.3809 | 0.6569 | 0.3809 | 0.1945 | 0.8429 | 0.9360 | 1.0499 | 0.9978 |
| als | 0.2366 [0.2304, 0.2414] | 0.4081 | 0.7125 | 0.4081 | 0.1962 | 0.8547 | 0.8991 | 0.9923 | – |
| ranker | 0.3112 [0.3051, 0.3179] | 0.4581 | 0.6569 | 0.4582 | 0.2739 | 0.8688 | 0.8939 | 0.9392 | – |
| ranker_als | 0.3256 [0.3199, 0.3317] | 0.4847 | 0.7125 | 0.4848 | 0.2859 | 0.8779 | 0.9008 | 1.0321 | – |

## test / warm

15,773 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4749 | – | – | – |
| two_tower | 0.2282 [0.2228, 0.2334] | 0.3776 | 0.6529 | 0.3777 | 0.1927 | 0.8414 | 0.9327 | 1.0581 | 0.9979 |
| als | 0.2356 [0.2297, 0.2403] | 0.4063 | 0.7098 | 0.4063 | 0.1955 | 0.8538 | 0.8924 | 1.0012 | – |
| ranker | 0.3101 [0.3036, 0.3156] | 0.4559 | 0.6529 | 0.4560 | 0.2730 | 0.8677 | 0.8896 | 0.9469 | – |
| ranker_als | 0.3249 [0.3189, 0.3300] | 0.4835 | 0.7098 | 0.4835 | 0.2852 | 0.8770 | 0.8946 | 1.0407 | – |

## test / cold_user

791 requests with a positive, 91.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4723 | – | – | – |
| two_tower | 0.2723 [0.2451, 0.2941] | 0.4463 | 0.7383 | 0.4463 | 0.2299 | 0.8726 | 0.2980 | 0.8854 | 0.9977 |
| als | 0.2561 [0.2309, 0.2787] | 0.4437 | 0.7661 | 0.4437 | 0.2116 | 0.8743 | 0.2856 | 0.8145 | – |
| ranker | 0.3335 [0.3059, 0.3548] | 0.5025 | 0.7383 | 0.5032 | 0.2908 | 0.8908 | 0.2786 | 0.7857 | – |
| ranker_als | 0.3401 [0.3102, 0.3607] | 0.5089 | 0.7661 | 0.5095 | 0.2988 | 0.8959 | 0.2877 | 0.8614 | – |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| ranker_als | ndcg@10 | val / all | 0.2994 | ranker (0.2871) | +4.3% [+3.3%, +5.1%] | +0.0% | PASS |
| ranker_als | ndcg@10 | test / all | 0.3256 | ranker (0.3112) | +4.6% [+3.9%, +5.6%] | +0.0% | PASS |
| ranker_als | ndcg@10 | test / all | 0.3256 | two_tower (0.2303) | +41.4% [+39.3%, +43.9%] | +5.0% | PASS |
| ranker_als | ece | test / all | 0.0003 | – | – | ≤ 0.0500 | PASS |

## ranker diagnostics (test fit)

- 150 trees trained on 27,991 requests; calibrated on the next 6,878 (validation NDCG@10 0.6471).
- Calibration: ECE 0.0003 over all candidates, 0.0024 over each top 10; mean predicted 0.0073 against a positive rate of 0.0070.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| item_in_history | 725,759.4 | 0.1314 |
| user_category_share | 209,956.7 | 0.6857 |
| retrieval_score | 196,101.6 | 0.4432 |
| item_history_position | 153,694.7 | 0.0502 |
| item_category | 142,921.1 | 0.2026 |
| retrieval_rank | 98,216.5 | 0.0646 |
| item_pop_1d | 45,939.5 | 0.2095 |
| user_item_count | 42,940.8 | 0.0109 |
| user_history_len | 33,703.3 | 0.0291 |
| item_view_rate_7d | 26,605.4 | 0.1288 |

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
