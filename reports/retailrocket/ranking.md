# Evaluation report

- Snapshot `875cd581f131b813` (1,683,829 events, 2015-05-03 to 2015-09-18)
- Config `049b29ce273b8dee`
- Label maturity 99.7%, attribution rate 97.6%, catalog 4,174 items, 909 cold-start users held out

## val / all

16,743 requests with a positive, 90.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4728 | – | – | – |
| global_popularity | 0.0163 [0.0146, 0.0178] | 0.0299 | 0.1250 | 0.0299 | 0.0154 | 0.4916 | 0.0024 | 2.4464 | – |
| context_popularity | 0.0163 [0.0146, 0.0178] | 0.0299 | 0.1250 | 0.0299 | 0.0154 | 0.4916 | 0.0024 | 2.4464 | – |
| two_tower | 0.2413 [0.2364, 0.2464] | 0.4171 | 0.7092 | 0.4171 | 0.1984 | 0.8610 | 0.9739 | 0.7847 | 0.9994 |
| ranker_frozen | 0.3014 [0.2962, 0.3068] | 0.4552 | 0.7092 | 0.4552 | 0.2643 | 0.8555 | 0.9674 | 0.8327 | – |
| ranker | 0.3101 [0.3049, 0.3157] | 0.4685 | 0.7092 | 0.4685 | 0.2713 | 0.8631 | 0.9365 | 0.8485 | – |

## test / all

16,564 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4748 | – | – | – |
| global_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| two_tower | 0.2640 [0.2584, 0.2694] | 0.4414 | 0.7165 | 0.4415 | 0.2197 | 0.8683 | 0.9578 | 0.8484 | 0.9994 |
| ranker_frozen | 0.3252 [0.3189, 0.3322] | 0.4827 | 0.7165 | 0.4828 | 0.2859 | 0.8690 | 0.9449 | 0.8957 | – |
| ranker | 0.3355 [0.3294, 0.3426] | 0.4999 | 0.7165 | 0.5000 | 0.2937 | 0.8778 | 0.9111 | 0.9241 | – |

## test / warm

15,773 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4749 | – | – | – |
| global_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| two_tower | 0.2630 [0.2574, 0.2682] | 0.4395 | 0.7146 | 0.4396 | 0.2190 | 0.8675 | 0.9552 | 0.8563 | 0.9994 |
| ranker_frozen | 0.3248 [0.3184, 0.3302] | 0.4811 | 0.7146 | 0.4811 | 0.2859 | 0.8682 | 0.9420 | 0.9030 | – |
| ranker | 0.3346 [0.3287, 0.3399] | 0.4981 | 0.7146 | 0.4982 | 0.2931 | 0.8770 | 0.9054 | 0.9313 | – |

## test / cold_user

791 requests with a positive, 91.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4723 | – | – | – |
| global_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| two_tower | 0.2831 [0.2612, 0.3068] | 0.4791 | 0.7535 | 0.4791 | 0.2338 | 0.8843 | 0.3618 | 0.6897 | 0.9996 |
| ranker_frozen | 0.3325 [0.3027, 0.3555] | 0.5152 | 0.7535 | 0.5158 | 0.2858 | 0.8861 | 0.3448 | 0.7499 | – |
| ranker | 0.3536 [0.3255, 0.3779] | 0.5354 | 0.7535 | 0.5360 | 0.3063 | 0.8933 | 0.3203 | 0.7818 | – |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| ranker | ndcg@10 | test / all | 0.3355 | two_tower (0.2640) | +27.1% [+25.9%, +28.8%] | +5.0% | PASS |
| ranker | ece | test / all | 0.0003 | – | – | ≤ 0.0500 | PASS |

## ranker_frozen diagnostics (test fit)

- 150 trees trained on 27,991 requests; calibrated on the next 6,878 (validation NDCG@10 0.5819).
- Calibration: ECE 0.0004 over all candidates, 0.0044 over each top 10; mean predicted 0.0075 against a positive rate of 0.0077.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| item_in_history | 570,680.7 | 0.1323 |
| retrieval_score | 550,251.0 | 0.7117 |
| retrieval_rank | 170,279.4 | 0.0476 |
| item_history_position | 153,339.9 | 0.0332 |
| item_category | 141,210.6 | 0.1482 |
| user_category_share | 76,638.8 | 0.3933 |
| user_item_count | 42,315.4 | 0.0114 |
| user_history_len | 30,372.8 | 0.0391 |
| item_view_rate_7d | 17,853.2 | 0.1098 |
| item_pop_1d | 10,191.9 | 0.0476 |

## ranker diagnostics (test fit)

- 150 trees trained on 27,991 requests; calibrated on the next 6,878 (validation NDCG@10 0.5912).
- Calibration: ECE 0.0003 over all candidates, 0.0047 over each top 10; mean predicted 0.0076 against a positive rate of 0.0077.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| retrieval_score | 616,143.5 | 0.6731 |
| item_in_history | 410,077.1 | 0.1120 |
| retrieval_rank | 264,803.2 | 0.0676 |
| item_category | 153,655.8 | 0.1376 |
| item_history_position | 118,717.2 | 0.0315 |
| user_category_share | 93,763.6 | 0.3914 |
| item_pop_1d | 53,304.2 | 0.1890 |
| user_item_count | 43,256.6 | 0.0110 |
| item_view_rate_7d | 31,503.6 | 0.1528 |
| user_history_len | 24,982.3 | 0.0130 |

`logged_order` is the slate in the order it was shown. Models with history fall back to context popularity for requests without it.
