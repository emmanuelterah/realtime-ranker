# Candidate sources on the validation split

- Snapshot `875cd581f131b813`, config `7d39eb33fa9125a9` (`configs/retailrocket/retrieval.yaml`)
- Fitted before 2015-08-07T00:34:25.434600+00:00; 16,743 validation requests with a positive
- Recall is the mean share of a request's positive items in the candidate set.

| Model alone | Recall@50 | Recall@100 | Recall@150 | Recall@200 |
|---|---:|---:|---:|---:|
| als | 0.6301 | 0.6923 | 0.7187 | 0.7351 |
| two_tower | 0.6362 | 0.7092 | 0.7408 | 0.7610 |

Each union is compared with each model alone at the union's mean size. The last three columns split the union's recall by which model found the positive.

| Union | Mean size | Union recall | ALS alone, same size | Two-tower alone, same size | Found by both | ALS only | Two-tower only |
|---|---:|---:|---:|---:|---:|---:|---:|
| ALS 50 ∪ two-tower 50 | 68.4 | 0.6817 | 0.6608 | 0.6709 | 0.5846 | 0.0455 | 0.0517 |
| ALS 75 ∪ two-tower 75 | 104.4 | 0.7203 | 0.6958 | 0.7120 | 0.6304 | 0.0394 | 0.0506 |
| ALS 100 ∪ two-tower 100 | 142.2 | 0.7439 | 0.7160 | 0.7366 | 0.6576 | 0.0347 | 0.0516 |
| ALS 100 ∪ two-tower 50 | 112.4 | 0.7193 | 0.7014 | 0.7183 | 0.6093 | 0.0830 | 0.0269 |
| ALS 50 ∪ two-tower 100 | 112.0 | 0.7285 | 0.7014 | 0.7183 | 0.6109 | 0.0192 | 0.0984 |
