# Evaluation report

- Snapshot `875cd581f131b813` (1,683,829 events, 2015-05-03 to 2015-09-18)
- Config `c368a1e510fff889`
- Label maturity 99.7%, attribution rate 97.6%, catalog 4,174 items, 909 cold-start users held out

## val / all

16,743 requests with a positive, 90.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4728 | – | – | – |
| two_tower | 0.2093 [0.2041, 0.2142] | 0.3563 | 0.6471 | 0.3564 | 0.1755 | 0.8316 | 0.9451 | 0.9806 | 0.9979 |
| ranker | 0.2871 [0.2820, 0.2928] | 0.4287 | 0.6471 | 0.4288 | 0.2524 | 0.8579 | 0.9231 | 0.8668 | – |
| ranker_diverse | 0.2856 [0.2804, 0.2909] | 0.4242 | 0.6471 | 0.4243 | 0.2508 | 0.8579 | 0.9193 | 1.1284 | – |
| ranker_als | 0.2994 [0.2943, 0.3050] | 0.4506 | 0.6923 | 0.4506 | 0.2630 | 0.8645 | 0.9195 | 0.9653 | – |
| ranker_als_diverse | 0.2982 [0.2935, 0.3038] | 0.4476 | 0.6923 | 0.4476 | 0.2610 | 0.8645 | 0.9190 | 1.2046 | – |

## test / all

16,564 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4748 | – | – | – |
| two_tower | 0.2303 [0.2240, 0.2357] | 0.3809 | 0.6569 | 0.3809 | 0.1945 | 0.8429 | 0.9360 | 1.0499 | 0.9978 |
| ranker | 0.3112 [0.3051, 0.3179] | 0.4581 | 0.6569 | 0.4582 | 0.2739 | 0.8688 | 0.8939 | 0.9392 | – |
| ranker_diverse | 0.3094 [0.3033, 0.3157] | 0.4529 | 0.6569 | 0.4530 | 0.2721 | 0.8688 | 0.8893 | 1.3092 | – |
| ranker_als | 0.3256 [0.3199, 0.3317] | 0.4847 | 0.7125 | 0.4848 | 0.2859 | 0.8779 | 0.9008 | 1.0321 | – |
| ranker_als_diverse | 0.3240 [0.3184, 0.3298] | 0.4793 | 0.7125 | 0.4794 | 0.2842 | 0.8779 | 0.8989 | 1.3194 | – |

## test / warm

15,773 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4749 | – | – | – |
| two_tower | 0.2282 [0.2228, 0.2334] | 0.3776 | 0.6529 | 0.3777 | 0.1927 | 0.8414 | 0.9327 | 1.0581 | 0.9979 |
| ranker | 0.3101 [0.3036, 0.3156] | 0.4559 | 0.6529 | 0.4560 | 0.2730 | 0.8677 | 0.8896 | 0.9469 | – |
| ranker_diverse | 0.3083 [0.3019, 0.3143] | 0.4506 | 0.6529 | 0.4507 | 0.2713 | 0.8677 | 0.8848 | 1.3179 | – |
| ranker_als | 0.3249 [0.3189, 0.3300] | 0.4835 | 0.7098 | 0.4835 | 0.2852 | 0.8770 | 0.8946 | 1.0407 | – |
| ranker_als_diverse | 0.3232 [0.3177, 0.3285] | 0.4778 | 0.7098 | 0.4779 | 0.2836 | 0.8770 | 0.8929 | 1.3268 | – |

## test / cold_user

791 requests with a positive, 91.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4723 | – | – | – |
| two_tower | 0.2723 [0.2451, 0.2941] | 0.4463 | 0.7383 | 0.4463 | 0.2299 | 0.8726 | 0.2980 | 0.8854 | 0.9977 |
| ranker | 0.3335 [0.3059, 0.3548] | 0.5025 | 0.7383 | 0.5032 | 0.2908 | 0.8908 | 0.2786 | 0.7857 | – |
| ranker_diverse | 0.3312 [0.3033, 0.3535] | 0.4975 | 0.7383 | 0.4981 | 0.2882 | 0.8908 | 0.2827 | 1.1343 | – |
| ranker_als | 0.3401 [0.3102, 0.3607] | 0.5089 | 0.7661 | 0.5095 | 0.2988 | 0.8959 | 0.2877 | 0.8614 | – |
| ranker_als_diverse | 0.3400 [0.3102, 0.3611] | 0.5089 | 0.7661 | 0.5095 | 0.2972 | 0.8959 | 0.2942 | 1.1723 | – |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| ranker_diverse | diversity@10 | test / all | 1.3092 | ranker (0.9392) | +39.4% [+38.2%, +40.4%] | +0.0% | PASS |
| ranker_diverse | ndcg@10 | test / all | 0.3094 | ranker (0.3112) | -0.6% [-0.8%, -0.3%] | -1.0% | PASS |
| ranker_als_diverse | diversity@10 | test / all | 1.3194 | ranker_als (1.0321) | +27.8% [+27.1%, +28.5%] | +0.0% | PASS |
| ranker_als_diverse | ndcg@10 | test / all | 0.3240 | ranker_als (0.3256) | -0.5% [-0.8%, -0.3%] | -1.0% | PASS |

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
