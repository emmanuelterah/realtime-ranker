# Recall on new items, validation split

- Snapshot `875cd581f131b813`, base config `17c5e78a4b23c1c8`
- Fitted before 2015-08-07T00:34:25.434600+00:00; 16,743 validation requests with a positive; 30 of their positive items had no event before
- Recall@100 is the share of positives found in the request's top 100.

| variant | overrides | Recall@100, new items | Recall@100, all | new-item positives |
|---|---|---:|---:|---:|
| current | `{}` | 0.4046 | 0.7092 | 304 |
| tokens | `{'two_tower': {'item_tokens': 'data/retailrocket/item_tokens.json'}}` | 0.4112 | 0.7083 | 304 |
