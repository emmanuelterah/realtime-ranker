# Evaluation report

- Snapshot `875cd581f131b813` (1,683,829 events, 2015-05-03 to 2015-09-18)
- Config `d3f67a67b8f9167b`
- Label maturity 99.7%, attribution rate 97.6%, catalog 4,174 items, 909 cold-start users held out

## val / all

16,743 requests with a positive, 90.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4728 | – | – | – |
| two_tower | 0.2526 [0.2478, 0.2572] | 0.4333 | 0.7132 | 0.4334 | 0.2076 | 0.8629 | 0.9720 | 0.8105 | 0.9998 |

## test / all

16,564 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4748 | – | – | – |
| two_tower | 0.2758 [0.2702, 0.2811] | 0.4644 | 0.7278 | 0.4644 | 0.2273 | 0.8728 | 0.9557 | 0.8769 | 0.9999 |

## test / warm

15,773 requests with a positive, 91.3% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4749 | – | – | – |
| two_tower | 0.2743 [0.2684, 0.2791] | 0.4623 | 0.7259 | 0.4624 | 0.2260 | 0.8717 | 0.9535 | 0.8855 | 0.9999 |

## test / cold_user

791 requests with a positive, 91.5% with prior history.

| model | NDCG@10 (95% CI) | Recall@10 | Recall@100 | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10 | ANN Recall@100 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| logged_order | – | – | – | – | – | 0.4723 | – | – | – |
| two_tower | 0.3041 [0.2762, 0.3260] | 0.5057 | 0.7674 | 0.5057 | 0.2520 | 0.8956 | 0.3522 | 0.7071 | 0.9999 |

`logged_order` is the slate in the order it was shown. Models with history fall back to context popularity for requests without it.
