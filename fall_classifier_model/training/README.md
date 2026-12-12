# Fall classifier training (X7F202 UWB radar, `1tx500` recordings)

Binary fall / non-fall classifiers trained on the clips recorded with `x7_gui.py` (`../data/UWB_Dataset`).
Two models are compared on exactly the same windows, splits and metrics:

| | Model 1: simple | Model 2: deep |
|---|---|---|
| input | 34 hand-crafted features per 4 s window (motion energy, Doppler envelope/centroid, burst timing, stillness after the burst, range travel) | the 4 s window itself: micro-Doppler map (128 Doppler bins × 80 steps) + range-time map (81 range bins × 80 steps) |
| model | Random Forest (500 trees) | CNN-LSTM (153 k parameters) and a 2D CNN (103 k parameters) |
| file | `models/simple_rf.joblib` | `models/deep_cnnlstm.pt`, `models/deep_cnn.pt` |

## Results (full tables: `results/summary.md`, curves: `results/fig_operating_curves.png`)

Data: 59 fall clips (s01: 23, s02: 36) and 15 min of daily activity (s01: 7.6 min, s02: 7.3 min).
Deep models: mean over 3 training seeds. "≤2 false alarms" = best threshold allowing at most 2 false alarms in the
~15 min of daily activity (one false alarm there ≈ 4 per hour).

| | new person: ROC-AUC | new person: falls caught, ≤2 false alarms | new person: false alarms/h to catch 90% | known people: falls caught, ≤2 false alarms |
|---|---|---|---|---|
| Random Forest | 0.865 | 47% | 40 | 88% |
| 2D CNN | 0.983 | 82% | 27 | 100% |
| **CNN-LSTM** | 0.983 | **90%** | **11** | 98% |

* **The simple model is not good enough for new people.** It works for known people and for falls near the radar,
  but its features measure signal strength, which drops with distance: for a new person it caught **0 of 14 falls
  farther than 4.5 m** (2D CNN 6/14, CNN-LSTM 8/14).
* **CNN-LSTM is the pick** for a person the model has never seen; the 2D CNN is close behind and varies less between
  training runs. Both run in ~6 ms per window on one CPU core (< 5% of a core in real time), so no GPU is needed to
  use them.
* **Augmentation matters**: the same CNN-LSTM without it catches 58% instead of 90% of a new person's falls at ≤2
  false alarms, and 31% instead of 74% of the far ones.
* **Fake inference** (`fake_stream.py`): real daily activity and falls of one person spliced into a 6.6 min recording,
  detectors trained only on the other person, thresholds fixed beforehand. Over both people (10 falls, 13 min):
  CNN-LSTM 8/10 falls and 2 false alarms; Random Forest 6/10 and 3 (+1 at a splice); 2D CNN 5/10 and 0 (+2 at
  splices). Missed falls mostly scored 0.9–0.995, just under the deep models' 0.998 threshold.

What these numbers cannot tell you yet:

* **False-alarm rate in real life.** 15 min of daily activity can only resolve ~4 false alarms per hour; a usable
  product needs < 1 per day. Record several hours of ordinary living (also nights, several people) to measure it.
* **Falls unlike the recorded ones.** Every fall starts from standing still after the beep; there are no falls while
  walking, from a chair or bed, or slow collapses. Only recording them tells you whether they are detected.
* **New rooms and new mountings.** All data comes from one room (GD3) and one wall mounting at 2.1 m.
* **Activities the model has never seen.** The model trained without running mistook running for a fall in the fake
  stream; the final model has seen running, but not e.g. sitting down hard, jumping or dropping heavy objects.
* **The threshold.** The deep models are very confident, so their thresholds sit near 1 (0.998) where small shifts
  matter. Re-tune it (`models/thresholds.json` or `predict.py --threshold`) once you have more daily-activity data.

## Files

| file | what it does |
|---|---|
| `radar_features.py` | raw `.npz` → 20 Hz micro-Doppler (Doppler-time) and range-time maps; locates the fall moment in each fall clip |
| `dataset.py` | 4 s windows every 0.25 s, labels, the 34 hand-crafted features, the two evaluation splits |
| `evaluate.py` | window metrics and the streaming detector metrics (falls detected, false alarms per hour) |
| `explore.py` | plots every fall clip and every non-fall recording (`results/explore/`) and builds the map cache |
| `train_simple.py` | Model 1: Random Forest |
| `models.py`, `train_deep.py` | Model 2: CNN-LSTM / 2D CNN (`--arch cnnlstm` / `--arch cnn`) |
| `report.py` | comparison tables and figures → `results/summary.md`, `results/fig_operating_curves.png`, `models/thresholds.json` |
| `predict.py` | runs a saved model over any recording and lists the alarms |
| `fake_stream.py` | splices one person's daily activity and falls into one recording (`../data/synthetic/`) and runs detectors trained on the other person over it |

## Run it

```powershell
# from fall_classifier_model/ (Python 3.12 venv; the radar SDK's 3.10 venv is not needed for training)
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe numpy scipy scikit-learn matplotlib pandas joblib
uv pip install --python .venv\Scripts\python.exe torch --torch-backend=auto     # CUDA build matching the driver
cd training
..\.venv\Scripts\python.exe explore.py --data ..\data\UWB_Dataset --cache cache\maps.npz --out results\explore
..\.venv\Scripts\python.exe train_simple.py                 # ~30 s
..\.venv\Scripts\python.exe train_deep.py --arch cnnlstm    # ~15 min on an RTX 3050 (3 seeds × 7 folds + final)
..\.venv\Scripts\python.exe train_deep.py --arch cnn        # ~20 min (run one at a time: < 1 GB GPU memory each)
..\.venv\Scripts\python.exe train_deep.py --arch cnnlstm --no-aug --splits loso --no-final --out results\ablation_cnnlstm_noaug
..\.venv\Scripts\python.exe report.py                       # tables, figure, models\thresholds.json
..\.venv\Scripts\python.exe fake_stream.py --subject s02      # and --subject s01
..\.venv\Scripts\python.exe predict.py <new_recording.npz> --plot alarms.png
```

`predict.py` uses `models/deep_cnnlstm.pt` and its threshold from `models/thresholds.json` by default
(`--model models/simple_rf.joblib` for the Random Forest). Use it on *new* recordings: the final models were
trained on every clip in `UWB_Dataset`, so scoring those clips (or streams spliced from them) only replays training data.

Only clips with `ok=1` in `manifest.csv` are used, and labels come from the manifest (`fall` vs anything else).
Training uses < 1 GB of GPU memory; both networks also train on a CPU, just slower.

## How recordings become training samples

1. **Maps.** Per recording, a 0.256 s STFT over slow time every 50 ms, after removing the mean inside each window
   (static clutter: walls, furniture, a person lying perfectly still). Range 0.8–6.6 m: the falls in this data
   happen anywhere from ~1.5 m to ~6 m, so the full range is kept. Power is summed over both Rx channels.
2. **Fall moment.** In each fall clip, the peak of fast-motion energy (|Doppler| ≥ 40 Hz, ~0.8 m/s) within 5 s
   after the cue. Checked by eye on every clip (`results/explore/fall_clips_doppler.png`, magenta line).
3. **Windows.** 4 s, every 0.25 s. A window is *fall* when the fall moment lies 1–3 s into it (so the burst and
   some of what follows are inside). Every window of the non-fall recordings is *non-fall*. Other windows of fall
   clips (only part of the fall, or only the stand-still / lie-still) are left out of training.
4. **Normalisation.** Each window is expressed in dB above its own noise floor, so a model cannot tell recordings
   apart by gain or noise level (the noise floors of fall and non-fall recordings were checked and are identical).

Deep-model augmentation: mirrored Doppler axis (falling towards vs away from the radar), −6…+3 dB signal level
(nearer / farther person), ±0.7 m range shift (so the position of the mats is not learnt), light time/Doppler masking.

## How the models are evaluated

* **New person — leave-one-subject-out (LOSO):** train on s01 → test on s02, and the reverse. This is the honest
  number for "a person the model has never seen" (with two subjects it is also a pessimistic one: each model
  learns from only one person).
* **Known people — grouped 5-fold:** both people in training; whole fall clips and 30 s blocks of the long
  recordings are held out, and windows overlapping two blocks are dropped, so no test window overlaps a training
  window.
* **As a detector**, not just per window: the model is slid over every test recording (one window every 0.25 s).
  A fall is *detected* when any window containing it crosses the threshold; on the non-fall recordings every
  crossing more than 5 s after the previous one is a *false alarm*.
* Deep models: fixed training schedule (40 epochs, one-cycle LR), no epoch or threshold picked on test data,
  three seeds per split.
