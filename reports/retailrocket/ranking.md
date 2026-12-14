# Evaluation report

- Snapshot `875cd581f131b813` (1,683,829 events, 2015-05-03 to 2015-09-18)
- Config `5c07cadb2095915c`
- Label maturity 99.7%, attribution rate 97.6%, catalog 4,174 items, 909 cold-start users held out

## val / all

16,743 requests with a positive, 90.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4728 | – | – | – |
| global_popularity | 0.0163 [0.0146, 0.0178] | 0.0299 | 0.1250 | 0.0299 | 0.0154 | 0.4916 | 0.0024 | 2.4464 | – |
| context_popularity | 0.0163 [0.0146, 0.0178] | 0.0299 | 0.1250 | 0.0299 | 0.0154 | 0.4916 | 0.0024 | 2.4464 | – |
| two_tower | 0.2093 [0.2041, 0.2142] | 0.3563 | 0.6471 | 0.3564 | 0.1755 | 0.8316 | 0.9451 | 0.9806 | 0.9979 |
| ranker_frozen | 0.2811 [0.2755, 0.2862] | 0.4173 | 0.6471 | 0.4173 | 0.2484 | 0.8509 | 0.9528 | 0.8569 | – |
| ranker | 0.2871 [0.2820, 0.2928] | 0.4287 | 0.6471 | 0.4288 | 0.2524 | 0.8579 | 0.9231 | 0.8668 | – |

## test / all

16,564 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4748 | – | – | – |
| global_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| two_tower | 0.2303 [0.2240, 0.2357] | 0.3809 | 0.6569 | 0.3809 | 0.1945 | 0.8429 | 0.9360 | 1.0499 | 0.9978 |
| ranker_frozen | 0.3029 [0.2963, 0.3091] | 0.4449 | 0.6569 | 0.4449 | 0.2672 | 0.8596 | 0.9310 | 0.9088 | – |
| ranker | 0.3112 [0.3051, 0.3179] | 0.4581 | 0.6569 | 0.4582 | 0.2739 | 0.8688 | 0.8939 | 0.9392 | – |

## test / warm

15,773 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4749 | – | – | – |
| global_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| two_tower | 0.2282 [0.2228, 0.2334] | 0.3776 | 0.6529 | 0.3777 | 0.1927 | 0.8414 | 0.9327 | 1.0581 | 0.9979 |
| ranker_frozen | 0.3017 [0.2952, 0.3078] | 0.4427 | 0.6529 | 0.4428 | 0.2663 | 0.8582 | 0.9260 | 0.9162 | – |
| ranker | 0.3101 [0.3036, 0.3156] | 0.4559 | 0.6529 | 0.4560 | 0.2730 | 0.8677 | 0.8896 | 0.9469 | – |

## test / cold_user

791 requests with a positive, 91.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4723 | – | – | – |
| global_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| two_tower | 0.2723 [0.2451, 0.2941] | 0.4463 | 0.7383 | 0.4463 | 0.2299 | 0.8726 | 0.2980 | 0.8854 | 0.9977 |
| ranker_frozen | 0.3258 [0.2961, 0.3490] | 0.4874 | 0.7383 | 0.4880 | 0.2855 | 0.8860 | 0.2935 | 0.7613 | – |
| ranker | 0.3335 [0.3059, 0.3548] | 0.5025 | 0.7383 | 0.5032 | 0.2908 | 0.8908 | 0.2786 | 0.7857 | – |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| ranker | ndcg@10 | test / all | 0.3112 | two_tower (0.2303) | +35.1% [+33.1%, +37.0%] | +5.0% | PASS |
| ranker | ece | test / all | 0.0003 | – | – | ≤ 0.0500 | PASS |

## ranker_frozen diagnostics (test fit)

- 150 trees trained on 27,991 requests; calibrated on the next 6,878 (validation NDCG@10 0.6366).
- Calibration: ECE 0.0002 over all candidates, 0.0035 over each top 10; mean predicted 0.0071 against a positive rate of 0.0070.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| item_in_history | 725,887.1 | 0.1231 |
| user_category_share | 193,662.1 | 0.6757 |
| retrieval_score | 191,134.1 | 0.4612 |
| item_history_position | 172,128.9 | 0.0624 |
| item_category | 134,933.0 | 0.2071 |
| retrieval_rank | 92,443.1 | 0.0607 |
| user_item_count | 42,940.5 | 0.0121 |
| user_history_len | 41,909.6 | 0.0551 |
| item_pop_1d | 15,173.5 | 0.0875 |
| item_view_rate_7d | 14,111.6 | 0.0905 |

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

`logged_order` is the slate in the order it was shown. Models with history fall back to context popularity for requests without it.
