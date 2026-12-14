# Candidate sources on the validation split

- Snapshot `875cd581f131b813`, config `f7498d0a7394fbc7` (`configs/retailrocket/retrieval.yaml`)
- Fitted before 2015-08-07T00:34:25.434600+00:00; 16,743 validation requests with a positive
- Recall is the mean share of a request's positive items in the candidate set.

| Model alone | Recall@50 | Recall@100 | Recall@150 | Recall@200 |
|---|---:|---:|---:|---:|
| als | 0.6301 | 0.6923 | 0.7187 | 0.7351 |
| two_tower | 0.5762 | 0.6471 | 0.6846 | 0.7073 |

Each union is compared with each model alone at the union's mean size. The last three columns split the union's recall by which model found the positive.

| Union | Mean size | Union recall | ALS alone, same size | Two-tower alone, same size | Found by both | ALS only | Two-tower only |
|---|---:|---:|---:|---:|---:|---:|---:|
| ALS 50 ∪ two-tower 50 | 69.8 | 0.6622 | 0.6639 | 0.6120 | 0.5441 | 0.0860 | 0.0321 |
| ALS 75 ∪ two-tower 75 | 106.8 | 0.7027 | 0.6981 | 0.6538 | 0.5856 | 0.0842 | 0.0330 |
| ALS 100 ∪ two-tower 100 | 145.1 | 0.7252 | 0.7166 | 0.6814 | 0.6142 | 0.0781 | 0.0329 |
| ALS 100 ∪ two-tower 50 | 114.5 | 0.7084 | 0.7032 | 0.6606 | 0.5601 | 0.1322 | 0.0161 |
| ALS 50 ∪ two-tower 100 | 113.5 | 0.6978 | 0.7021 | 0.6591 | 0.5794 | 0.0507 | 0.0677 |
