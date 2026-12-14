# Evaluation report

- Snapshot `875cd581f131b813` (1,683,829 events, 2015-05-03 to 2015-09-18)
- Config `0231ea6531e3409c`
- Label maturity 99.7%, attribution rate 97.6%, catalog 4,174 items, 909 cold-start users held out

## val / all

16,743 requests with a positive, 90.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4728 | – | – | – |
| global_popularity | 0.0163 [0.0146, 0.0178] | 0.0299 | 0.1250 | 0.0299 | 0.0154 | 0.4916 | 0.0024 | 2.4464 | – |
| context_popularity | 0.0163 [0.0146, 0.0178] | 0.0299 | 0.1250 | 0.0299 | 0.0154 | 0.4916 | 0.0024 | 2.4464 | – |
| two_tower | 0.2100 [0.2057, 0.2150] | 0.3574 | 0.6422 | 0.3575 | 0.1758 | 0.8311 | 0.9391 | 0.9981 | 0.9969 |
| ranker_frozen | 0.2805 [0.2746, 0.2861] | 0.4156 | 0.6422 | 0.4156 | 0.2479 | 0.8484 | 0.9463 | 0.8794 | – |
| ranker | 0.2876 [0.2817, 0.2930] | 0.4276 | 0.6422 | 0.4276 | 0.2533 | 0.8556 | 0.9200 | 0.8835 | – |

## test / all

16,564 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4748 | – | – | – |
| global_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0202 [0.0184, 0.0220] | 0.0377 | 0.1488 | 0.0377 | 0.0186 | 0.5222 | 0.0024 | 2.6464 | – |
| two_tower | 0.2272 [0.2225, 0.2325] | 0.3795 | 0.6533 | 0.3796 | 0.1909 | 0.8434 | 0.9260 | 1.0298 | 0.9980 |
| ranker_frozen | 0.3000 [0.2942, 0.3068] | 0.4402 | 0.6533 | 0.4403 | 0.2651 | 0.8534 | 0.9272 | 0.9225 | – |
| ranker | 0.3082 [0.3022, 0.3153] | 0.4540 | 0.6533 | 0.4541 | 0.2715 | 0.8668 | 0.8831 | 0.9444 | – |

## test / warm

15,773 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4749 | – | – | – |
| global_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0200 [0.0183, 0.0217] | 0.0374 | 0.1492 | 0.0375 | 0.0185 | 0.5222 | 0.0024 | 2.6464 | – |
| two_tower | 0.2253 [0.2199, 0.2304] | 0.3765 | 0.6500 | 0.3766 | 0.1894 | 0.8419 | 0.9229 | 1.0372 | 0.9980 |
| ranker_frozen | 0.2995 [0.2930, 0.3052] | 0.4385 | 0.6500 | 0.4387 | 0.2649 | 0.8523 | 0.9224 | 0.9303 | – |
| ranker | 0.3074 [0.3009, 0.3126] | 0.4519 | 0.6500 | 0.4520 | 0.2709 | 0.8660 | 0.8769 | 0.9520 | – |

## test / cold_user

791 requests with a positive, 91.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4723 | – | – | – |
| global_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| context_popularity | 0.0241 [0.0159, 0.0335] | 0.0430 | 0.1397 | 0.0430 | 0.0214 | 0.5232 | 0.0024 | 2.6464 | – |
| two_tower | 0.2638 [0.2384, 0.2854] | 0.4387 | 0.7193 | 0.4387 | 0.2212 | 0.8727 | 0.2992 | 0.8825 | 0.9972 |
| ranker_frozen | 0.3102 [0.2817, 0.3308] | 0.4728 | 0.7193 | 0.4728 | 0.2698 | 0.8755 | 0.2942 | 0.7682 | – |
| ranker | 0.3253 [0.2993, 0.3470] | 0.4949 | 0.7193 | 0.4956 | 0.2824 | 0.8820 | 0.2793 | 0.7912 | – |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| ranker | ndcg@10 | test / all | 0.3082 | two_tower (0.2272) | +35.7% [+33.9%, +37.5%] | +5.0% | PASS |
| ranker | ece | test / all | 0.0002 | – | – | ≤ 0.0500 | PASS |

## ranker_frozen diagnostics (test fit)

- 150 trees trained on 27,991 requests; calibrated on the next 6,878 (validation NDCG@10 0.6409).
- Calibration: ECE 0.0001 over all candidates, 0.0033 over each top 10; mean predicted 0.0070 against a positive rate of 0.0070.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| item_in_history | 755,152.5 | 0.1377 |
| user_category_share | 205,669.4 | 0.6666 |
| retrieval_score | 170,227.6 | 0.4352 |
| item_history_position | 162,498.9 | 0.0510 |
| item_category | 145,711.8 | 0.2049 |
| retrieval_rank | 100,488.1 | 0.0545 |
| user_history_len | 41,006.7 | 0.0584 |
| user_item_count | 29,443.8 | 0.0104 |
| item_view_rate_7d | 14,160.1 | 0.0769 |
| item_pop_1d | 11,427.1 | 0.0826 |

## ranker diagnostics (test fit)

- 150 trees trained on 27,991 requests; calibrated on the next 6,878 (validation NDCG@10 0.6502).
- Calibration: ECE 0.0002 over all candidates, 0.0028 over each top 10; mean predicted 0.0071 against a positive rate of 0.0070.

| feature | gain | mean abs SHAP |
|---|---:|---:|
| item_in_history | 740,530.1 | 0.1331 |
| user_category_share | 213,187.2 | 0.6646 |
| retrieval_score | 187,295.3 | 0.4310 |
| item_history_position | 155,114.8 | 0.0479 |
| item_category | 154,597.7 | 0.1953 |
| retrieval_rank | 100,677.8 | 0.0551 |
| item_pop_1d | 51,577.6 | 0.2382 |
| user_item_count | 30,558.8 | 0.0107 |
| user_history_len | 29,793.8 | 0.0280 |
| item_view_rate_7d | 22,965.3 | 0.1066 |

`logged_order` is the slate in the order it was shown. Models with history fall back to context popularity for requests without it.
