# Keplesafe: fall detection with a UWB radar

A radar on the wall notices when an elder falls. The phone in their room asks out loud whether they are OK, the server decides who to call, and care staff follow everything on a dashboard.

| Folder | What it is |
|---|---|
| [fall_classifier_model/fall_classifier_based_on_uwb_sensor](fall_classifier_model/fall_classifier_based_on_uwb_sensor) | **Data collection:** records and replays radar data (submodule) |
| [fall_classifier_model/training](fall_classifier_model/training) | Trains and compares the fall models |
| [fall_classifier_model/inference](fall_classifier_model/inference) | **Model:** finds falls in recordings, or live from the radar |
| [fall_detection_apps/server](fall_detection_apps/server) | **Server and API:** handles every fall and stores the history |
| [fall_detection_apps/phone-app](fall_detection_apps/phone-app) | **Phone hub:** talks with the elder |
| [fall_detection_apps/dashboard](fall_detection_apps/dashboard) | **Monitor:** the staff dashboard |
| [fall_detection_apps/edge](fall_detection_apps/edge) | `fake_radar.py`, which stands in for the radar PC |
| [fall_detection_apps/docs](fall_detection_apps/docs) | Requirements, API and database design |
| [novelda-uwb-demos](novelda-uwb-demos) | Novelda's demo code, which the recorder uses (submodule) |

**Not built yet:** the service that sends the model's alarms to the server (`edge/detector_service.py`), and real phone calls. Until then, `fake_radar.py` or the simulator page sends the falls, and calls are simulated.

## Get the code

You need Windows, Git with Git LFS (included in Git for Windows), [uv](https://docs.astral.sh/uv/) and Node.js 22 or newer.

```powershell
git clone --recurse-submodules <address of this repository>
```

If you cloned without `--recurse-submodules`, run `git submodule update --init` in the folder.

**Keep `novelda-uwb-demos` on v0.6**, the version this repository pins. Newer versions are for SDK 1.0 and lack files the recorder needs.

## Try it without a radar

From the folder with this README:

```powershell
cd fall_detection_apps\dashboard
npm ci
npm run build
cd ..\phone-app
npm ci
npm run export:web
cd ..\server
uv run python -m keplesafe.voice --download    # the phone's voice, 120 MB
uv run python -m keplesafe --fast
```

Then open:
- http://127.0.0.1:8001/sim/ to simulate a fall and answer as the elder;
- http://127.0.0.1:8001/ to watch it on the dashboard.

The first start creates `config/seed.json` with new device keys. [The server's README](fall_detection_apps/server/README.md) has a full checklist.

## What isn't in this repository

| Missing | Why | How to get it |
|---|---|---|
| `X7_SDK_0.6_x64-win/` | Novelda's licence forbids sharing it | Get X7 SDK **0.6** from [Novelda](https://dev.novelda.com) and unpack it next to this README |
| `fall_classifier_model/data/` | Radar recordings of people, 1.9 GB, which the licence also covers | Ask the project's owner. You need it to train, not to run the model |
| Plots in `fall_classifier_model/training/results/` | They show the recordings | With the recordings, run `explore.py` and `fake_stream.py` |
| `fall_detection_apps/.env` | API keys | Copy `.env.example` to `.env` and fill it in. The server also runs without it |

## Use the radar

The SDK works only with Python 3.10. With the SDK unpacked, from the folder with this README:

```powershell
$root = (Get-Location).Path
[Environment]::SetEnvironmentVariable("X7_SDK_DIR", "$root\X7_SDK_0.6_x64-win", "User")
[Environment]::SetEnvironmentVariable("NOVELDA_DEMOS_DIR", "$root\novelda-uwb-demos\novelda-uwb-demos", "User")

cd fall_classifier_model\fall_classifier_based_on_uwb_sensor
uv venv .venv --python 3.10
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
uv pip install --python .venv\Scripts\python.exe torch --index-url https://download.pytorch.org/whl/cpu
```

Open a new terminal so it picks up the two folders, and plug in the radar. Windows usually installs its USB driver (FTDI D2XX) by itself. Then, from the recorder's folder:

```powershell
.venv\Scripts\python.exe x7_gui.py               # live view and recording
.venv\Scripts\python.exe ..\inference\live.py    # live fall detection
```
