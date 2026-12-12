# Fall classifier based on a UWB radar (Novelda X7F202)

Tools for recording and inspecting radar data from a Novelda X7F202 UWB module, as input for a fall-detection model
(NYCU Fog Computing final project).

| File | What it does |
|---|---|
| `x7_gui.py` | Live viewer + recorder: Novelda-style 3D range-Doppler, Doppler-time, range-time and motion plots; records labelled clips with beep cues |
| `x7_viewer.py` | Browse and replay recorded clips (no radar needed); edit labels and mark clips bad |
| `record_dataset.py` | Command-line recorder with a fixed activity protocol (alternative to the GUI) |
| `x7_probe.py` | Throughput test, single recordings and offline analysis (PNG + metrics) |
| `presets/` | Range-Doppler preset for Novelda's `X7RangeDopplerRaw` demo |

## Requirements

- Windows 64-bit, **Python 3.10** (the SDK's `PySignalFlow` is built for 3.10 only)
- **Novelda X7 SDK 0.6** (`X7_SDK_0.6_x64-win`, from dev.novelda.com; not included here, it is under Novelda's evaluation licence)
- **[novelda-uwb-demos](https://github.com/novelda/novelda-uwb-demos)** (the radar callback and the 3D plot widget are reused from it)
- X7F202 module on USB (shows up as `FT4222H`); only needed for recording, not for the viewer

Expected layout (the scripts look for the SDK and demos next to this repo):

```
Final/
├── X7_SDK_0.6_x64-win/
├── novelda-uwb-demos/
└── fall_classifier_based_on_uwb_sensor/   <- this repo
```

Other locations: set `X7_SDK_DIR` and `NOVELDA_DEMOS_DIR` to the two folders.

## Setup

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
```

No `PYTHONPATH`/`PATH` changes are needed; the scripts add the SDK paths themselves.

## Usage

```powershell
python x7_viewer.py        # browse / replay recordings
python x7_gui.py           # live view + record clips (radar connected)
python record_dataset.py --list
python x7_probe.py throughput
```

## Where the data goes

Recordings are **not** committed (see `.gitignore`); they stay on the machine that recorded them, in
`X7_DATASET_DIR` if that environment variable is set, otherwise `E:\UWB_Dataset` if an `E:` drive exists,
otherwise `dataset/` next to the code:

```
UWB_Dataset/   (or dataset/)
├── manifest.csv                          # one row per clip: labels, ok flag, quality checks
└── <session>/
    ├── session.json                      # mounting: ceiling/wall, sensor height, tilt, room
    └── <subject>/<activity>/<timestamp>_<mode>.npz
```

`manifest.csv` is the source of truth for labels (`activity`, `label`, `ok`); editing labels in the viewer updates it
without moving files. Each `.npz` holds the raw frames `data` with shape `(frames, rx=2, IQ=2, range_bins)`, plus
`tx`, `seq`, `ts` (ms), `fps_cfg`, `lead` (seconds before the cue), `range_offset`, `bin_length` and a JSON `meta`.
Build complex samples with `data[:, :, 0, :] + 1j * data[:, :, 1, :]`.

## Measured on our hardware

- Firmware **IC004** RadarDirect 6.11.5.
- The radar delivers at most **500 frames/s in total**: `1tx500` = 1 Tx × 2 Rx at 500 FPS (±250 Hz Doppler),
  `2tx250` = 2 Tx × 2 Rx at 250 FPS each (±125 Hz). We record in `1tx500`.
- Range bins are 7.14 cm; below about 0.8 m the Tx→Rx leakage dominates, so it is cropped.
