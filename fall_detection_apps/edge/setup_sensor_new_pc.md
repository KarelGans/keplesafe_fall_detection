# The radar on its own laptop

The radar can run on a different laptop from the server. That laptop runs the fall model itself and sends the server only two things over Wi-Fi:

- a **fall event** whenever the model raises an alarm;
- every 2 s, **whether somebody moves**. This also tells the server the radar is online.

The raw radar data stays on the radar laptop.

```
radar laptop                              server laptop               phone
radar → model (detector_service.py)  ──Wi-Fi──▶  server :8000  ──Wi-Fi──▶  app
                                                  dashboard :8001 (this laptop only)
```

| File | What it is |
|---|---|
| `detector_service.py` | Runs the live fall model (`fall_classifier_model/inference/live.py`) on the radar and sends falls and movement to the server |
| `config.example.json` | The settings to copy to `config.json` |
| `fake_radar.py` | A pretend radar: sends the same calls without a radar (see the [server README](../server/README.md#the-pretend-radar-pc-on-its-own)) |

## What you need

- **A Windows 64-bit laptop** for the radar. The radar's SDK only works on Windows.
- **The radar** (Novelda X7F202) and its USB cable.
- **The `X7_SDK_0.6_x64-win` folder.** It isn't in the repository because Novelda's licence forbids sharing it. Copy it from the server laptop by USB stick, where it sits next to the main README.
- **The radar's key** from the server laptop's `fall_detection_apps\config\seed.json` (step 2), on the same USB stick.
- **One Wi-Fi network** for the radar laptop, the server laptop and the phone. A tablet or phone hotspot works.
- **Internet during setup** for the downloads. Detection itself only needs the Wi-Fi to the server.

## 1. On the server laptop (once)

The server must accept connections from other devices on port 8000. Run these in an **administrator** PowerShell while connected to the demo Wi-Fi:

```powershell
Set-NetConnectionProfile -InterfaceAlias "Wi-Fi" -NetworkCategory Private
New-NetFirewallRule -DisplayName "Keplesafe server (port 8000)" -Direction Inbound -Protocol TCP -LocalPort 8000 -Profile Private -Action Allow
```

- The first line marks the network as Private; the firewall rule only opens port 8000 on Private networks. Windows remembers the setting for that Wi-Fi.
- Pick the network by adapter (`-InterfaceAlias`), as above, rather than by name: hotspot names can end in an invisible space, and then `-Name` doesn't find them.
- Run `New-NetFirewallRule` only once; each run adds another copy of the rule.
- Port 8001, the dashboard, stays closed to other devices. Never open it: it has no login.

Then start the server as usual (see the [server README](../server/README.md#start-it)):

```powershell
$env:Path = "$env:LOCALAPPDATA\Programs\uv;$env:Path"   # only if uv isn't on PATH
cd <repository>\fall_detection_apps\server
uv run python -m keplesafe
```

**Write down the server's address.** The server's start-up text lists it as `http://<address>:8000`. You can also run `ipconfig` and look at the Wi-Fi adapter's IPv4 address.

## 2. Set up the radar laptop (once)

Use a normal PowerShell, not an administrator one.

**Test the connection first.** Join the same Wi-Fi as the server laptop. In a browser, open `http://<server address>:8000/api/v1/health`. It should show `"ok":true`. If it doesn't load, fix that before going on: see [If something doesn't work](#if-something-doesnt-work).

**Install Git and uv.** Skip either if it's already installed:

```powershell
winget install --id Git.Git -e
winget install --id astral-sh.uv -e
```

Close PowerShell and open a new one, so it finds both.

**Get the code:**

```powershell
cd $HOME
git clone --recurse-submodules https://github.com/KarelGans/keplesafe_fall_detection
cd keplesafe_fall_detection
```

**Copy in the SDK.** Put the `X7_SDK_0.6_x64-win` folder from the USB stick inside `keplesafe_fall_detection`, next to `README.md`.

**Install Python 3.10 and the packages.** The SDK only works with Python 3.10; uv downloads it by itself:

```powershell
cd fall_classifier_model\fall_classifier_based_on_uwb_sensor
uv venv .venv --python 3.10
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
uv pip install --python .venv\Scripts\python.exe torch --index-url https://download.pytorch.org/whl/cpu
```

**Create `config.json`.** The radar's key is the `key` of `radar-01` in `fall_detection_apps\config\seed.json` **on the server laptop** (line 33). It is not on GitHub: bring it over on the USB stick, not by chat or email. Put the server's address and the key in the first two lines:

```powershell
$server = "http://<server address>:8000"
$key = "<the radar-01 key from the server laptop's seed.json>"
cd ..\..\fall_detection_apps\edge
$json = @{ server_url = $server; device_id = "radar-01"; device_key = $key } | ConvertTo-Json
[IO.File]::WriteAllText("$PWD\config.json", $json)
```

The key must match the server's `config/seed.json`. When the server laptop gets new keys, put the new `radar-01` key in `config.json` too. If you write `config.json` by hand in Notepad, save it as plain **UTF-8**, not "UTF-8 with BOM": Python can't read the second.

`config.json` looks like this:

```json
{
  "server_url": "http://<server address>:8000",
  "device_id": "radar-01",
  "device_key": "xxxx-xxxx-xxxx-xxxx"
}
```

## 3. Run it (every time)

1. Start the server on the server laptop first.
2. Plug the radar into the radar laptop. The first time, Windows installs its USB driver (FTDI D2XX) by itself; Device Manager then lists it as `FT4222H`.
3. From the repository folder on the radar laptop:

```powershell
cd fall_classifier_model\fall_classifier_based_on_uwb_sensor
.venv\Scripts\python.exe ..\..\fall_detection_apps\edge\detector_service.py --threshold 0.8
```

Within a few seconds you should see:

- `starting the radar (the firmware upload takes a few seconds)...`, then `streaming: ...`;
- `connected: http://...:8000 receives data from radar-01`;
- a status line with the stream time, the fall probability and the number of alarms.

On the dashboard (`http://127.0.0.1:8001/` on the server laptop), the elder's radar shows as online. When the model detects a fall, it prints `FALL DETECTED` and `fall sent to the server: inc-...`, and the phone asks the elder if they're OK.

Press `Ctrl+C` to stop. Falls that haven't reached the server yet get 5 more seconds to go out.

Only one program can use the radar at a time. Close `x7_gui.py`, `live.py` or another `detector_service.py` first.

## Options

`detector_service.py` takes `live.py`'s options, plus its own:

| Option | What it does |
|---|---|
| `--threshold 0.8` | Fall probability needed for an alarm. Lower means more sensitive. Without this option it uses the model's own threshold, 0.998, which raised no alarms in our first live tests. |
| `--server http://<address>:8000` | Overrides `server_url` in `config.json`, for example when the address has changed |
| `--key`, `--device` | Override `device_key` and `device_id` |
| `--config <file>` | Another settings file instead of `edge/config.json` |
| `--moving-db 10` | How strong a movement must be to count as "moving", in dB above the noise. Higher means less sensitive. |
| `--quiet` | No beep when a fall is detected |
| `--replay <file.npz>` | Plays a recording instead of the radar, to test without one |

Every alarm is also added to `fall_classifier_model/inference/output/live_alarms.csv` on the radar laptop.

## If the server's address changes

A hotspot can give the server laptop a new address after it's switched off and on. Check the address in the server's start-up text, then either:

- add `--server http://<new address>:8000` to the command in step 3; or
- change `server_url` in `edge/config.json`.

Change the server URL in the phone app's settings too.

## When the network drops

The radar laptop keeps detecting. Falls wait in memory, plus up to an hour of movement samples. When the server can be reached again, it sends them, falls first.

The server notices after 10 s without movement samples. The dashboard then shows the radar as offline. If a fall is being handled at that moment, the server notes it in the incident's timeline, and without the AI agent it calls the hospital, since it can no longer see whether the elder gets up. The AI agent hears about it and decides itself.

## If something doesn't work

| What you see | What to do |
|---|---|
| The health page doesn't load (start of step 2) | Both laptops on the same Wi-Fi? Server running? On the server laptop, is the network Private and the firewall rule in place (step 1)? Some school and office Wi-Fi block laptops from reaching each other: use a hotspot instead. |
| `activity NOT delivered: no answer (...)` | Same as above: the radar laptop can't reach the server. It keeps trying, and catches up when it can. |
| `NOT delivered: the server refused the device_id or device_key` | The key in `config.json` doesn't match the server's `config/seed.json`. Make `config.json` again (step 2). |
| `FileNotFoundError: ... X7_SDK_0.6_x64-win\bin` | The SDK folder is missing or in the wrong place. It must be in the repository folder, next to `README.md`. |
| It stops while starting the radar | Check the USB cable and that Device Manager lists `FT4222H`. Close other programs that use the radar. |
| No `FALL DETECTED` when you fall | Lower `--threshold`, for example to 0.7. Mount the radar as in the training recordings: on the wall, about 2.1 m high, not tilted, facing the room. |
