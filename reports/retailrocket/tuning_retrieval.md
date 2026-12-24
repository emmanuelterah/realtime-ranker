# Retrieval tuning on the validation split

- Snapshot `875cd581f131b813`, base config `c0cf7a61e6f09bbd`, grid `configs/retailrocket/retrieval_grid.yaml`
- Fitted before 2015-08-07T00:34:25.434600+00:00; scored on 16,743 validation requests with a positive

| variant | model | overrides | Recall@100 | Recall@10 | NDCG@10 (95% CI) | MRR | Coverage@10 | fit (s) |
|---|---|---|---:|---:|---|---:|---:|---:|
| als_base | als | `{}` | 0.6023 | 0.2262 | 0.1258 [0.1217, 0.1293] | 0.1089 | 0.3618 | 21.5 |
| als_factors_64 | als | `{"als":{"factors":64}}` | 0.6630 | 0.3005 | 0.1687 [0.1645, 0.1724] | 0.1428 | 0.6169 | 85.6 |
| als_factors_128 | als | `{"als":{"factors":128}}` | 0.6807 | 0.3603 | 0.2045 [0.2001, 0.2081] | 0.1703 | 0.8263 | 290.0 |
| als_reg_0.01 | als | `{"als":{"regularization":0.01}}` | 0.6023 | 0.2274 | 0.1259 [0.1218, 0.1294] | 0.1087 | 0.3613 | 22.0 |
| als_reg_1 | als | `{"als":{"regularization":1.0}}` | 0.6008 | 0.2262 | 0.1257 [0.1217, 0.1291] | 0.1087 | 0.3632 | 19.3 |
| als_alpha_1 | als | `{"als":{"alpha":1.0}}` | 0.4937 | 0.1826 | 0.0998 [0.0959, 0.1028] | 0.0857 | 0.1873 | 20.4 |
| als_alpha_40 | als | `{"als":{"alpha":40.0}}` | 0.6429 | 0.2687 | 0.1504 [0.1461, 0.1543] | 0.1285 | 0.5565 | 20.4 |
| als_iter_20 | als | `{"als":{"iterations":20}}` | 0.6000 | 0.2203 | 0.1205 [0.1163, 0.1239] | 0.1037 | 0.3347 | 42.2 |
| tt_base | two_tower | `{}` | 0.6281 | 0.3510 | 0.2119 [0.2068, 0.2169] | 0.1795 | 0.9423 | 31.0 |
| tt_epochs_4 | two_tower | `{"two_tower":{"epochs":4}}` | 0.6133 | 0.3293 | 0.1960 [0.1909, 0.2008] | 0.1657 | 0.9138 | 10.8 |
| tt_epochs_16 | two_tower | `{"two_tower":{"epochs":16}}` | 0.6245 | 0.3523 | 0.2136 [0.2079, 0.2184] | 0.1810 | 0.9566 | 64.4 |
| tt_dim_128 | two_tower | `{"two_tower":{"dim":128,"id_dim":64,"hidden":256}}` | 0.6207 | 0.3467 | 0.2089 [0.2038, 0.2131] | 0.1768 | 0.9660 | 43.6 |
| tt_temp_0.02 | two_tower | `{"two_tower":{"temperature":0.02}}` | 0.6340 | 0.3521 | 0.2121 [0.2069, 0.2164] | 0.1798 | 0.9348 | 27.7 |
| tt_temp_0.1 | two_tower | `{"two_tower":{"temperature":0.1}}` | 0.6367 | 0.3538 | 0.2101 [0.2047, 0.2148] | 0.1767 | 0.9365 | 29.3 |
| tt_lr_0.002 | two_tower | `{"two_tower":{"learning_rate":0.002}}` | 0.5999 | 0.3139 | 0.1879 [0.1830, 0.1926] | 0.1597 | 0.9308 | 28.8 |
| tt_lr_0.01 | two_tower | `{"two_tower":{"learning_rate":0.01}}` | 0.6407 | 0.3583 | 0.2151 [0.2100, 0.2201] | 0.1815 | 0.9466 | 33.0 |
| tt_history_10 | two_tower | `{"two_tower":{"history_len":10}}` | 0.6323 | 0.3538 | 0.2154 [0.2105, 0.2205] | 0.1832 | 0.9514 | 30.3 |
| tt_history_50 | two_tower | `{"two_tower":{"history_len":50}}` | 0.6270 | 0.3505 | 0.2106 [0.2055, 0.2157] | 0.1780 | 0.9478 | 40.3 |
| tt_no_hard_negatives | two_tower | `{"two_tower":{"hard_negative_start_epoch":99}}` | 0.6318 | 0.3511 | 0.2096 [0.2046, 0.2145] | 0.1768 | 0.9492 | 19.1 |
| tt_batch_1024 | two_tower | `{"two_tower":{"batch_size":1024}}` | 0.6132 | 0.3359 | 0.2005 [0.1951, 0.2056] | 0.1692 | 0.9372 | 37.4 |
| als_f128_alpha40 | als | `{"als":{"factors":128,"alpha":40.0}}` | 0.6923 | 0.3879 | 0.2226 [0.2172, 0.2275] | 0.1846 | 0.9106 | 274.6 |
| als_f128_alpha40_reg1 | als | `{"als":{"factors":128,"alpha":40.0,"regularization":1.0}}` | 0.6919 | 0.3829 | 0.2215 [0.2165, 0.2266] | 0.1847 | 0.9123 | 268.5 |
| als_f128_alpha40_reg10 | als | `{"als":{"factors":128,"alpha":40.0,"regularization":10.0}}` | 0.6941 | 0.3827 | 0.2205 [0.2156, 0.2252] | 0.1836 | 0.9051 | 288.3 |
| tt_lr01_temp01 | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.1}}` | 0.6446 | 0.3548 | 0.2110 [0.2059, 0.2154] | 0.1780 | 0.9324 | 33.0 |
| tt_lr01_temp01_h10 | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.1,"history_len":10}}` | 0.6455 | 0.3589 | 0.2130 [0.2074, 0.2178] | 0.1789 | 0.9336 | 27.8 |
| tt_lr01_temp01_nohn | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.1,"hard_negative_start_epoch":99}}` | 0.6471 | 0.3563 | 0.2093 [0.2041, 0.2142] | 0.1755 | 0.9451 | 15.4 |
| tt_lr02 | two_tower | `{"two_tower":{"learning_rate":0.02}}` | 0.6326 | 0.3418 | 0.2006 [0.1955, 0.2046] | 0.1684 | 0.9274 | 29.4 |
| tt_lr01_ep16 | two_tower | `{"two_tower":{"learning_rate":0.01,"epochs":16}}` | 0.6284 | 0.3586 | 0.2157 [0.2110, 0.2207] | 0.1816 | 0.9598 | 69.1 |
| tt_lr01_id64 | two_tower | `{"two_tower":{"learning_rate":0.01,"id_dim":64}}` | 0.6384 | 0.3530 | 0.2107 [0.2065, 0.2150] | 0.1777 | 0.9550 | 38.8 |
| tt_r3_position | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.1,"hard_negative_start_epoch":99,"pooling":"position"}}` | 0.6773 | 0.3828 | 0.2226 [0.2175, 0.2267] | 0.1851 | 0.9636 | 23.3 |
| tt_r3_item | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.1,"hard_negative_start_epoch":99,"history_space":"item"}}` | 0.6594 | 0.3475 | 0.1991 [0.1940, 0.2033] | 0.1662 | 0.9121 | 83.8 |
| tt_r3_item_residual | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.1,"hard_negative_start_epoch":99,"history_space":"item","residual":true}}` | 0.6806 | 0.3934 | 0.2358 [0.2310, 0.2402] | 0.1984 | 0.9645 | 72.1 |
| tt_r3_full | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.1,"hard_negative_start_epoch":99,"softmax":"full"}}` | 0.6470 | 0.3670 | 0.2181 [0.2128, 0.2226] | 0.1831 | 0.9588 | 82.5 |
| tt_r3_full_temp005 | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.05,"hard_negative_start_epoch":99,"softmax":"full"}}` | 0.6406 | 0.3625 | 0.2175 [0.2129, 0.2220] | 0.1835 | 0.9641 | 88.1 |
| tt_r4_pos_res | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.1,"hard_negative_start_epoch":99,"pooling":"position","history_space":"item","residual":true}}` | 0.7092 | 0.4171 | 0.2413 [0.2364, 0.2464] | 0.1984 | 0.9739 | 124.6 |
| tt_r4_pos_res_h50 | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.1,"hard_negative_start_epoch":99,"pooling":"position","history_space":"item","residual":true,"history_len":50}}` | 0.7071 | 0.4205 | 0.2404 [0.2360, 0.2455] | 0.1961 | 0.9756 | 89.9 |
| tt_r4_pos_h50 | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.1,"hard_negative_start_epoch":99,"pooling":"position","history_len":50}}` | 0.6774 | 0.3827 | 0.2221 [0.2174, 0.2264] | 0.1845 | 0.9624 | 24.1 |
| tt_r4_pos_res_ep16 | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.1,"hard_negative_start_epoch":99,"pooling":"position","history_space":"item","residual":true,"epochs":16}}` | 0.7088 | 0.4197 | 0.2437 [0.2383, 0.2483] | 0.2008 | 0.9775 | 167.9 |
| tt_r4_pos_res_dim128 | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.1,"hard_negative_start_epoch":99,"pooling":"position","history_space":"item","residual":true,"dim":128,"id_dim":64,"hidden":256}}` | 0.7110 | 0.4147 | 0.2398 [0.2346, 0.2443] | 0.1976 | 0.9760 | 214.2 |
| tt_r4_pos_res_temp005 | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.05,"hard_negative_start_epoch":99,"pooling":"position","history_space":"item","residual":true}}` | 0.7041 | 0.4150 | 0.2387 [0.2341, 0.2432] | 0.1956 | 0.9729 | 66.5 |
| tt_r5_attention | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.1,"hard_negative_start_epoch":99,"pooling":"attention","history_space":"item","residual":true}}` | 0.7003 | 0.3954 | 0.2350 [0.2298, 0.2401] | 0.1983 | 0.9662 | 133.9 |
| tt_r5_attention_h50 | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.1,"hard_negative_start_epoch":99,"pooling":"attention","history_space":"item","residual":true,"history_len":50}}` | 0.6971 | 0.3981 | 0.2372 [0.2324, 0.2423] | 0.1999 | 0.9614 | 199.3 |
| tt_r5_tokens | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.1,"hard_negative_start_epoch":99,"pooling":"position","history_space":"item","residual":true,"item_tokens":"data/retailrocket/item_tokens.json"}}` | 0.7083 | 0.4169 | 0.2401 [0.2353, 0.2445] | 0.1974 | 0.9792 | 279.7 |
| tt_r5_attention_tokens | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.1,"hard_negative_start_epoch":99,"pooling":"attention","history_space":"item","residual":true,"item_tokens":"data/retailrocket/item_tokens.json"}}` | 0.7002 | 0.4055 | 0.2380 [0.2327, 0.2427] | 0.1984 | 0.9653 | 313.6 |
| tt_r6_attention_ep16 | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.1,"hard_negative_start_epoch":99,"pooling":"attention","history_space":"item","residual":true,"epochs":16}}` | 0.6968 | 0.4034 | 0.2446 [0.2394, 0.2497] | 0.2077 | 0.9717 | 253.6 |
| tt_r6_attention_lr003_ep16 | two_tower | `{"two_tower":{"learning_rate":0.003,"temperature":0.1,"hard_negative_start_epoch":99,"pooling":"attention","history_space":"item","residual":true,"epochs":16}}` | 0.6944 | 0.4021 | 0.2453 [0.2396, 0.2505] | 0.2087 | 0.9701 | 248.2 |
| tt_r6_attention_heads4 | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.1,"hard_negative_start_epoch":99,"pooling":"attention","history_space":"item","residual":true,"attention_heads":4}}` | 0.6989 | 0.3944 | 0.2381 [0.2334, 0.2432] | 0.2022 | 0.9681 | 139.2 |
| tt_r6_attention_noresidual | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.1,"hard_negative_start_epoch":99,"pooling":"attention","history_space":"item"}}` | 0.6891 | 0.3607 | 0.2058 [0.2006, 0.2103] | 0.1717 | 0.8977 | 128.5 |
| tt_r7_als128 | two_tower | `{"als":{"factors":128,"alpha":40.0},"two_tower":{"learning_rate":0.01,"temperature":0.1,"hard_negative_start_epoch":99,"pooling":"position","history_space":"item","residual":true,"als_inputs":"item"}}` | 0.7026 | 0.4167 | 0.2421 [0.2371, 0.2472] | 0.1996 | 0.9758 | 495.1 |
| tt_r7_als64 | two_tower | `{"als":{"factors":64,"alpha":40.0},"two_tower":{"learning_rate":0.01,"temperature":0.1,"hard_negative_start_epoch":99,"pooling":"position","history_space":"item","residual":true,"als_inputs":"item"}}` | 0.6999 | 0.4161 | 0.2402 [0.2353, 0.2454] | 0.1970 | 0.9753 | 225.5 |
| tt_r7_als128_only | two_tower | `{"als":{"factors":128,"alpha":40.0},"two_tower":{"learning_rate":0.01,"temperature":0.1,"hard_negative_start_epoch":99,"pooling":"position","history_space":"item","residual":true,"als_inputs":"only"}}` | 0.6972 | 0.4065 | 0.2367 [0.2313, 0.2417] | 0.1959 | 0.9724 | 572.2 |
| tt_r8_interests1 | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.1,"hard_negative_start_epoch":99,"pooling":"interests","interests":1,"history_space":"item","residual":true}}` | 0.7047 | 0.4142 | 0.2388 [0.2341, 0.2437] | 0.1963 | 0.9753 | 113.6 |
| tt_r8_interests2 | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.1,"hard_negative_start_epoch":99,"pooling":"interests","interests":2,"history_space":"item","residual":true}}` | 0.7098 | 0.4227 | 0.2453 [0.2403, 0.2500] | 0.2019 | 0.9715 | 148.6 |
| tt_r8_interests4 | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.1,"hard_negative_start_epoch":99,"pooling":"interests","interests":4,"history_space":"item","residual":true}}` | 0.7149 | 0.4311 | 0.2525 [0.2478, 0.2569] | 0.2083 | 0.9703 | 218.4 |
| tt_r8_interests8 | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.1,"hard_negative_start_epoch":99,"pooling":"interests","interests":8,"history_space":"item","residual":true}}` | 0.7157 | 0.4357 | 0.2592 [0.2545, 0.2640] | 0.2155 | 0.9686 | 276.6 |
| tt_r8_interests4_ep16 | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.1,"hard_negative_start_epoch":99,"pooling":"interests","interests":4,"history_space":"item","residual":true,"epochs":16}}` | 0.7140 | 0.4326 | 0.2537 [0.2492, 0.2583] | 0.2093 | 0.9710 | 491.4 |
| tt_r8_interests4_h50 | two_tower | `{"two_tower":{"learning_rate":0.01,"temperature":0.1,"hard_negative_start_epoch":99,"pooling":"interests","interests":4,"history_space":"item","residual":true,"history_len":50}}` | 0.7145 | 0.4307 | 0.2517 [0.2469, 0.2563] | 0.2075 | 0.9667 | 200.6 |

Fit times are wall-clock seconds on one run and vary between machines.
