# Drift on RetailRocket: ranker over two_tower candidates

- Snapshot `875cd581f131b813`, config `5c07cadb2095915c` (`configs/retailrocket/ranking.yaml`)
- Ranker fitted before 2015-08-07T00:34:25.434600+00:00; reference from 858,600 calibration rows
- 33,307 validation and test requests, 30,115 ranked; windows with fewer than 100 requests are dropped
- Trending features (training-window PSI): `item_age_days` (4.89)
- Alarm thresholds (2 × the healthy validation-period maximum): stable feature 0.598, score 0.146
- Healthy test-period windows raising an alarm: **0 of 20**

## Healthy store

| Window (h) | Windows | Median requests | Highest stable-feature PSI: median | p95 | max (feature) | Score PSI max |
|---:|---:|---:|---:|---:|---|---:|
| 6 | 120 | 219 | 4.624 | 6.396 | 7.167 (`hour_of_day`) | 0.216 |
| 24 | 41 | 720 | 0.202 | 0.323 | 0.369 (`item_impressions_7d`) | 0.074 |

## Per feature, 24 h windows

| Feature | Trend | Healthy median | Healthy max | Stopped day 0 max | Stopped day 10 max | Stopped day 21 max |
|---|---:|---:|---:|---:|---:|---:|
| `retrieval_score` | 0.015 | 0.031 | 0.311 | 0.311 | 0.291 | 0.291 |
| `retrieval_rank` | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| `item_pop_1d` | 0.047 | 0.034 | 0.144 | 8.283 | 7.802 | 6.664 |
| `item_pop_7d` | 0.063 | 0.028 | 0.194 | 6.074 | 4.492 | 1.983 |
| `item_pop_30d` | 0.007 | 0.019 | 0.093 | 0.979 | 0.685 | 0.354 |
| `item_impressions_7d` | 0.040 | 0.167 | 0.369 | 8.283 | 7.557 | 4.660 |
| `item_view_rate_7d` | 0.033 | 0.044 | 0.073 | 5.292 | 4.102 | 1.462 |
| `item_cart_rate_30d` | 0.024 | 0.021 | 0.071 | 0.269 | 0.202 | 0.147 |
| `item_age_days` (trending) | 4.891 | 3.878 | 5.232 | 5.232 | 5.261 | 5.261 |
| `item_surface_pop_7d` | 0.063 | 0.028 | 0.194 | 6.074 | 4.492 | 1.983 |
| `item_locale_pop_7d` | 0.063 | 0.028 | 0.194 | 6.074 | 4.492 | 1.983 |
| `item_category` | 0.032 | 0.131 | 0.239 | 0.239 | 0.246 | 0.246 |
| `user_history_len` | 0.002 | 0.020 | 0.233 | 4.383 | 4.043 | 3.271 |
| `user_total_positives` | 0.003 | 0.037 | 0.299 | 4.379 | 4.072 | 3.412 |
| `user_hours_since_last` | 0.025 | 0.025 | 0.123 | 7.275 | 7.207 | 7.062 |
| `user_category_share` | 0.012 | 0.029 | 0.154 | 1.309 | 1.247 | 1.028 |
| `user_top_category_match` | 0.009 | 0.010 | 0.099 | 1.030 | 0.995 | 0.841 |
| `item_in_history` | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| `item_history_position` | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| `user_item_count` | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| `surface` | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| `locale` | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| `device` | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| `hour_of_day` | 0.008 | 0.072 | 0.182 | 0.182 | 0.146 | 0.146 |
| `score` | – | 0.027 | 0.074 | 0.579 | 0.583 | 0.476 |

## Stopped day 0: writer stopped 2015-08-07 00:34

- First alarm: the window ending 24.0 h after the stop (`user_hours_since_last` 5.016, score 0.103).
- The score alone first crosses its threshold 96.4 h after the stop.

| Window end | Days since stop | Highest stable-feature PSI | Features over 0.598 | Score PSI |
|---|---:|---|---:|---:|
| 2015-08-08 00:32 | 1.0 | 5.016 (`user_hours_since_last`) | 3 | 0.103 |
| 2015-08-09 00:37 | 2.0 | 5.980 (`user_hours_since_last`) | 3 | 0.091 |
| 2015-08-10 00:54 | 3.0 | 6.905 (`user_hours_since_last`) | 4 | 0.139 |
| 2015-08-11 00:59 | 4.0 | 6.931 (`user_hours_since_last`) | 5 | 0.262 |
| 2015-08-12 00:49 | 5.0 | 6.892 (`user_hours_since_last`) | 4 | 0.191 |
| 2015-08-13 01:05 | 6.0 | 6.898 (`user_hours_since_last`) | 5 | 0.247 |
| 2015-08-14 01:01 | 7.0 | 6.970 (`user_hours_since_last`) | 6 | 0.331 |
| 2015-08-15 01:07 | 8.0 | 6.839 (`user_hours_since_last`) | 5 | 0.211 |
| 2015-08-16 01:06 | 9.0 | 6.926 (`user_hours_since_last`) | 5 | 0.272 |
| 2015-08-17 01:17 | 10.0 | 6.918 (`user_hours_since_last`) | 6 | 0.287 |
| 2015-08-18 01:15 | 11.0 | 6.935 (`user_hours_since_last`) | 6 | 0.306 |
| 2015-08-19 01:19 | 12.0 | 6.901 (`user_hours_since_last`) | 9 | 0.307 |
| 2015-08-20 01:18 | 13.0 | 6.929 (`user_hours_since_last`) | 7 | 0.315 |
| 2015-08-21 01:21 | 14.0 | 6.903 (`user_hours_since_last`) | 10 | 0.287 |
| 2015-08-22 01:30 | 15.0 | 6.890 (`user_hours_since_last`) | 10 | 0.311 |
| 2015-08-23 01:31 | 16.0 | 7.002 (`user_hours_since_last`) | 11 | 0.334 |
| 2015-08-24 01:31 | 17.0 | 7.129 (`user_hours_since_last`) | 10 | 0.287 |
| 2015-08-25 01:38 | 18.0 | 6.881 (`user_hours_since_last`) | 9 | 0.265 |
| 2015-08-26 01:39 | 19.0 | 6.861 (`user_hours_since_last`) | 9 | 0.346 |
| 2015-08-27 01:41 | 20.0 | 6.896 (`user_hours_since_last`) | 11 | 0.455 |
| 2015-08-28 01:39 | 21.0 | 6.940 (`user_hours_since_last`) | 11 | 0.476 |
| 2015-08-29 01:42 | 22.0 | 6.882 (`user_hours_since_last`) | 9 | 0.299 |
| 2015-08-30 01:46 | 23.1 | 7.200 (`user_hours_since_last`) | 11 | 0.339 |
| 2015-08-31 01:49 | 24.1 | 7.160 (`user_hours_since_last`) | 11 | 0.356 |
| 2015-09-01 01:49 | 25.1 | 6.996 (`user_hours_since_last`) | 11 | 0.417 |
| 2015-09-02 01:50 | 26.1 | 7.031 (`user_hours_since_last`) | 11 | 0.295 |
| 2015-09-03 01:58 | 27.1 | 7.034 (`user_hours_since_last`) | 10 | 0.394 |
| 2015-09-04 02:00 | 28.1 | 7.204 (`item_impressions_7d`) | 12 | 0.420 |
| 2015-09-05 02:13 | 29.1 | 7.216 (`item_pop_1d`) | 12 | 0.437 |
| 2015-09-06 02:36 | 30.1 | 7.506 (`item_pop_1d`) | 12 | 0.524 |
| 2015-09-07 02:35 | 31.1 | 7.717 (`item_pop_1d`) | 11 | 0.361 |
| 2015-09-08 02:36 | 32.1 | 7.954 (`item_pop_1d`) | 11 | 0.545 |
| 2015-09-09 02:37 | 33.1 | 8.053 (`item_pop_1d`) | 12 | 0.467 |
| 2015-09-10 02:38 | 34.1 | 8.283 (`item_pop_1d`) | 12 | 0.386 |
| 2015-09-11 02:34 | 35.1 | 8.283 (`item_pop_1d`) | 11 | 0.402 |
| 2015-09-12 02:36 | 36.1 | 8.283 (`item_pop_1d`) | 12 | 0.539 |
| 2015-09-13 02:39 | 37.1 | 8.283 (`item_pop_1d`) | 12 | 0.548 |
| 2015-09-14 02:44 | 38.1 | 8.283 (`item_pop_1d`) | 12 | 0.418 |
| 2015-09-15 02:48 | 39.1 | 8.283 (`item_pop_1d`) | 12 | 0.487 |
| 2015-09-16 02:44 | 40.1 | 8.283 (`item_pop_1d`) | 12 | 0.568 |
| 2015-09-17 02:50 | 41.1 | 8.283 (`item_pop_1d`) | 12 | 0.579 |

## Stopped day 10: writer stopped 2015-08-17 00:34

- First alarm: the window ending 24.0 h after the stop (`user_hours_since_last` 4.795, score 0.103).
- The score alone first crosses its threshold 48.0 h after the stop.

| Window end | Days since stop | Highest stable-feature PSI | Features over 0.598 | Score PSI |
|---|---:|---|---:|---:|
| 2015-08-18 00:34 | 1.0 | 4.795 (`user_hours_since_last`) | 3 | 0.103 |
| 2015-08-19 00:33 | 2.0 | 6.244 (`user_hours_since_last`) | 3 | 0.188 |
| 2015-08-20 00:35 | 3.0 | 6.826 (`user_hours_since_last`) | 4 | 0.208 |
| 2015-08-21 00:35 | 4.0 | 6.828 (`user_hours_since_last`) | 5 | 0.152 |
| 2015-08-22 00:38 | 5.0 | 6.813 (`user_hours_since_last`) | 5 | 0.161 |
| 2015-08-23 00:38 | 6.0 | 6.903 (`user_hours_since_last`) | 5 | 0.252 |
| 2015-08-24 00:38 | 7.0 | 6.980 (`user_hours_since_last`) | 5 | 0.196 |
| 2015-08-25 00:47 | 8.0 | 6.830 (`user_hours_since_last`) | 5 | 0.179 |
| 2015-08-26 00:47 | 9.0 | 6.829 (`user_hours_since_last`) | 5 | 0.276 |
| 2015-08-27 00:50 | 10.0 | 6.878 (`user_hours_since_last`) | 6 | 0.373 |
| 2015-08-28 00:51 | 11.0 | 6.871 (`user_hours_since_last`) | 8 | 0.341 |
| 2015-08-29 00:36 | 12.0 | 6.865 (`user_hours_since_last`) | 9 | 0.258 |
| 2015-08-30 00:51 | 13.0 | 7.110 (`user_hours_since_last`) | 11 | 0.290 |
| 2015-08-31 00:54 | 14.0 | 7.104 (`user_hours_since_last`) | 10 | 0.298 |
| 2015-09-01 00:53 | 15.0 | 6.967 (`user_hours_since_last`) | 10 | 0.357 |
| 2015-09-02 01:02 | 16.0 | 6.929 (`user_hours_since_last`) | 10 | 0.268 |
| 2015-09-03 01:06 | 17.0 | 6.978 (`user_hours_since_last`) | 10 | 0.323 |
| 2015-09-04 01:10 | 18.0 | 6.987 (`user_hours_since_last`) | 11 | 0.392 |
| 2015-09-05 01:10 | 19.0 | 6.999 (`user_hours_since_last`) | 11 | 0.385 |
| 2015-09-06 01:08 | 20.0 | 7.137 (`user_hours_since_last`) | 11 | 0.508 |
| 2015-09-07 01:22 | 21.0 | 7.064 (`user_hours_since_last`) | 11 | 0.416 |
| 2015-09-08 01:26 | 22.0 | 7.020 (`user_hours_since_last`) | 11 | 0.450 |
| 2015-09-09 01:27 | 23.0 | 7.012 (`user_hours_since_last`) | 11 | 0.441 |
| 2015-09-10 01:28 | 24.0 | 7.004 (`user_hours_since_last`) | 10 | 0.342 |
| 2015-09-11 01:39 | 25.0 | 6.939 (`user_hours_since_last`) | 10 | 0.373 |
| 2015-09-12 01:39 | 26.0 | 7.048 (`user_hours_since_last`) | 11 | 0.518 |
| 2015-09-13 01:42 | 27.0 | 7.207 (`user_hours_since_last`) | 11 | 0.531 |
| 2015-09-14 01:38 | 28.0 | 7.147 (`user_hours_since_last`) | 11 | 0.419 |
| 2015-09-15 01:47 | 29.1 | 7.367 (`item_pop_1d`) | 11 | 0.486 |
| 2015-09-16 01:48 | 30.1 | 7.616 (`item_pop_1d`) | 12 | 0.532 |
| 2015-09-17 01:50 | 31.1 | 7.802 (`item_pop_1d`) | 12 | 0.583 |

## Stopped day 21: writer stopped 2015-08-28 00:34

- First alarm: the window ending 24.0 h after the stop (`user_hours_since_last` 5.006, score 0.092).
- The score alone first crosses its threshold 96.3 h after the stop.

| Window end | Days since stop | Highest stable-feature PSI | Features over 0.598 | Score PSI |
|---|---:|---|---:|---:|
| 2015-08-29 00:36 | 1.0 | 5.006 (`user_hours_since_last`) | 3 | 0.092 |
| 2015-08-30 00:51 | 2.0 | 6.207 (`user_hours_since_last`) | 3 | 0.107 |
| 2015-08-31 00:54 | 3.0 | 6.876 (`user_hours_since_last`) | 4 | 0.145 |
| 2015-09-01 00:53 | 4.0 | 6.852 (`user_hours_since_last`) | 5 | 0.225 |
| 2015-09-02 01:02 | 5.0 | 6.834 (`user_hours_since_last`) | 5 | 0.185 |
| 2015-09-03 01:06 | 6.0 | 6.861 (`user_hours_since_last`) | 5 | 0.197 |
| 2015-09-04 01:10 | 7.0 | 6.894 (`user_hours_since_last`) | 6 | 0.287 |
| 2015-09-05 01:10 | 8.0 | 6.832 (`user_hours_since_last`) | 5 | 0.233 |
| 2015-09-06 01:08 | 9.0 | 6.936 (`user_hours_since_last`) | 10 | 0.330 |
| 2015-09-07 01:22 | 10.0 | 6.974 (`user_hours_since_last`) | 6 | 0.325 |
| 2015-09-08 01:26 | 11.0 | 6.923 (`user_hours_since_last`) | 9 | 0.356 |
| 2015-09-09 01:27 | 12.0 | 6.899 (`user_hours_since_last`) | 9 | 0.318 |
| 2015-09-10 01:28 | 13.0 | 6.909 (`user_hours_since_last`) | 9 | 0.253 |
| 2015-09-11 01:39 | 14.0 | 6.890 (`user_hours_since_last`) | 9 | 0.300 |
| 2015-09-12 01:39 | 15.0 | 6.997 (`user_hours_since_last`) | 11 | 0.450 |
| 2015-09-13 01:42 | 16.0 | 7.062 (`user_hours_since_last`) | 11 | 0.430 |
| 2015-09-14 01:38 | 17.0 | 6.996 (`user_hours_since_last`) | 11 | 0.333 |
| 2015-09-15 01:47 | 18.1 | 6.985 (`user_hours_since_last`) | 11 | 0.433 |
| 2015-09-16 01:48 | 19.1 | 7.039 (`user_hours_since_last`) | 11 | 0.476 |
| 2015-09-17 01:50 | 20.1 | 6.939 (`user_hours_since_last`) | 10 | 0.473 |

## Monitor cost

`DriftWindows.observe` per ranked request (100 rows on average), one core: p50 84 µs, p99 196 µs, max 2,456 µs (a window closing) over 30,115 requests.
