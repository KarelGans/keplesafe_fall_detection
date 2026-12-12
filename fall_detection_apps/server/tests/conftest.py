"""Shared test setup: a seed with one live elder, a database in a temporary folder, and a clock
that only moves when a test moves it."""
from __future__ import annotations

import copy
import json
from datetime import timedelta

import pytest

from keplesafe import views
from keplesafe.__main__ import build
from keplesafe.clock import FakeClock
from keplesafe.config import Config

RADAR_KEY = "radar-key-0001"
PHONE_TOKEN = "phone-token-0001"

SEED = {
    "elders": [{
        "id": "e-01", "name": "Mei Lin", "age": 78, "address": "12 Daxue Rd, East Dist., Hsinchu",
        "notes": "Uses a walker.", "visit_interval_days": 30,
        "last_visit": {"date": "2026-11-20", "visitor": "Amy", "type": "care"},
        "rooms": [{"id": "r-01", "room_name": "bedroom"}],
        "devices": [
            {"id": "radar-01", "kind": "radar", "room_id": "r-01", "key": RADAR_KEY},
            {"id": "phone-01", "kind": "phone", "token": PHONE_TOKEN},
        ],
        "contacts": [
            {"id": "c-01", "name": "Hospital line", "relation": "Hospital", "phone": "+886900000002", "role": "hospital"},
            {"id": "c-02", "name": "Lin Hui", "relation": "Daughter", "phone": "+886900000001", "role": "family"},
        ],
    }],
    "timers": {},
}


def write_seed(tmp_path, seed: dict | None = None, timers: dict | None = None):
    data = copy.deepcopy(seed or SEED)
    if timers:
        data["timers"] = timers
    path = tmp_path / "seed.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.fixture
def cfg(tmp_path) -> Config:
    seed = write_seed(tmp_path)
    return Config(db_path=tmp_path / "test.db", seed_path=seed, seed_example_path=seed,
                  phone_web_dir=tmp_path / "no-phone-web", dashboard_dir=tmp_path / "no-dashboard")


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def app(cfg, clock):
    a = build(cfg, clock=clock)
    a.hub.start()
    yield a
    a.hub.conn.close()


class Rig:
    """Drives the hub the way the radar PC, the phone and the clock would."""

    def __init__(self, app, clock: FakeClock):
        self.app, self.hub, self.clock = app, app.hub, clock
        self.radar = self.hub.devices["radar-01"]
        self.phone = self.hub.devices["phone-01"]
        self.queue = self.hub.connect_phone(self.phone)
        self.events: list[tuple[str, dict]] = []
        self.n = 0
        self.radar_on = True
        self.moving = False
        self.hub.activity(self.radar, [(clock.now(), False)])  # the radar is online

    # inputs
    def fall(self) -> dict:
        self.n += 1
        return self.hub.fall(self.radar, f"radar-01-{self.n:06d}", self.clock.now())

    def answer(self, text: str, confidence: float | None = 0.9, prompt_id: str | None = None):
        run = self.hub.open_run("e-01")
        assert run is not None and run.prompt is not None, "no question is open"
        return self.hub.answer(self.phone, run.incident_id, prompt_id or run.prompt["prompt_id"], text,
                               confidence, [], "app")

    def wait(self, seconds: float, step: float = 0.5) -> None:
        """Lets time pass; the radar keeps sending every 2 s unless radar_on is False."""
        end = self.clock.now() + timedelta(seconds=seconds)
        last_sample = self.clock.now()
        while self.clock.now() < end:
            self.clock.advance(min(step, (end - self.clock.now()).total_seconds()))
            if self.radar_on and (self.clock.now() - last_sample).total_seconds() >= 2:
                self.hub.activity(self.radar, [(self.clock.now(), self.moving)])
                last_sample = self.clock.now()
            self.hub.tick()

    # outputs
    def drain(self) -> list[tuple[str, dict]]:
        out = []
        while not self.queue.empty():
            item = self.queue.get_nowait()
            if item is not None:
                out.append(item)
        self.events.extend(out)
        return out

    def said(self) -> list[str]:
        self.drain()
        return [d["say"] for e, d in self.events if e in ("say", "prompt")]

    def incident(self, incident_id: str | None = None) -> dict:
        if incident_id is None:
            incident_id = self.hub.conn.execute("SELECT id FROM incidents ORDER BY id DESC LIMIT 1").fetchone()["id"]
        return views.incident_view(self.hub, incident_id)

    def state(self) -> str:
        return self.incident()["state"]


@pytest.fixture
def rig(app, clock) -> Rig:
    return Rig(app, clock)
