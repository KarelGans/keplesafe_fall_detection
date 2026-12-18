#!/usr/bin/env python3
"""Connects the fall model to the Keplesafe server: runs live detection on the radar and sends the
radar PC's calls (docs/API.md section 2).

    python detector_service.py                        reads edge/config.json next to this file
    python detector_service.py --threshold 0.8        any live.py option works too (--replay, --record, ...)

Run it with the recorder's Python 3.10 environment, like inference/live.py. It IS live.py, with two additions:
  * every alarm is also sent as a fall event (DET-2);
  * every 2 s it sends whether somebody moves, which is also the radar's heartbeat (DET-3).
Alarms are still printed and added to inference/output/live_alarms.csv. When the server can't be reached,
falls and up to an hour of activity wait in memory and are sent later, falls first (DET-4). When the radar
stops delivering data, the activity stops too, so the server shows the radar as offline.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]  # the folder with the main README
INFERENCE = ROOT / "fall_classifier_model" / "inference"
RADAR_FOLDERS = {  # what x7_probe.py needs, and where this repository keeps it
    "X7_SDK_DIR": ROOT / "X7_SDK_0.6_x64-win",
    "NOVELDA_DEMOS_DIR": ROOT / "novelda-uwb-demos" / "novelda-uwb-demos",
}
sys.path.insert(0, str(HERE))
from fake_radar import MAX_BACKLOG, clock, load_config, now_iso  # noqa: E402

SAMPLE_S = 2.0                # one activity sample every 2 s
STALE_S = 3.0                 # no radar data for this long: stop sending activity
MOVE_BAND_HZ = (12.0, 150.0)  # roughly 0.25-3 m/s: body movement, above breathing and below the noise bins
MOVE_COLUMNS = 4              # at least 0.2 s of movement within the 2 s (the maps have 20 columns per second)


class Motion:
    """Does somebody move? From the Doppler columns the detector computes anyway (one per 50 ms): the strongest
    Doppler bin in the movement band, in dB above the noise floor of the same column."""

    def __init__(self, doppler_hz, threshold_db: float, noise_hz: float):
        f = np.abs(doppler_hz)
        self.band = (f >= MOVE_BAND_HZ[0]) & (f <= MOVE_BAND_HZ[1])
        self.noise = f > noise_hz
        self.threshold_db = threshold_db
        self.levels: deque = deque(maxlen=int(SAMPLE_S * 20))
        self.last_data = float("-inf")
        self.lock = threading.Lock()

    def update(self, doppler_db) -> None:
        if not len(doppler_db):
            return
        level = doppler_db[:, self.band].max(axis=1) - np.median(doppler_db[:, self.noise], axis=1)
        with self.lock:
            self.levels.extend(level.tolist())
            self.last_data = time.monotonic()

    def sample(self) -> bool | None:
        """True or False for the last 2 s; None when the radar delivers nothing."""
        with self.lock:
            if time.monotonic() - self.last_data > STALE_S:
                return None
            return sum(level >= self.threshold_db for level in self.levels) >= MOVE_COLUMNS


class Uplink(threading.Thread):
    """Delivers fall events and activity to the server from its own thread, so a slow network never stalls
    the detection."""

    def __init__(self, server: str, device: str, key: str):
        super().__init__(daemon=True)
        self.server, self.device, self.key = server.rstrip("/"), device, key
        self.motion: Motion | None = None
        self.falls: deque = deque()
        self.backlog: deque = deque(maxlen=MAX_BACKLOG)
        self.wake, self.stopping = threading.Event(), False
        self.retry_wait, self.retry_at = 1.0, 0.0
        self.last_problem: str | None = "not connected yet"

    def fall(self) -> None:
        self.falls.append({"device_id": self.device, "event_id": f"{self.device}-{time.time_ns() // 1_000_000}",
                           "at": now_iso()})
        self.wake.set()

    def post(self, path: str, body: dict) -> tuple[int | None, str]:
        req = urllib.request.Request(self.server + path, data=json.dumps(body).encode("utf-8"), method="POST", headers={
            "Content-Type": "application/json", "X-Device-Key": self.key, "User-Agent": "keplesafe-detector"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310 (the server URL from the config)
                return r.status, r.read(2000).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read(2000).decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001  whatever the network does, this thread must live on
            return None, str(getattr(e, "reason", e))

    def say(self, text: str) -> None:
        print(f"\n  [{clock()}] {text}", flush=True)  # on its own line, below live.py's status line

    def run(self) -> None:
        next_sample = 0.0
        while not self.stopping:
            self.wake.wait(0.1)
            self.wake.clear()
            now = time.monotonic()
            if now >= next_sample:
                next_sample = now + SAMPLE_S
                moving = self.motion.sample() if self.motion else None
                if moving is not None:
                    self.backlog.append({"at": now_iso(), "moving": moving})
            if now >= self.retry_at:
                self.deliver()

    def deliver(self) -> None:
        """Falls first, then activity. Stops at the first failure and waits longer after each one."""
        while self.falls:
            status, text = self.post("/api/v1/fall-events", self.falls[0])
            if status != 202:
                return self.failed("fall event", status, text)
            self.falls.popleft()
            self.ok()
            self.say(f"fall sent to the server: {json.loads(text).get('incident_id')}")
        while self.backlog:
            batch = [self.backlog[i] for i in range(min(500, len(self.backlog)))]
            if len(batch) == 1:
                status, text = self.post("/api/v1/activity", {"device_id": self.device, **batch[0]})
            else:
                status, text = self.post("/api/v1/activity/batch", {"device_id": self.device, "samples": batch})
            if status != 202:
                return self.failed("activity", status, text)
            for _ in batch:
                self.backlog.popleft()
            self.ok()
            if self.falls:
                return None  # a new fall goes before the rest of the backlog; the next round sends it

    def ok(self) -> None:
        self.retry_wait, self.retry_at = 1.0, 0.0
        if self.last_problem:
            self.say(f"connected: {self.server} receives data from {self.device}")
            self.last_problem = None

    def failed(self, what: str, status: int | None, text: str) -> None:
        self.retry_at = time.monotonic() + self.retry_wait
        self.retry_wait = min(30.0, self.retry_wait * 2)
        problem = {None: f"no answer ({text})", 401: "the server refused the device_id or device_key"}.get(
            status, f"{status} {text}")
        if problem != self.last_problem:
            self.say(f"{what} NOT delivered: {problem}. Keeping it and trying again.")
            self.last_problem = problem

    def finish(self, seconds: float = 5.0) -> None:
        """Before the program ends: give falls that are still waiting a last chance."""
        self.stopping = True
        self.join(12)
        end = time.monotonic() + seconds
        while self.falls and time.monotonic() < end:
            self.deliver()
            if self.falls:
                time.sleep(0.5)
        if self.falls:
            self.say(f"WARNING: {len(self.falls)} fall(s) could not be delivered to the server.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                 allow_abbrev=False)
    ap.add_argument("--server", help="the server's public URL, e.g. http://127.0.0.1:8000")
    ap.add_argument("--device", help="the radar's device_id, e.g. radar-01")
    ap.add_argument("--key", help="the radar's device key (from config/seed.json on the server)")
    ap.add_argument("--config", help="a config file (default: edge/config.json)")
    ap.add_argument("--moving-db", type=float, default=10.0,
                    help="movement: dB above the noise floor (default 10; higher = less sensitive)")
    a, live_args = ap.parse_known_args()

    for name, folder in RADAR_FOLDERS.items():  # so it also starts in a terminal that lacks the two variables
        if not os.environ.get(name) and folder.is_dir():
            os.environ[name] = str(folder)
    sys.path.insert(0, str(INFERENCE))
    import fall_detector as fdet
    import live

    uplink = Uplink(*load_config(a))
    uplink.motion = Motion(fdet.doppler_axis(), a.moving_db, fdet.HF_NOISE_HZ)

    class Detector(fdet.FallDetector):
        def _stft(self, starts, chunk=256):
            doppler, ranges = super()._stft(starts, chunk)
            uplink.motion.update(doppler)
            return doppler, ranges

    local_alarm = live.on_alarm

    def on_alarm(event, log_path, quiet):
        uplink.fall()  # first: nothing local may delay or stop it
        local_alarm(event, log_path, quiet)

    fdet.FallDetector, live.on_alarm = Detector, on_alarm  # live.main() looks both up when it runs
    if not any(x.split("=")[0] == "--threads" for x in live_args):
        live_args += ["--threads", "1"]  # more threads only keep the CPU busy waiting between windows
    sys.argv = ["live.py", *live_args]
    uplink.start()
    try:
        live.main()
    finally:
        uplink.finish()


if __name__ == "__main__":
    main()
