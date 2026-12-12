# Fall classifier: model comparison

## Data

| subject | fall clips | non-fall recordings | non-fall minutes | fall windows | non-fall windows |
|---|---|---|---|---|---|
| s01 | 23 | 8 | 7.6 | 171 | 1712 |
| s02 | 36 | 2 | 7.3 | 287 | 1728 |

Windows: 4 s, every 0.25 s. Fall windows contain the fall moment 1-3 s after their start; other windows of fall clips are not trained on.

## New person (leave-one-subject-out)

| model | ROC-AUC | PR-AUC | falls detected, 0 false alarms | falls detected, ≤2 false alarms | false alarms/h for ≥90% of falls | at threshold 0.5: falls detected / false alarms per h |
|---|---|---|---|---|---|---|
| Random Forest (34 features) | 0.865 | 0.736 | 39% | 47% | 40.1 | 64% / 36.1 |
| 2D CNN (3 seeds) | 0.983 ± 0.002 | 0.947 ± 0.004 | 74% ± 2 | 82% ± 1 | 26.8 ± 5.0 | 95% ± 2 / 42.8 ± 6.8 |
| 2D CNN, average of the seeds' probabilities | 0.984 | 0.955 | 81% | 86% | 16.1 | |
| CNN-LSTM (3 seeds) | 0.983 ± 0.004 | 0.950 ± 0.017 | 71% ± 10 | 90% ± 5 | 10.7 ± 5.0 | 97% ± 2 / 38.8 ± 6.8 |
| CNN-LSTM, average of the seeds' probabilities | 0.985 | 0.958 | 85% | 86% | 12.0 | |

Non-fall test data: 14.9 min in total, so one false alarm = 4.0 per hour. The 0 / ≤2 false-alarm columns pick the best threshold on the test predictions (a ceiling, fine for comparing models, not a deployment promise).

## Known people (grouped 5-fold)

| model | ROC-AUC | PR-AUC | falls detected, 0 false alarms | falls detected, ≤2 false alarms | false alarms/h for ≥90% of falls | at threshold 0.5: falls detected / false alarms per h |
|---|---|---|---|---|---|---|
| Random Forest (34 features) | 0.984 | 0.947 | 85% | 88% | 24.3 | 90% / 20.2 |
| 2D CNN (3 seeds) | 0.991 ± 0.001 | 0.986 ± 0.001 | 97% ± 5 | 100% ± 0 | 1.3 ± 1.9 | 100% ± 0 / 40.4 ± 3.3 |
| 2D CNN, average of the seeds' probabilities | 0.991 | 0.987 | 100% | 100% | 0.0 | |
| CNN-LSTM (3 seeds) | 0.988 ± 0.002 | 0.972 ± 0.014 | 64% ± 44 | 98% ± 2 | 1.3 ± 1.9 | 100% ± 0 / 17.5 ± 1.9 |
| CNN-LSTM, average of the seeds' probabilities | 0.988 | 0.982 | 93% | 100% | 0.0 | |

Non-fall test data: 14.8 min in total, so one false alarm = 4.0 per hour. The 0 / ≤2 false-alarm columns pick the best threshold on the test predictions (a ceiling, fine for comparing models, not a deployment promise).

## What the false alarms are (new person, threshold set so each model catches ≥90% of falls)

| model | threshold | falls detected | false alarms by activity |
|---|---|---|---|
| Random Forest (34 features) | 0.005 | 55/59 | s02 daily_activities: 8, s01 bathroom: 8, s02 bedroom: 7, s01 activity_living_room: 5, s01 lari: 4, s01 empty_room: 1, s01 baring-baring3: 1, s01 baring-baring: 1, s01 baring-baring2: 1 |
| 2D CNN | 0.865 | 54/59 | s02 bedroom: 2, s01 lari: 2 |
| CNN-LSTM | 0.930 | 54/59 | s01 bathroom: 1, s02 bedroom: 1, s01 lari: 1 |

## Falls detected by distance from the radar (new person, each model at its ≤2-false-alarm threshold)

| model | < 3 m (29 falls) | 3–4.5 m (16 falls) | > 4.5 m (14 falls) |
|---|---|---|---|
| Random Forest (34 features) | 18/29 | 10/16 | 0/14 |
| 2D CNN | 29/29 | 16/16 | 6/14 |
| CNN-LSTM | 27/29 | 16/16 | 8/14 |

Missed by 2D CNN: `GD3/s02/fall_v2/20261211_174806_1tx500.npz` (5.5 m), `GD3/s02/fall_v2/20261211_174943_1tx500.npz` (5.5 m), `GD3/s02/fall_v2/20261211_175004_1tx500.npz` (5.4 m), `GD3/s02/fall/20261211_180044_1tx500.npz` (4.8 m), `GD3/s02/fall/20261211_180107_1tx500.npz` (4.8 m), `GD3/s02/fallv2/20261211_181308_1tx500.npz` (4.8 m), `GD3/s02/fallv2/20261211_181423_1tx500.npz` (5.4 m), `GD3/s02/fallv2/20261211_181439_1tx500.npz` (5.7 m)  
Missed by CNN-LSTM: `GD3/s01/fall_v2/20261211_173751_1tx500.npz` (1.8 m), `GD3/s02/fall_v2/20261211_174806_1tx500.npz` (5.5 m), `GD3/s02/fall_v2/20261211_174943_1tx500.npz` (5.5 m), `GD3/s02/fallv2/20261211_181308_1tx500.npz` (4.8 m), `GD3/s02/fallv2/20261211_181326_1tx500.npz` (5.0 m), `GD3/s02/fallv2/20261211_181423_1tx500.npz` (5.4 m), `GD3/s02/fallv2/20261211_181439_1tx500.npz` (5.7 m), `GD3/s01/fallv3/20261211_181802_1tx500.npz` (2.7 m)  

## Effect of data augmentation (CNN-LSTM, new person, mean ± sd over seeds)

| training | ROC-AUC | PR-AUC | falls detected, 0 false alarms | falls detected, ≤2 false alarms | falls > 4.5 m detected, ≤2 false alarms |
|---|---|---|---|---|---|
| with augmentation (3 seeds) | 0.983 ± 0.004 | 0.950 ± 0.017 | 71% ± 10 | 90% ± 5 | 74% ± 18 |
| without augmentation (3 seeds) | 0.973 ± 0.009 | 0.898 ± 0.048 | 37% ± 26 | 58% ± 21 | 31% ± 30 |

## Default thresholds saved for the final models (`models/thresholds.json`)

Picked on the grouped-CV out-of-fold predictions (training seed 0 for the deep models): best detection with at most 1 false alarm in ~15 min of non-fall data.

| model | threshold | grouped-CV falls detected | grouped-CV false alarms/h | other thresholds: detected / false alarms per h |
|---|---|---|---|---|
| Random Forest (34 features) (`simple_rf.joblib`) | 0.675 | 50/59 | 0.0 | 0.3: 97% / 53 · 0.5: 90% / 20 · 0.7: 85% / 0 · 0.9: 58% / 0 · 0.95: 44% / 0 · 0.99: 17% / 0 |
| 2D CNN (`deep_cnn.pt`) | 0.998 | 59/59 | 0.0 | 0.3: 100% / 49 · 0.5: 100% / 44 · 0.7: 100% / 32 · 0.9: 100% / 24 · 0.95: 100% / 12 · 0.99: 100% / 4 |
| CNN-LSTM (`deep_cnnlstm.pt`) | 0.998 | 58/59 | 4.0 | 0.3: 100% / 16 · 0.5: 100% / 16 · 0.7: 100% / 16 · 0.9: 100% / 12 · 0.95: 100% / 12 · 0.99: 100% / 8 |

## Random Forest: most used features

env_rise (0.163), active_frac (0.123), E_post (0.108), drop_after (0.063), E_mean (0.057), H_p90 (0.055), env_p90 (0.037), rng_spread_mean (0.037), E_pre (0.035), env_max (0.027)
