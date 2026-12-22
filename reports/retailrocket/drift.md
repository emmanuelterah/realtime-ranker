# Drift on RetailRocket: ranker over two_tower candidates

- Snapshot `875cd581f131b813`, config `049b29ce273b8dee` (`configs/retailrocket/ranking.yaml`)
- Ranker fitted before 2015-08-07T00:34:25.434600+00:00; reference from 858,600 calibration rows
- 33,307 validation and test requests, 30,115 ranked; windows with fewer than 100 requests are dropped
- Trending features (training-window PSI): `item_age_days` (4.27)
- Alarm thresholds (2 × the healthy validation-period maximum): stable feature 0.598, score 0.044
- Healthy test-period windows raising an alarm: **0 of 20**

## Healthy store

| Window (h) | Windows | Median requests | Highest stable-feature PSI: median | p95 | max (feature) | Score PSI max |
|---:|---:|---:|---:|---:|---|---:|
| 6 | 120 | 219 | 4.624 | 6.396 | 7.167 (`hour_of_day`) | 0.131 |
| 24 | 41 | 720 | 0.186 | 0.273 | 0.299 (`user_total_positives`) | 0.049 |

## Per feature, 24 h windows

| Feature | Trend | Healthy median | Healthy max | Stopped day 0 max | Stopped day 10 max | Stopped day 21 max |
|---|---:|---:|---:|---:|---:|---:|
| `retrieval_score` | 0.003 | 0.014 | 0.077 | 0.077 | 0.075 | 0.075 |
| `retrieval_rank` | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| `item_pop_1d` | 0.020 | 0.040 | 0.137 | 8.283 | 8.150 | 6.820 |
| `item_pop_7d` | 0.024 | 0.032 | 0.175 | 6.398 | 4.993 | 2.275 |
| `item_pop_30d` | 0.008 | 0.016 | 0.065 | 1.178 | 0.784 | 0.392 |
| `item_impressions_7d` | 0.048 | 0.136 | 0.294 | 8.283 | 7.605 | 4.893 |
| `item_view_rate_7d` | 0.024 | 0.028 | 0.069 | 5.374 | 4.198 | 1.648 |
| `item_cart_rate_30d` | 0.020 | 0.028 | 0.091 | 0.283 | 0.247 | 0.196 |
| `item_age_days` (trending) | 4.271 | 3.641 | 4.827 | 4.827 | 4.827 | 4.827 |
| `item_surface_pop_7d` | 0.024 | 0.032 | 0.175 | 6.398 | 4.993 | 2.275 |
| `item_locale_pop_7d` | 0.024 | 0.032 | 0.175 | 6.398 | 4.993 | 2.275 |
| `item_category` | 0.046 | 0.112 | 0.273 | 0.273 | 0.244 | 0.230 |
| `user_history_len` | 0.002 | 0.020 | 0.233 | 4.383 | 4.043 | 3.271 |
| `user_total_positives` | 0.003 | 0.037 | 0.299 | 4.379 | 4.072 | 3.412 |
| `user_hours_since_last` | 0.025 | 0.025 | 0.123 | 7.275 | 7.207 | 7.062 |
| `user_category_share` | 0.005 | 0.021 | 0.187 | 1.908 | 1.781 | 1.564 |
| `user_top_category_match` | 0.004 | 0.004 | 0.116 | 1.450 | 1.391 | 1.202 |
| `item_in_history` | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| `item_history_position` | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| `user_item_count` | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| `surface` | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| `locale` | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| `device` | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| `hour_of_day` | 0.008 | 0.072 | 0.182 | 0.182 | 0.146 | 0.146 |
| `score` | – | 0.008 | 0.049 | 0.337 | 0.323 | 0.263 |

## Stopped day 0: writer stopped 2015-08-07 00:34

- First alarm: the window ending 24.0 h after the stop (`user_hours_since_last` 5.016, score 0.059).
- The score alone first crosses its threshold 24.0 h after the stop.

| Window end | Days since stop | Highest stable-feature PSI | Features over 0.598 | Score PSI |
|---|---:|---|---:|---:|
| 2015-08-08 00:32 | 1.0 | 5.016 (`user_hours_since_last`) | 3 | 0.059 |
| 2015-08-09 00:37 | 2.0 | 5.980 (`user_hours_since_last`) | 3 | 0.048 |
| 2015-08-10 00:54 | 3.0 | 6.905 (`user_hours_since_last`) | 6 | 0.050 |
| 2015-08-11 00:59 | 4.0 | 6.931 (`user_hours_since_last`) | 6 | 0.096 |
| 2015-08-12 00:49 | 5.0 | 6.892 (`user_hours_since_last`) | 5 | 0.085 |
| 2015-08-13 01:05 | 6.0 | 6.898 (`user_hours_since_last`) | 6 | 0.183 |
| 2015-08-14 01:01 | 7.0 | 6.970 (`user_hours_since_last`) | 7 | 0.148 |
| 2015-08-15 01:07 | 8.0 | 6.839 (`user_hours_since_last`) | 7 | 0.154 |
| 2015-08-16 01:06 | 9.0 | 6.926 (`user_hours_since_last`) | 7 | 0.124 |
| 2015-08-17 01:17 | 10.0 | 6.918 (`user_hours_since_last`) | 7 | 0.120 |
| 2015-08-18 01:15 | 11.0 | 6.935 (`user_hours_since_last`) | 7 | 0.173 |
| 2015-08-19 01:19 | 12.0 | 6.901 (`user_hours_since_last`) | 10 | 0.200 |
| 2015-08-20 01:18 | 13.0 | 6.929 (`user_hours_since_last`) | 11 | 0.222 |
| 2015-08-21 01:21 | 14.0 | 6.903 (`user_hours_since_last`) | 11 | 0.139 |
| 2015-08-22 01:30 | 15.0 | 6.890 (`user_hours_since_last`) | 11 | 0.140 |
| 2015-08-23 01:31 | 16.0 | 7.002 (`user_hours_since_last`) | 11 | 0.196 |
| 2015-08-24 01:31 | 17.0 | 7.129 (`user_hours_since_last`) | 11 | 0.165 |
| 2015-08-25 01:38 | 18.0 | 6.881 (`user_hours_since_last`) | 11 | 0.186 |
| 2015-08-26 01:39 | 19.0 | 6.861 (`user_hours_since_last`) | 11 | 0.242 |
| 2015-08-27 01:41 | 20.0 | 6.896 (`user_hours_since_last`) | 11 | 0.215 |
| 2015-08-28 01:39 | 21.0 | 6.940 (`user_hours_since_last`) | 11 | 0.213 |
| 2015-08-29 01:42 | 22.0 | 6.882 (`user_hours_since_last`) | 11 | 0.206 |
| 2015-08-30 01:46 | 23.1 | 7.200 (`user_hours_since_last`) | 11 | 0.186 |
| 2015-08-31 01:49 | 24.1 | 7.160 (`user_hours_since_last`) | 11 | 0.214 |
| 2015-09-01 01:49 | 25.1 | 6.996 (`user_hours_since_last`) | 11 | 0.232 |
| 2015-09-02 01:50 | 26.1 | 7.031 (`user_hours_since_last`) | 11 | 0.233 |
| 2015-09-03 01:58 | 27.1 | 7.034 (`user_hours_since_last`) | 11 | 0.214 |
| 2015-09-04 02:00 | 28.1 | 7.236 (`item_pop_1d`) | 12 | 0.240 |
| 2015-09-05 02:13 | 29.1 | 7.494 (`item_pop_1d`) | 12 | 0.255 |
| 2015-09-06 02:36 | 30.1 | 7.762 (`item_pop_1d`) | 11 | 0.254 |
| 2015-09-07 02:35 | 31.1 | 7.962 (`item_pop_1d`) | 11 | 0.267 |
| 2015-09-08 02:36 | 32.1 | 8.151 (`item_pop_1d`) | 12 | 0.255 |
| 2015-09-09 02:37 | 33.1 | 8.283 (`item_pop_1d`) | 12 | 0.293 |
| 2015-09-10 02:38 | 34.1 | 8.283 (`item_pop_1d`) | 12 | 0.289 |
| 2015-09-11 02:34 | 35.1 | 8.283 (`item_pop_1d`) | 12 | 0.277 |
| 2015-09-12 02:36 | 36.1 | 8.283 (`item_pop_1d`) | 12 | 0.318 |
| 2015-09-13 02:39 | 37.1 | 8.283 (`item_pop_1d`) | 12 | 0.307 |
| 2015-09-14 02:44 | 38.1 | 8.283 (`item_pop_1d`) | 12 | 0.290 |
| 2015-09-15 02:48 | 39.1 | 8.283 (`item_pop_1d`) | 12 | 0.317 |
| 2015-09-16 02:44 | 40.1 | 8.283 (`item_pop_1d`) | 12 | 0.337 |
| 2015-09-17 02:50 | 41.1 | 8.283 (`item_pop_1d`) | 12 | 0.328 |

## Stopped day 10: writer stopped 2015-08-17 00:34

- First alarm: the window ending 24.0 h after the stop (`user_hours_since_last` 4.795, score 0.046).
- The score alone first crosses its threshold 24.0 h after the stop.

| Window end | Days since stop | Highest stable-feature PSI | Features over 0.598 | Score PSI |
|---|---:|---|---:|---:|
| 2015-08-18 00:34 | 1.0 | 4.795 (`user_hours_since_last`) | 3 | 0.046 |
| 2015-08-19 00:33 | 2.0 | 6.244 (`user_hours_since_last`) | 4 | 0.111 |
| 2015-08-20 00:35 | 3.0 | 6.826 (`user_hours_since_last`) | 5 | 0.129 |
| 2015-08-21 00:35 | 4.0 | 6.828 (`user_hours_since_last`) | 4 | 0.051 |
| 2015-08-22 00:38 | 5.0 | 6.813 (`user_hours_since_last`) | 5 | 0.067 |
| 2015-08-23 00:38 | 6.0 | 6.903 (`user_hours_since_last`) | 7 | 0.140 |
| 2015-08-24 00:38 | 7.0 | 6.980 (`user_hours_since_last`) | 6 | 0.111 |
| 2015-08-25 00:47 | 8.0 | 6.830 (`user_hours_since_last`) | 6 | 0.131 |
| 2015-08-26 00:47 | 9.0 | 6.829 (`user_hours_since_last`) | 9 | 0.190 |
| 2015-08-27 00:50 | 10.0 | 6.878 (`user_hours_since_last`) | 10 | 0.167 |
| 2015-08-28 00:51 | 11.0 | 6.871 (`user_hours_since_last`) | 9 | 0.168 |
| 2015-08-29 00:36 | 12.0 | 6.865 (`user_hours_since_last`) | 10 | 0.160 |
| 2015-08-30 00:51 | 13.0 | 7.110 (`user_hours_since_last`) | 11 | 0.159 |
| 2015-08-31 00:54 | 14.0 | 7.104 (`user_hours_since_last`) | 11 | 0.161 |
| 2015-09-01 00:53 | 15.0 | 6.967 (`user_hours_since_last`) | 11 | 0.186 |
| 2015-09-02 01:02 | 16.0 | 6.929 (`user_hours_since_last`) | 11 | 0.185 |
| 2015-09-03 01:06 | 17.0 | 6.978 (`user_hours_since_last`) | 11 | 0.159 |
| 2015-09-04 01:10 | 18.0 | 6.987 (`user_hours_since_last`) | 11 | 0.188 |
| 2015-09-05 01:10 | 19.0 | 6.999 (`user_hours_since_last`) | 11 | 0.202 |
| 2015-09-06 01:08 | 20.0 | 7.137 (`user_hours_since_last`) | 11 | 0.215 |
| 2015-09-07 01:22 | 21.0 | 7.064 (`user_hours_since_last`) | 11 | 0.218 |
| 2015-09-08 01:26 | 22.0 | 7.020 (`user_hours_since_last`) | 11 | 0.206 |
| 2015-09-09 01:27 | 23.0 | 7.012 (`user_hours_since_last`) | 11 | 0.253 |
| 2015-09-10 01:28 | 24.0 | 7.004 (`user_hours_since_last`) | 11 | 0.242 |
| 2015-09-11 01:39 | 25.0 | 6.939 (`user_hours_since_last`) | 11 | 0.241 |
| 2015-09-12 01:39 | 26.0 | 7.048 (`user_hours_since_last`) | 11 | 0.273 |
| 2015-09-13 01:42 | 27.0 | 7.207 (`user_hours_since_last`) | 11 | 0.266 |
| 2015-09-14 01:38 | 28.0 | 7.326 (`item_pop_1d`) | 12 | 0.257 |
| 2015-09-15 01:47 | 29.1 | 7.594 (`item_pop_1d`) | 11 | 0.272 |
| 2015-09-16 01:48 | 30.1 | 7.853 (`item_pop_1d`) | 12 | 0.315 |
| 2015-09-17 01:50 | 31.1 | 8.150 (`item_pop_1d`) | 12 | 0.323 |

## Stopped day 21: writer stopped 2015-08-28 00:34

- First alarm: the window ending 24.0 h after the stop (`user_hours_since_last` 5.006, score 0.044).
- The score alone first crosses its threshold 48.3 h after the stop.

| Window end | Days since stop | Highest stable-feature PSI | Features over 0.598 | Score PSI |
|---|---:|---|---:|---:|
| 2015-08-29 00:36 | 1.0 | 5.006 (`user_hours_since_last`) | 3 | 0.044 |
| 2015-08-30 00:51 | 2.0 | 6.207 (`user_hours_since_last`) | 4 | 0.054 |
| 2015-08-31 00:54 | 3.0 | 6.876 (`user_hours_since_last`) | 6 | 0.057 |
| 2015-09-01 00:53 | 4.0 | 6.852 (`user_hours_since_last`) | 5 | 0.091 |
| 2015-09-02 01:02 | 5.0 | 6.834 (`user_hours_since_last`) | 6 | 0.108 |
| 2015-09-03 01:06 | 6.0 | 6.861 (`user_hours_since_last`) | 6 | 0.083 |
| 2015-09-04 01:10 | 7.0 | 6.894 (`user_hours_since_last`) | 7 | 0.113 |
| 2015-09-05 01:10 | 8.0 | 6.832 (`user_hours_since_last`) | 7 | 0.123 |
| 2015-09-06 01:08 | 9.0 | 6.936 (`user_hours_since_last`) | 10 | 0.129 |
| 2015-09-07 01:22 | 10.0 | 6.974 (`user_hours_since_last`) | 10 | 0.138 |
| 2015-09-08 01:26 | 11.0 | 6.923 (`user_hours_since_last`) | 10 | 0.144 |
| 2015-09-09 01:27 | 12.0 | 6.899 (`user_hours_since_last`) | 11 | 0.181 |
| 2015-09-10 01:28 | 13.0 | 6.909 (`user_hours_since_last`) | 11 | 0.177 |
| 2015-09-11 01:39 | 14.0 | 6.890 (`user_hours_since_last`) | 11 | 0.177 |
| 2015-09-12 01:39 | 15.0 | 6.997 (`user_hours_since_last`) | 11 | 0.199 |
| 2015-09-13 01:42 | 16.0 | 7.062 (`user_hours_since_last`) | 11 | 0.188 |
| 2015-09-14 01:38 | 17.0 | 6.996 (`user_hours_since_last`) | 11 | 0.173 |
| 2015-09-15 01:47 | 18.1 | 6.985 (`user_hours_since_last`) | 11 | 0.201 |
| 2015-09-16 01:48 | 19.1 | 7.039 (`user_hours_since_last`) | 11 | 0.247 |
| 2015-09-17 01:50 | 20.1 | 6.939 (`user_hours_since_last`) | 11 | 0.263 |

## Monitor cost

`DriftWindows.observe` per ranked request (100 rows on average), one core: p50 117 µs, p99 243 µs, max 828 µs (a window closing) over 30,115 requests.
