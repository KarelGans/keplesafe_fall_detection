#!/usr/bin/env python3
"""Pretend radar PC: sends the radar PC's calls (docs/API.md section 2) to the Keplesafe server.

Use it on the radar PC to check its way to the server (the tunnel URL and the device key) before
the radar itself works, or on any computer to drive the system without the radar. It behaves
like the real detector service: activity every 2 s, fall events when you ask, and when the
server can't be reached it keeps the samples and sends them later as a batch (DET-4).

Standard library only (Python 3.10 or later), so it runs anywhere:

    python fake_radar.py                      reads edge/config.json next to this file
    python fake_radar.py --server https://example.trycloudflare.com --device radar-01 --key k7m2-q9xa-3fpe-w8tz

Then type a letter and press Enter:
    f  a fall                     m  the person moves         s  the person keeps still
    o  the radar goes offline     r  it comes back            d  resend the last fall (duplicate)
    h  health check               q  quit
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

TZ = timezone(timedelta(hours=8))  # Taiwan; the server stores every time with +08:00
HERE = Path(__file__).resolve().parent
MAX_BACKLOG = 1800  # one hour of 2 s samples (API.md section 2.3)


def now_iso() -> str:
    return datetime.now(TZ).isoformat(timespec="milliseconds")


def clock() -> str:
    return datetime.now(TZ).strftime("%H:%M:%S")


class FakeRadar:
    def __init__(self, server: str, device: str, key: str):
        self.server, self.device, self.key = server.rstrip("/"), device, key
        self.moving = False
        self.sending = True
        self.running = True
        self.backlog: deque = deque(maxlen=MAX_BACKLOG)  # activity samples not delivered yet
        self.falls: deque = deque()  # fall events not delivered yet (sent before activity)
        self.counter = 0
        self.last_fall: dict | None = None
        self.sent = 0
        self.last_status: str | None = None
        self.retry_wait = 1.0
        self.lock = threading.Lock()

    # ------------------------------------------------------------ HTTP

    def post(self, path: str, body: dict) -> tuple[int | None, str]:
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.server + path, data=data, method="POST", headers={
            "Content-Type": "application/json", "X-Device-Key": self.key, "User-Agent": "keplesafe-fake-radar"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310 (the server URL from the config)
                return r.status, r.read(2000).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read(2000).decode("utf-8", "replace")
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            return None, str(getattr(e, "reason", e))

    def get(self, path: str) -> tuple[int | None, str]:
        try:
            with urllib.request.urlopen(self.server + path, timeout=10) as r:  # noqa: S310
                return r.status, r.read(2000).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read(2000).decode("utf-8", "replace")
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            return None, str(getattr(e, "reason", e))

    # ------------------------------------------------------------ what the detector service does

    def fall(self) -> None:
        self.counter += 1
        event = {"device_id": self.device, "event_id": f"{self.device}-fake-{int(time.time() * 1000)}-{self.counter}",
                 "at": now_iso()}
        self.last_fall = event
        with self.lock:
            self.falls.append(event)
        print(f"{clock()}  fall detected: {event['event_id']}")

    def duplicate(self) -> None:
        if not self.last_fall:
            print("  No fall yet: press f first.")
            return
        with self.lock:
            self.falls.append(self.last_fall)
        print(f"{clock()}  resending {self.last_fall['event_id']}")

    def loop(self) -> None:
        """Every 2 s: deliver waiting falls first, then the backlog, then the current sample."""
        next_sample = time.monotonic()
        while self.running:
            self._deliver_falls()
            if self.sending and time.monotonic() >= next_sample:
                next_sample += 2.0
                with self.lock:
                    self.backlog.append({"at": now_iso(), "moving": self.moving})
                self._deliver_activity()
            time.sleep(0.1)

    def _deliver_falls(self) -> None:
        while self.falls:
            event = self.falls[0]
            status, text = self.post("/api/v1/fall-events", event)
            if status is not None and status < 500:
                with self.lock:
                    self.falls.popleft()
                print(f"{clock()}  POST /api/v1/fall-events -> {status} {text}")
                self.retry_wait = 1.0
                if status == 401:
                    print("  The server refused the device key. Check device_id and device_key.")
            else:
                print(f"{clock()}  fall not delivered ({status or text}); retrying in {self.retry_wait:.0f} s")
                time.sleep(self.retry_wait)
                self.retry_wait = min(30.0, self.retry_wait * 2)
                return

    def _deliver_activity(self) -> None:
        with self.lock:
            pending = list(self.backlog)
        if not pending:
            return
        if len(pending) == 1:
            sample = pending[0]
            status, text = self.post("/api/v1/activity", {"device_id": self.device, **sample})
            delivered = 1 if status == 202 else 0
        else:  # catching up after an outage: up to 500 per request, oldest first
            batch = pending[:500]
            status, text = self.post("/api/v1/activity/batch", {"device_id": self.device, "samples": batch})
            delivered = len(batch) if status == 202 else 0
            if delivered:
                print(f"{clock()}  caught up: sent {delivered} waiting samples in one batch -> {status}")
        if delivered:
            with self.lock:
                for _ in range(delivered):
                    self.backlog.popleft()
            self.sent += delivered
        label = str(status) if status else f"no answer ({text})"
        if label != self.last_status:
            if status == 202:
                print(f"{clock()}  activity is reaching the server (202). Sent so far: {self.sent}")
            elif status == 401:
                print(f"{clock()}  activity refused (401): wrong device_id or device_key")
            else:
                print(f"{clock()}  activity not delivered: {label}. Keeping {len(self.backlog)} sample(s) to send later.")
            self.last_status = label


def load_config(args) -> tuple[str, str, str]:
    cfg = {}
    path = Path(args.config) if args.config else HERE / "config.json"
    if path.exists():
        cfg = json.loads(path.read_text(encoding="utf-8"))
    server = args.server or cfg.get("server_url")
    device = args.device or cfg.get("device_id") or "radar-01"
    key = args.key or cfg.get("device_key")
    if not server or not key:
        sys.exit(f"Give --server and --key, or put server_url and device_key in {path} "
                 f"(copy config.example.json to config.json).")
    return server, device, key


def main() -> None:
    parser = argparse.ArgumentParser(description="Pretend radar PC for the Keplesafe server")
    parser.add_argument("--server", help="the server's public URL, e.g. https://....trycloudflare.com")
    parser.add_argument("--device", help="the radar's device_id, e.g. radar-01")
    parser.add_argument("--key", help="the radar's device key (from config/seed.json on the server)")
    parser.add_argument("--config", help="a config file (default: edge/config.json)")
    args = parser.parse_args()
    server, device, key = load_config(args)
    radar = FakeRadar(server, device, key)
    status, text = radar.get("/api/v1/health")
    print(f"\nPretend radar PC {device} -> {server}")
    print(f"Health check: {status or 'no answer'} {text if status else ''}".rstrip())
    print(__doc__.split("Then type a letter and press Enter:")[1].rstrip())
    print()
    threading.Thread(target=radar.loop, daemon=True).start()
    try:
        for line in sys.stdin:
            cmd = line.strip().lstrip("﻿").lower()[:1]
            if cmd == "f":
                radar.fall()
            elif cmd == "m":
                radar.moving = True
                print(f"{clock()}  the person is moving")
            elif cmd == "s":
                radar.moving = False
                print(f"{clock()}  the person keeps still")
            elif cmd == "o":
                radar.sending = False
                print(f"{clock()}  radar offline: nothing is sent. The server marks it offline after 10 s.")
            elif cmd == "r":
                radar.sending = True
                print(f"{clock()}  radar back online")
            elif cmd == "d":
                radar.duplicate()
            elif cmd == "h":
                status, text = radar.get("/api/v1/health")
                print(f"{clock()}  health: {status or 'no answer'} {text}")
            elif cmd == "q":
                break
            elif cmd:
                print("  f fall, m moving, s still, o offline, r back online, d duplicate, h health, q quit")
    except KeyboardInterrupt:
        pass
    radar.running = False
    print("Stopped.")


if __name__ == "__main__":
    main()
