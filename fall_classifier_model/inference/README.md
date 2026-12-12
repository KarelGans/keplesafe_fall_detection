# Fall detection: inference

Runs the trained fall detector on new radar data: on recordings (`run_inference.py`) or live from the X7 radar
(`live.py`). The folder is self-contained, so you can copy it to another machine on its own.

The default model is the CNN-LSTM from `../training` (trained on all recordings of s01 and s02). Every 0.25 s it
scores the last 4 s of radar data. An alarm is raised when the fall probability reaches the threshold (0.998, fixed
during training). Above-threshold windows less than 5 s apart count as one alarm.

| File | What it does |
|---|---|
| `fall_detector.py` | The detector: the same preprocessing as training plus the network. Takes frames in chunks of any size. |
| `run_inference.py` | Runs it on `.npz` recordings or folders; scores the results when the truth is known; writes CSVs and plots |
| `live.py` | Runs it live on the radar, or replays a recording through the same live path; shows alarms, beeps, logs them, can save the session |
| `models/` | `deep_cnnlstm.pt` (default), `deep_cnn.pt`, `thresholds.json` (copied from `../training/models`) |
| `output/` | Results, created when you run the scripts |

## Setup

- **Recordings:** any Python 3.10+ with numpy, torch (CPU only is fine) and matplotlib:
  `pip install -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cpu`.
  On this PC you can also use the training environment: `..\.venv\Scripts\python.exe run_inference.py ...`
- **Live:** the radar SDK only works with Python 3.10, so use the recorder's environment (the one `x7_gui.py` runs
  in) and add torch to it: `pip install torch --index-url https://download.pytorch.org/whl/cpu`. `live.py` finds the
  recorder repo at `../fall_classifier_based_on_uwb_sensor`; pass `--radar-repo <folder>` if it is somewhere else.
  The recorder looks for `X7_SDK_0.6_x64-win` and `novelda-uwb-demos` in the folder that contains the recorder repo,
  or in `X7_SDK_DIR` / `NOVELDA_DEMOS_DIR`. The copy of the repo in this project folder has no SDK next to it, so
  run live mode from the machine and folder layout you record with.

## Recording test data

- Use the same radar setup as the training data: **1tx500 mode**, mounted on the wall at about 2.1 m (session GD3).
  2tx250 recordings are refused.
- The model only looks at 0.8–6.6 m from the radar. It is most reliable within about 4.5 m.
- For a fair test, use a new person or at least new sessions. The final model was trained on every existing
  recording, so scoring it on those proves nothing.
- Decide the threshold before looking at the results, and keep it. Tuning it on the test data turns the test into
  training.

## Run on recordings

```powershell
python run_inference.py E:\UWB_Dataset\GD4                   # every .npz below a folder
python run_inference.py clip1.npz clip2.npz --no-plot
python run_inference.py session.npz --falls-csv falls.csv    # long recording with noted fall times
python run_inference.py E:\UWB_Dataset\GD4 --model models/deep_cnn.pt
```

**The true labels** come from, in order:

1. `--falls-csv`, a file you write for continuous recordings: one row per fall (seconds from the start of the
   recording). A row with an empty time marks a recording without falls. Paths are relative to the CSV file.
   ```
   file,fall_at_s
   session_01.npz,35.2
   session_01.npz,128.0
   daily_only.npz,
   ```
2. The `manifest.csv` that `record_dataset.py` and `x7_gui.py` write (`label` fall / non_fall, `lead_s`).
   Clips marked bad (`ok` = 0) are skipped unless you pass `--include-bad`.
3. The label stored inside the `.npz`.

Recordings without labels are still run; their alarms are listed but not scored.

**Scoring rules:**
- A fall clip counts as detected if an alarm fires after its cue (from 0.5 s before the cue to the end).
- A fall time from `falls.csv` counts as detected if an alarm fires between 1 s before and 6 s after it.
- Every other alarm in a labelled recording is a false alarm.

**Outputs** (in `output/<date_time>/`, or `--out`):

| File | Contents |
|---|---|
| `summary.txt` | Falls detected, false alarms and false alarms per hour, event precision / recall / F1 |
| `results.csv` | One row per recording: truth, alarms, highest probability (also during the fall, to spot near-misses) |
| `alarms.csv` | Every alarm with its time, probability and verdict (fall or false alarm) |
| `probabilities/*.csv` | The fall probability of every 4 s window |
| `plots/*.png` | Micro-Doppler and fall probability over time, with the labelled falls, threshold and alarms |

## Run live

```powershell
python live.py                          # radar on USB
python live.py --record session01.npz   # also save the raw frames (recommended for tests)
python live.py --replay clip.npz        # no radar: replay a recording in real time (--speed 0 = flat out)
```

A status line shows the current fall probability, how many alarms there have been, lost frames, and how far the
computer is behind the radar. If "behind" keeps growing, the computer is too slow. Each alarm prints a banner,
beeps and is added to `output/live_alarms.csv`. Stop with Ctrl+C.

During tests, record with `--record` and note when each fall happens. Afterwards,
`python run_inference.py session01.npz --falls-csv falls.csv` scores the session and plots every alarm, so you can
see what caused each false alarm. It gives exactly the alarms you saw live.

To send alarms elsewhere (for example to a fog node or a phone), add your code to `on_alarm()` in `live.py`.

The radar path uses the recorder's `x7_probe.stream_worker` unchanged. It has not been run with a radar attached
yet. The live mode was tested only with `--replay`, under Python 3.10, numpy 1.26 and torch 2.14 (CPU) like the
recorder's environment, so test it with the radar before a demo.

## What to expect

These numbers come from testing on a person the model had never seen (train on one person, test on the other). The
CNN-LSTM detected about 9 in 10 falls (53 of 59) and raised about 8 false alarms per hour of normal activity. That
rate is uncertain (anything from about 1 to 29 per hour), because there were only 15 minutes of normal activity to
test on. Most misses were falls more than 4.5 m away. Most false alarms came from fast movements such as running.
Your new recordings are the real test.

Speed: on this PC's CPU, a recording is scored about 50 times faster than real time (240 s of data in 4.5 s);
making the plots roughly halves that. Live detection uses a few percent of one CPU core.

## Keeping it in step with training

`fall_detector.py` repeats the preprocessing of `../training/radar_features.py` and `../training/dataset.py`. Its
probabilities were checked against `../training/predict.py` and are identical. If you retrain, copy the new
`deep_cnnlstm.pt` and `thresholds.json` into `models/`. If you change the preprocessing in training, change it here
too.
