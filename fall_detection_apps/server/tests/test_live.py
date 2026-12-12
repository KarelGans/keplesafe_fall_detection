"""The real thing: both servers on free ports, real HTTP, and a phone listening to the real event
stream, with short timers. This is what the phone app and the radar PC see."""
import asyncio
import json
import queue
import socket
import threading
import time

import httpx
import pytest

from keplesafe.__main__ import build, serve
from keplesafe.config import Config

from .conftest import PHONE_TOKEN, RADAR_KEY, write_seed

FAST = {"ask_timeout_s": 4, "ask_reminder_s": 2, "get_up_timeout_s": 4, "move_check_still_s": 2,
        "move_check_moved_s": 3, "radar_offline_s": 3, "pretend_call_s": 0.4, "clear_after_s": 0.4,
        "call_backoff_s": 0.2, "settle_s": 0.5}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def live(tmp_path):
    seed = write_seed(tmp_path, timers=FAST)
    cfg = Config(public_host="127.0.0.1", public_port=_free_port(), local_port=_free_port(),
                 db_path=tmp_path / "live.db", seed_path=seed, seed_example_path=seed, phone_web_dir=tmp_path / "web",
                 dashboard_dir=tmp_path / "dash")
    app = build(cfg)
    holder: dict = {}
    started = threading.Event()

    def run():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        holder["loop"], holder["stop"] = loop, asyncio.Event()
        loop.call_soon(started.set)
        loop.run_until_complete(serve(app, holder["stop"], banner=False))
        loop.close()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    started.wait(5)
    public = f"http://127.0.0.1:{cfg.public_port}"
    local = f"http://127.0.0.1:{cfg.local_port}"
    for _ in range(100):
        try:
            httpx.get(public + "/api/v1/health", timeout=0.5)
            httpx.get(local + "/openapi.json", timeout=0.5)
            break
        except httpx.HTTPError:
            time.sleep(0.05)
    radar = Radar(public)
    yield app, public, local, radar
    radar.stop()
    holder["loop"].call_soon_threadsafe(holder["stop"].set)
    thread.join(10)


class Radar:
    """Sends activity every 0.5 s, like the radar PC (every 2 s) but faster."""

    def __init__(self, base: str):
        self.base, self.moving, self.running = base, False, True
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()
        self.n = 0

    def _loop(self):
        with httpx.Client(timeout=2) as c:
            while self.running:
                try:
                    c.post(self.base + "/api/v1/activity", headers={"X-Device-Key": RADAR_KEY},
                           json={"device_id": "radar-01", "at": _now(), "moving": self.moving})
                except httpx.HTTPError:
                    pass
                time.sleep(0.5)

    def fall(self) -> httpx.Response:
        self.n += 1
        return httpx.post(self.base + "/api/v1/fall-events", headers={"X-Device-Key": RADAR_KEY},
                          json={"device_id": "radar-01", "event_id": f"radar-01-live-{time.time_ns()}", "at": _now()})

    def stop(self):
        self.running = False


def _now() -> str:
    from keplesafe.clock import Clock, iso
    return iso(Clock().now())


class Phone:
    """Listens to /api/v1/phone/stream like the app, on its own thread."""

    def __init__(self, base: str, token: str = PHONE_TOKEN, by_query: bool = False):
        self.base, self.token, self.by_query = base, token, by_query
        self.events: queue.Queue = queue.Queue()
        self.status: int | None = None
        self.ended = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        url = self.base + "/api/v1/phone/stream" + (f"?token={self.token}" if self.by_query else "")
        headers = {} if self.by_query else {"Authorization": f"Bearer {self.token}"}
        try:
            with httpx.stream("GET", url, headers=headers, timeout=httpx.Timeout(5, read=30)) as r:
                self.status = r.status_code
                event, data = None, []
                for line in r.iter_lines():
                    if line == "":
                        if event:
                            self.events.put((event, json.loads("\n".join(data) or "{}")))
                        event, data = None, []
                    elif line.startswith("event:"):
                        event = line[6:].strip()
                    elif line.startswith("data:"):
                        data.append(line[5:].lstrip())
        except httpx.HTTPError:
            pass
        self.ended.set()

    def next(self, event: str, where=lambda d: True, timeout: float = 8) -> dict:
        end = time.time() + timeout
        seen = []
        while time.time() < end:
            try:
                e, d = self.events.get(timeout=max(0.01, end - time.time()))
            except queue.Empty:
                break
            seen.append((e, d))
            if e == event and where(d):
                return d
        raise AssertionError(f"no {event} event; got {seen}")

    def answer(self, prompt: dict, text: str) -> httpx.Response:
        return httpx.post(f"{self.base}/api/v1/incidents/{prompt['incident_id']}/answer",
                          headers={"Authorization": f"Bearer {self.token}"},
                          json={"prompt_id": prompt["prompt_id"], "text": text, "confidence": 0.9, "source": "app"})


def test_help_over_real_http_calls_and_staff_resolve(live):
    app, public, local, radar = live
    phone = Phone(public)
    time.sleep(0.3)
    r = radar.fall()
    assert r.status_code == 202 and r.json()["duplicate"] is False
    assert phone.next("state")["state"] == "asking"
    prompt = phone.next("prompt")
    assert prompt["say"].startswith("Possible fall detected")
    a = phone.answer(prompt, "help me")
    assert (a.status_code, a.json()) == (200, {"class": "help", "next_state": "escalated"})
    assert phone.next("state")["label"] == "Calling your family and the hospital"
    assert phone.next("say")["say"].startswith("I am calling the hospital")
    assert phone.next("say")["say"] == "Help is on the way. Please stay still."  # a pretend call connected
    rows = httpx.get(local + "/api/v1/incidents/open").json()
    assert [(x["state"], x["answer"]) for x in rows] == [("escalated", "help me")]
    res = httpx.post(f"{local}/api/v1/incidents/{prompt['incident_id']}/resolve",
                     json={"resolution": "real_fall", "note": "", "resolved_by": "Amy"})
    assert res.status_code == 200 and res.json()["state"] == "resolved"
    assert phone.next("clear")["incident_id"] == prompt["incident_id"]


def test_ok_and_movement_closes_and_the_phone_goes_idle(live):
    app, public, local, radar = live
    phone = Phone(public, by_query=True)  # the web page's way of signing in
    time.sleep(0.3)
    radar.fall()
    prompt = phone.next("prompt")
    assert phone.answer(prompt, "I'm OK").json() == {"class": "ok", "next_state": "move_check"}
    assert phone.next("say")["say"] == "OK. I will keep watching for a few minutes."
    radar.moving = True
    assert phone.next("say")["say"] == "Thank you. I will keep watching over you."
    phone.next("clear")
    view = httpx.get(f"{local}/api/v1/incidents/{prompt['incident_id']}").json()
    assert (view["state"], view["outcome"]) == ("closed", "closed_ok")


def test_silence_is_asked_again_then_escalates(live):
    app, public, local, radar = live
    phone = Phone(public)
    time.sleep(0.3)
    radar.fall()
    first = phone.next("prompt")
    again = phone.next("prompt", timeout=4)
    assert again["say"].startswith("I did not hear you") and again["prompt_id"] != first["prompt_id"]
    assert phone.next("state", lambda d: d["state"] == "escalated", timeout=5)


def test_a_dropped_stream_reconnects_and_catches_up(live):
    app, public, local, radar = live
    phone = Phone(public)
    time.sleep(0.3)
    radar.fall()
    prompt = phone.next("prompt")
    dropped = httpx.post(local + "/sim/api/phones/drop").json()["dropped"]
    assert dropped >= 1
    assert phone.ended.wait(3)
    again = Phone(public)  # the app reconnects
    assert again.next("state")["state"] == "asking"
    assert again.next("prompt")["prompt_id"] == prompt["prompt_id"]  # the same question, not a new one


def test_wrong_tokens_and_keys_are_refused_on_the_real_server(live):
    app, public, local, radar = live
    bad = Phone(public, token="not-the-token")
    assert bad.ended.wait(3) and bad.status == 401
    r = httpx.post(public + "/api/v1/activity", headers={"X-Device-Key": "nope"},
                   json={"device_id": "radar-01", "at": _now(), "moving": False})
    assert r.status_code == 401 and r.json()["error"]["code"] == "unauthorized"
    assert httpx.get(public + "/api/v1/incidents/open").status_code == 404  # the dashboard is not public


def test_the_simulator_sends_every_call_for_real(live):
    app, public, local, radar = live
    radar.stop()
    sim = lambda path, body=None: httpx.post(local + "/sim/api" + path, json=body or {}, timeout=10).json()  # noqa: E731
    assert sim("/health")["status"] == 200
    fall = sim("/radar/radar-01/fall")
    assert (fall["method"], fall["path"], fall["status"]) == ("POST", "/api/v1/fall-events", 202)
    assert fall["headers"]["X-Device-Key"].endswith("…")  # the key is never shown in full
    assert sim("/radar/radar-01/duplicate")["response"]["duplicate"] is True
    assert sim("/radar/radar-01/activity")["status"] == 202
    assert sim("/radar/radar-01/batch", {"count": 5, "moving": True})["response"] == {"accepted": 5}
    assert sim("/radar/radar-01/bad-key")["status"] == 401
    assert sim("/phone/phone-01/heartbeat")["status"] == 204
    assert sim("/phone/phone-01/push-token")["status"] == 204
    assert sim("/phone/phone-01/bad-token")["status"] == 401
    assert sim("/phone/phone-01/stale-answer")["status"] == 409
    ans = sim("/phone/phone-01/answer", {"text": "I fell but I'm OK"})
    assert (ans["status"], ans["response"]) == (200, {"class": "fell_ok", "next_state": "get_up"})
    assert sim("/phone/phone-01/answer", {"text": "no"})["response"]["next_state"] == "escalated"
    assert sim("/dashboard/open")["response"][0]["state"] == "escalated"
    incident_id = fall["response"]["incident_id"]
    assert sim(f"/dashboard/incident/{incident_id}")["status"] == 200
    resolved = sim(f"/dashboard/resolve/{incident_id}", {"resolution": "unknown", "note": "", "resolved_by": "Test"})
    assert resolved["status"] == 200 and resolved["response"]["state"] == "resolved"
    state = httpx.get(local + "/sim/api/state").json()
    assert state["elders"][0]["incident"]["state"] == "resolved"
    assert any(c["path"] == "/api/v1/fall-events" for c in state["calls"])
    assert any(q["path"] == "/api/v1/fall-events" and q["device"] == "radar-01" for q in state["requests"])
    logged = json.dumps(state["requests"]) + json.dumps(state["calls"])
    assert PHONE_TOKEN not in logged and RADAR_KEY not in logged  # secrets never appear in the logs
    assert "API call simulator" in httpx.get(local + "/sim/").text


def test_the_pretend_radar_and_phone_run_on_their_own(live):
    app, public, local, radar = live
    radar.stop()
    httpx.post(local + "/sim/api/phone/phone-01/connect", json={"on": True})
    httpx.post(local + "/sim/api/radar/radar-01/sending", json={"on": True})
    time.sleep(2.5)
    state = httpx.get(local + "/sim/api/state").json()["elders"][0]
    assert state["radars"][0]["online"] is True
    assert state["phones"][0]["streams"] >= 1 and state["phones"][0]["fake"]["connected"] is True
    httpx.post(local + "/sim/api/radar/radar-01/fall")
    time.sleep(0.5)
    fake = httpx.get(local + "/sim/api/state").json()["elders"][0]["phones"][0]["fake"]
    assert fake["prompt"] and fake["prompt"]["say"].startswith("Possible fall detected")
    httpx.post(local + "/sim/api/radar/radar-01/sending", json={"on": False})
    time.sleep(4)  # radar_offline_s is 3 here
    inc = httpx.get(local + "/sim/api/state").json()["elders"][0]["incident"]
    assert inc["state"] == "escalated"
    assert any(t["text"] == "Escalated: the sensor stopped working" for t in inc["timeline"])
    httpx.post(local + "/sim/api/phone/phone-01/connect", json={"on": False})
