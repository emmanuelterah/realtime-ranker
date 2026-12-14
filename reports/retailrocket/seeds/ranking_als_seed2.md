# Evaluation report

- Snapshot `875cd581f131b813` (1,683,829 events, 2015-05-03 to 2015-09-18)
- Config `91fab2abcd8232c5`
- Label maturity 99.7%, attribution rate 97.6%, catalog 4,174 items, 909 cold-start users held out

## val / all

16,743 requests with a positive, 90.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4728 | – | – | – |
| two_tower | 0.2100 [0.2057, 0.2150] | 0.3574 | 0.6422 | 0.3575 | 0.1758 | 0.8311 | 0.9391 | 0.9981 | 0.9969 |
| als | 0.2221 [0.2172, 0.2267] | 0.3895 | 0.6946 | 0.3895 | 0.1834 | 0.8388 | 0.9104 | 0.9368 | – |
| ranker | 0.2876 [0.2817, 0.2930] | 0.4276 | 0.6422 | 0.4276 | 0.2533 | 0.8556 | 0.9200 | 0.8835 | – |
| ranker_als | 0.3004 [0.2951, 0.3052] | 0.4522 | 0.6946 | 0.4522 | 0.2637 | 0.8628 | 0.9169 | 0.9608 | – |

## test / all

16,564 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4748 | – | – | – |
| two_tower | 0.2272 [0.2225, 0.2325] | 0.3795 | 0.6533 | 0.3796 | 0.1909 | 0.8434 | 0.9260 | 1.0298 | 0.9980 |
| als | 0.2367 [0.2306, 0.2417] | 0.4097 | 0.7102 | 0.4097 | 0.1958 | 0.8542 | 0.9027 | 0.9872 | – |
| ranker | 0.3082 [0.3022, 0.3153] | 0.4540 | 0.6533 | 0.4541 | 0.2715 | 0.8668 | 0.8831 | 0.9444 | – |
| ranker_als | 0.3252 [0.3194, 0.3311] | 0.4844 | 0.7102 | 0.4845 | 0.2854 | 0.8769 | 0.9032 | 1.0218 | – |

## test / warm

15,773 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4749 | – | – | – |
| two_tower | 0.2253 [0.2199, 0.2304] | 0.3765 | 0.6500 | 0.3766 | 0.1894 | 0.8419 | 0.9229 | 1.0372 | 0.9980 |
| als | 0.2354 [0.2294, 0.2401] | 0.4080 | 0.7076 | 0.4080 | 0.1947 | 0.8532 | 0.8987 | 0.9946 | – |
| ranker | 0.3074 [0.3009, 0.3126] | 0.4519 | 0.6500 | 0.4520 | 0.2709 | 0.8660 | 0.8769 | 0.9520 | – |
| ranker_als | 0.3246 [0.3184, 0.3299] | 0.4832 | 0.7076 | 0.4833 | 0.2849 | 0.8761 | 0.8970 | 1.0307 | – |

## test / cold_user

791 requests with a positive, 91.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4723 | – | – | – |
| two_tower | 0.2638 [0.2384, 0.2854] | 0.4387 | 0.7193 | 0.4387 | 0.2212 | 0.8727 | 0.2992 | 0.8825 | 0.9972 |
| als | 0.2610 [0.2337, 0.2809] | 0.4437 | 0.7623 | 0.4437 | 0.2173 | 0.8726 | 0.2837 | 0.8381 | – |
| ranker | 0.3253 [0.2993, 0.3470] | 0.4949 | 0.7193 | 0.4956 | 0.2824 | 0.8820 | 0.2793 | 0.7912 | – |
| ranker_als | 0.3373 [0.3089, 0.3587] | 0.5076 | 0.7623 | 0.5082 | 0.2958 | 0.8927 | 0.2897 | 0.8453 | – |

## Gates

| model | metric | split / segment | value | compared with | lift (95% CI) | required | result |
|---|---|---|---:|---|---:|---:|---|
| ranker_als | ndcg@10 | val / all | 0.3004 | ranker (0.2876) | +4.4% [+3.5%, +5.5%] | +0.0% | PASS |
| ranker_als | ndcg@10 | test / all | 0.3252 | ranker (0.3082) | +5.5% [+4.6%, +6.4%] | +0.0% | PASS |
| ranker_als | ndcg@10 | test / all | 0.3252 | two_tower (0.2272) | +43.2% [+40.9%, +45.4%] | +5.0% | PASS |
| ranker_als | ece | test / all | 0.0003 | – | – | ≤ 0.0500 | PASS |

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
