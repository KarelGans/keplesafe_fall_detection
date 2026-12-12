"""The API call simulator (local port only).

A pretend radar PC and a pretend phone send every call in docs/API.md over real HTTP to the
public port (or through the tunnel), exactly as the real devices would, and every call is shown
with its request and answer. So the whole chain can be tested without the radar or the phone,
and the real phone app can still connect at the same time."""
# No `from __future__ import annotations` here: FastAPI must see the body types declared in _routes.
import asyncio
import json
import logging
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

import httpx
from fastapi import APIRouter
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import views
from .clock import iso
from .config import Config
from .errors import ApiError
from .hub import ASK_STATES, Device, Hub
from .web import SSE_HEADERS, RequestLog, sse_events

log = logging.getLogger("keplesafe.sim")
PAGE = Path(__file__).with_name("static") / "simulator.html"


@dataclass
class FakeRadar:
    device: Device
    sending: bool = False  # activity every 2 s, like the real radar PC
    moving: bool = False
    counter: int = 0
    last_event: dict | None = None
    task: asyncio.Task | None = None


@dataclass
class FakePhone:
    device: Device
    want_connected: bool = False
    connected: bool = False
    events: deque = field(default_factory=lambda: deque(maxlen=40))
    pings: int = 0
    prompt: dict | None = None
    task: asyncio.Task | None = None


class Simulator:
    def __init__(self, hub: Hub, cfg: Config, request_log: RequestLog):
        self.hub, self.cfg, self.request_log = hub, cfg, request_log
        self.target = "local"  # or "tunnel": send the radar and phone calls through PUBLIC_URL
        self.calls: deque[dict] = deque(maxlen=120)
        self._seq = 0
        self.client: httpx.AsyncClient | None = None
        self.radars = {d.id: FakeRadar(d) for d in hub.devices.values() if d.kind == "radar" and d.secret}
        self.phones = {d.id: FakePhone(d) for d in hub.devices.values() if d.kind == "phone" and d.secret}
        self.subscribers: set[asyncio.Queue] = set()
        self.analyst = None  # set by build(); shown on the page
        self._flush_pending = False
        hub.listeners.append(self.changed)
        request_log.listeners.append(self.changed)
        self.router = self._routes()

    # ------------------------------------------------------------ plumbing

    def _client(self) -> httpx.AsyncClient:
        if self.client is None:
            self.client = httpx.AsyncClient(timeout=httpx.Timeout(10.0))
        return self.client

    async def close(self) -> None:
        for r in self.radars.values():
            r.sending = False
            if r.task:
                r.task.cancel()
        for p in self.phones.values():
            p.want_connected = False
            if p.task:
                p.task.cancel()
        if self.client:
            await self.client.aclose()

    # ------------------------------------------------------------ remembering the switches

    @property
    def state_file(self):
        return self.cfg.db_path.with_name("simulator.json")

    def save_switches(self) -> None:
        """The pretend radar and phone switches survive a server restart, so testing a restart
        mid-incident (HUB-4) doesn't end in "the sensor stopped working"."""
        data = {"radars": {i: {"sending": r.sending, "moving": r.moving} for i, r in self.radars.items()},
                "phones": {i: {"connected": p.want_connected} for i, p in self.phones.items()}}
        try:
            self.state_file.write_text(json.dumps(data), encoding="utf-8")
        except OSError:
            log.warning("Could not save the simulator's switches to %s", self.state_file)

    def restore_switches(self) -> list[str]:
        """Called once the servers run. Returns what it switched back on."""
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        restored = []
        for device_id, sw in (data.get("radars") or {}).items():
            r = self.radars.get(device_id)
            if r is not None:
                r.moving = bool(sw.get("moving"))
                if sw.get("sending"):
                    self.set_sending(r, True)
                    restored.append(f"the pretend radar {device_id} sends activity again")
        for device_id, sw in (data.get("phones") or {}).items():
            p = self.phones.get(device_id)
            if p is not None and sw.get("connected"):
                self.phone_connect(p, True)
                restored.append(f"the pretend phone {device_id} listens again")
        return restored

    def public_base(self) -> str:
        if self.target == "tunnel" and self.cfg.public_url:
            return self.cfg.public_url
        return f"http://127.0.0.1:{self.cfg.public_port}"

    def local_base(self) -> str:
        return f"http://127.0.0.1:{self.cfg.local_port}"

    def changed(self) -> None:
        """Pushes a fresh snapshot to the open simulator pages, at most every 150 ms."""
        if self._flush_pending or not self.subscribers:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._flush_pending = True
        loop.call_later(0.15, self._flush)

    def _flush(self) -> None:
        self._flush_pending = False
        snap = self.snapshot()
        for queue in list(self.subscribers):
            queue.put_nowait(("snapshot", snap))

    async def send(self, actor: str, method: str, path: str, *, body=None, secret: str | None = None,
                   secret_kind: str = "", base: str | None = None) -> dict:
        """One real HTTP call, recorded for the page."""
        url = (base or self.public_base()) + path
        headers, shown = {}, {}
        if secret_kind == "key":
            headers["X-Device-Key"] = secret or ""
            shown["X-Device-Key"] = _mask(secret)
        elif secret_kind == "bearer":
            headers["Authorization"] = f"Bearer {secret}"
            shown["Authorization"] = f"Bearer {_mask(secret)}"
        self._seq += 1
        entry = {"n": self._seq, "at": iso(self.hub.now()), "actor": actor, "method": method, "url": url,
                 "path": path, "headers": shown, "request": body, "status": None, "ms": None, "response": None,
                 "error": None}
        start = time.perf_counter()
        try:
            r = await self._client().request(method, url, json=body, headers=headers)
            entry["status"] = r.status_code
            if r.content:
                try:
                    entry["response"] = r.json()
                except ValueError:
                    entry["response"] = r.text[:500]
        except httpx.HTTPError as e:
            entry["error"] = f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
        entry["ms"] = round((time.perf_counter() - start) * 1000, 1)
        if not (actor == "Radar PC" and path == "/api/v1/activity" and entry["status"] == 202):
            self.calls.append(entry)  # the every-2-s activity call is counted, not listed
        else:
            self._quiet_activity(entry)
        self.changed()
        return entry

    def _quiet_activity(self, entry: dict) -> None:
        last = self.calls[-1] if self.calls else None
        if last and last.get("repeat_of") == "activity":
            last.update(entry, repeat_of="activity", repeats=last.get("repeats", 1) + 1, n=last["n"])
        else:
            self.calls.append({**entry, "repeat_of": "activity", "repeats": 1})

    # ------------------------------------------------------------ the pretend radar PC

    def radar(self, device_id: str) -> FakeRadar:
        r = self.radars.get(device_id)
        if r is None:
            raise ApiError(404, "not_found", f"No live radar {device_id} in the seed file.")
        return r

    async def radar_fall(self, r: FakeRadar) -> dict:
        if not r.sending:
            self.set_sending(r, True)  # a real radar PC is always sending activity too
        r.counter += 1
        body = {"device_id": r.device.id, "event_id": f"{r.device.id}-sim-{int(time.time() * 1000)}-{r.counter}",
                "at": iso(self.hub.now())}
        r.last_event = body
        return await self.send("Radar PC", "POST", "/api/v1/fall-events", body=body, secret=r.device.secret, secret_kind="key")

    async def radar_duplicate(self, r: FakeRadar) -> dict:
        if r.last_event is None:
            raise ApiError(409, "nothing_to_repeat", "Send a fall first.")
        return await self.send("Radar PC", "POST", "/api/v1/fall-events", body=r.last_event, secret=r.device.secret,
                               secret_kind="key")

    async def radar_activity(self, r: FakeRadar, moving: bool | None = None) -> dict:
        body = {"device_id": r.device.id, "at": iso(self.hub.now()), "moving": r.moving if moving is None else moving}
        return await self.send("Radar PC", "POST", "/api/v1/activity", body=body, secret=r.device.secret, secret_kind="key")

    async def radar_batch(self, r: FakeRadar, count: int, moving: bool) -> dict:
        now = self.hub.now()
        samples = [{"at": iso(now - timedelta(seconds=2 * (count - 1 - i))), "moving": moving} for i in range(count)]
        body = {"device_id": r.device.id, "samples": samples}
        return await self.send("Radar PC", "POST", "/api/v1/activity/batch", body=body, secret=r.device.secret,
                               secret_kind="key")

    async def radar_bad_key(self, r: FakeRadar) -> dict:
        body = {"device_id": r.device.id, "at": iso(self.hub.now()), "moving": False}
        return await self.send("Radar PC", "POST", "/api/v1/activity", body=body, secret="wrong-key-123456",
                               secret_kind="key")

    def set_sending(self, r: FakeRadar, on: bool) -> None:
        r.sending = on
        if on and (r.task is None or r.task.done()):
            r.task = asyncio.get_running_loop().create_task(self._radar_loop(r))
        self.save_switches()
        self.changed()

    async def _radar_loop(self, r: FakeRadar) -> None:
        while r.sending:
            await self.radar_activity(r)
            await asyncio.sleep(2)

    # ------------------------------------------------------------ the pretend phone

    def phone(self, device_id: str) -> FakePhone:
        p = self.phones.get(device_id)
        if p is None:
            raise ApiError(404, "not_found", f"No live phone {device_id} in the seed file.")
        return p

    def phone_connect(self, p: FakePhone, on: bool) -> None:
        p.want_connected = on
        if on and (p.task is None or p.task.done()):
            p.task = asyncio.get_running_loop().create_task(self._phone_loop(p))
        if not on and p.task:
            p.task.cancel()
            p.connected = False
        self.save_switches()
        self.changed()

    async def _phone_loop(self, p: FakePhone) -> None:
        while p.want_connected:
            url = self.public_base() + "/api/v1/phone/stream"
            self._seq += 1
            entry = {"n": self._seq, "at": iso(self.hub.now()), "actor": "Phone", "method": "GET", "url": url,
                     "path": "/api/v1/phone/stream", "headers": {"Authorization": f"Bearer {_mask(p.device.secret)}"},
                     "request": None, "status": None, "ms": None, "response": "(event stream)", "error": None}
            start = time.perf_counter()
            try:
                timeout = httpx.Timeout(10.0, read=60.0)
                headers = {"Authorization": f"Bearer {p.device.secret}", "Accept": "text/event-stream"}
                async with self._client().stream("GET", url, headers=headers, timeout=timeout) as resp:
                    entry["status"] = resp.status_code
                    entry["ms"] = round((time.perf_counter() - start) * 1000, 1)
                    self.calls.append(entry)
                    if resp.status_code != 200:
                        entry["response"] = (await resp.aread()).decode("utf-8", "replace")[:300]
                        p.want_connected = False
                        break
                    p.connected = True
                    self.changed()
                    event, data_lines = None, []
                    async for line in resp.aiter_lines():
                        if line == "":
                            if event:
                                self._phone_event(p, event, "\n".join(data_lines))
                            event, data_lines = None, []
                        elif line.startswith(":"):
                            continue
                        elif line.startswith("event:"):
                            event = line[6:].strip()
                        elif line.startswith("data:"):
                            data_lines.append(line[5:].lstrip())
            except asyncio.CancelledError:
                p.connected = False
                raise
            except httpx.HTTPError as e:
                entry["error"] = f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
                if entry not in self.calls:
                    self.calls.append(entry)
            p.connected = False
            p.events.append({"at": iso(self.hub.now()), "event": "(stream ended)", "data": {}})
            self.changed()
            if p.want_connected:
                await asyncio.sleep(1)  # reconnect, like the app (APP-2)

    def _phone_event(self, p: FakePhone, event: str, raw: str) -> None:
        try:
            data = json.loads(raw) if raw else {}
        except ValueError:
            data = {"raw": raw}
        if event == "ping":
            p.pings += 1
            return
        p.events.append({"at": iso(self.hub.now()), "event": event, "data": data})
        if event == "prompt":
            p.prompt = data
        elif event == "clear" or (event == "state" and data.get("state") not in ASK_STATES):
            p.prompt = None
        self.changed()

    def _current_prompt(self, p: FakePhone) -> dict | None:
        run = self.hub.open_run(p.device.elder_id)
        if p.connected and p.prompt:
            return p.prompt
        if run is not None and run.state in ASK_STATES and run.prompt:
            return run.prompt
        return None

    async def phone_answer(self, p: FakePhone, text: str, confidence: float) -> dict:
        prompt = self._current_prompt(p)
        if prompt is None:
            raise ApiError(409, "no_question", "The phone is not being asked anything right now.")
        body = {"prompt_id": prompt["prompt_id"], "text": text, "confidence": confidence if text else 0,
                "alternatives": [], "source": "simulator"}
        return await self.send("Phone", "POST", f"/api/v1/incidents/{prompt['incident_id']}/answer", body=body,
                               secret=p.device.secret, secret_kind="bearer")

    async def phone_stale_answer(self, p: FakePhone) -> dict:
        row = self.hub.conn.execute(
            "SELECT id FROM incidents WHERE elder_id = ? ORDER BY opened_at DESC LIMIT 1", (p.device.elder_id,)
        ).fetchone()
        if row is None:
            raise ApiError(409, "no_incident", "Simulate a fall first.")
        body = {"prompt_id": "p-old", "text": "I'm OK", "confidence": 0.9, "alternatives": [], "source": "simulator"}
        return await self.send("Phone", "POST", f"/api/v1/incidents/{row['id']}/answer", body=body,
                               secret=p.device.secret, secret_kind="bearer")

    async def phone_heartbeat(self, p: FakePhone, token: str | None = None) -> dict:
        return await self.send("Phone", "POST", "/api/v1/phone/heartbeat", body={},
                               secret=token or p.device.secret, secret_kind="bearer")

    async def phone_push_token(self, p: FakePhone) -> dict:
        return await self.send("Phone", "POST", "/api/v1/phone/push-token",
                               body={"expo_push_token": "ExponentPushToken[simulator]"},
                               secret=p.device.secret, secret_kind="bearer")

    # ------------------------------------------------------------ what the page shows

    def snapshot(self) -> dict:
        hub = self.hub
        elders = []
        for elder_id in sorted(hub.seed.live_elder_ids):
            e = hub.conn.execute("SELECT id, name FROM elders WHERE id = ?", (elder_id,)).fetchone()
            run = hub.open_run(elder_id)
            if run:
                incident_id = run.incident_id
            else:
                last = hub.conn.execute(
                    "SELECT id FROM incidents WHERE elder_id = ? ORDER BY opened_at DESC LIMIT 1", (elder_id,)
                ).fetchone()
                incident_id = last["id"] if last else None
            incident = views.incident_view(hub, incident_id) if incident_id else None
            if incident and run:
                nxt = min(run.timers.items(), key=lambda kv: kv[1]) if run.timers else None
                incident["sim"] = {"prompt": run.prompt, "next_step": nxt[0] if nxt else None,
                                   "next_step_at": iso(nxt[1]) if nxt else None,
                                   "moved_since_fall": run.moved_since_fall, "path": run.path}
            radars, phones = [], []
            for d in hub.devices.values():
                if d.elder_id != elder_id:
                    continue
                if d.kind == "radar":
                    fake = self.radars.get(d.id)
                    seen = hub.radar_seen.get(d.id)
                    radars.append({"id": d.id, "room_name": d.room_name, "online": bool(hub.radar_online.get(d.id)),
                                   "last_seen_at": iso(seen) if seen else None,
                                   "fake": {"sending": fake.sending, "moving": fake.moving} if fake else None})
                else:
                    fake = self.phones.get(d.id)
                    seen = hub.phone_seen.get(d.id)
                    phones.append({
                        "id": d.id, "online": bool(hub.phone_online.get(d.id)), "last_seen_at": iso(seen) if seen else None,
                        "streams": hub.phone_streams.get(d.id, 0), "token": d.secret,
                        "fake": {"connected": fake.connected, "want_connected": fake.want_connected,
                                 "events": list(fake.events)[-25:], "pings": fake.pings,
                                 "prompt": fake.prompt} if fake else None,
                    })
            elders.append({"id": elder_id, "name": e["name"] if e else elder_id, "status": hub.elder_status(elder_id),
                           "last_movement": hub.last_movement_view(elder_id), "radars": radars, "phones": phones,
                           "incident": incident})
        lan = _lan_addresses()
        return {
            "now": iso(hub.now()),
            "speed": hub.speed,
            "timers": {k: getattr(hub.timers, k) for k in ("ask_timeout_s", "ask_reminder_s", "get_up_timeout_s",
                                                           "move_check_still_s", "move_check_moved_s", "radar_offline_s")},
            "caller": hub.caller.kind,
            "call_mode": getattr(hub.caller, "mode", None),
            "drill_mode": self.cfg.drill_mode,
            "target": self.target,
            "public_url": self.cfg.public_url,
            "public_local": f"http://127.0.0.1:{self.cfg.public_port}",
            "public_lan": [f"http://{ip}:{self.cfg.public_port}" for ip in lan],
            "local_url": self.local_base(),
            "phone_page_built": (self.cfg.phone_web_dir / "index.html").exists(),
            "analyst": ({"enabled": self.analyst.enabled, "model": self.analyst.model or None,
                         "last_error": self.analyst.last_error, "last_ms": self.analyst.last_ms,
                         "running_daily": self.analyst.running_daily} if self.analyst else None),
            "conversation": ({"available": bool(hub.conversation and hub.conversation.enabled), "on": hub.agent_mode,
                              "model": hub.conversation.model if hub.conversation else None,
                              "last_error": hub.conversation.last_error if hub.conversation else None,
                              "last_ms": hub.conversation.last_ms if hub.conversation else None}),
            "elders": elders,
            "phone_log": list(hub.phone_log)[-30:],
            "calls": list(self.calls)[-60:],
            "requests": list(self.request_log.items)[-60:],
        }

    # ------------------------------------------------------------ routes

    def _routes(self) -> APIRouter:
        router = APIRouter(prefix="/sim", tags=["simulator"])
        sim = self

        class Toggle(BaseModel):
            on: bool

        class Batch(BaseModel):
            count: int = Field(default=30, ge=1, le=500)
            moving: bool = False

        class Answer(BaseModel):
            text: str = Field(default="", max_length=500)
            confidence: float = Field(default=0.9, ge=0, le=1)

        class Settings(BaseModel):
            speed: str | None = None
            call_mode: str | None = None
            target: str | None = None
            agent_mode: bool | None = None

        class ResolveBody(BaseModel):
            resolution: str
            note: str = ""
            resolved_by: str = ""

        @router.get("/", include_in_schema=False)
        async def page():
            return FileResponse(PAGE, headers={"Cache-Control": "no-store"})

        @router.get("/api/state")
        async def state():
            return sim.snapshot()

        @router.get("/api/events", include_in_schema=False)
        async def events():
            queue: asyncio.Queue = asyncio.Queue()
            sim.subscribers.add(queue)
            return StreamingResponse(sse_events(queue, [("snapshot", sim.snapshot())],
                                                on_close=lambda: sim.subscribers.discard(queue)),
                                     media_type="text/event-stream", headers=SSE_HEADERS)

        @router.post("/api/radar/{device_id}/fall")
        async def radar_fall(device_id: str):
            return await sim.radar_fall(sim.radar(device_id))

        @router.post("/api/radar/{device_id}/duplicate")
        async def radar_duplicate(device_id: str):
            return await sim.radar_duplicate(sim.radar(device_id))

        @router.post("/api/radar/{device_id}/activity")
        async def radar_activity(device_id: str):
            return await sim.radar_activity(sim.radar(device_id))

        @router.post("/api/radar/{device_id}/batch")
        async def radar_batch(device_id: str, body: Batch):
            return await sim.radar_batch(sim.radar(device_id), body.count, body.moving)

        @router.post("/api/radar/{device_id}/bad-key")
        async def radar_bad_key(device_id: str):
            return await sim.radar_bad_key(sim.radar(device_id))

        @router.post("/api/radar/{device_id}/sending")
        async def radar_sending(device_id: str, body: Toggle):
            sim.set_sending(sim.radar(device_id), body.on)
            return {"ok": True}

        @router.post("/api/radar/{device_id}/moving")
        async def radar_moving(device_id: str, body: Toggle):
            r = sim.radar(device_id)
            r.moving = body.on
            sim.save_switches()
            sim.changed()
            if r.sending:  # tell the server now, not in up to 2 s
                return await sim.radar_activity(r)
            return {"ok": True}

        @router.post("/api/phone/{device_id}/connect")
        async def phone_connect(device_id: str, body: Toggle):
            sim.phone_connect(sim.phone(device_id), body.on)
            return {"ok": True}

        @router.post("/api/phone/{device_id}/answer")
        async def phone_answer(device_id: str, body: Answer):
            return await sim.phone_answer(sim.phone(device_id), body.text.strip(), body.confidence)

        @router.post("/api/phone/{device_id}/stale-answer")
        async def phone_stale(device_id: str):
            return await sim.phone_stale_answer(sim.phone(device_id))

        @router.post("/api/phone/{device_id}/heartbeat")
        async def phone_heartbeat(device_id: str):
            return await sim.phone_heartbeat(sim.phone(device_id))

        @router.post("/api/phone/{device_id}/push-token")
        async def phone_push(device_id: str):
            return await sim.phone_push_token(sim.phone(device_id))

        @router.post("/api/phone/{device_id}/bad-token")
        async def phone_bad_token(device_id: str):
            return await sim.phone_heartbeat(sim.phone(device_id), token="wrong-token-123456")

        @router.post("/api/phones/drop")
        async def phones_drop():
            return {"dropped": sim.hub.drop_phone_streams()}

        @router.post("/api/dashboard/open")
        async def dash_open():
            return await sim.send("Dashboard", "GET", "/api/v1/incidents/open", base=sim.local_base())

        @router.post("/api/dashboard/incident/{incident_id}")
        async def dash_incident(incident_id: str):
            return await sim.send("Dashboard", "GET", f"/api/v1/incidents/{incident_id}", base=sim.local_base())

        @router.post("/api/dashboard/resolve/{incident_id}")
        async def dash_resolve(incident_id: str, body: ResolveBody):
            return await sim.send("Dashboard", "POST", f"/api/v1/incidents/{incident_id}/resolve",
                                  body=body.model_dump(), base=sim.local_base())

        @router.post("/api/health")
        async def health():
            return await sim.send("Check", "GET", "/api/v1/health")

        @router.post("/api/settings")
        async def settings(body: Settings):
            if body.speed:
                try:
                    sim.hub.set_speed(body.speed)
                except ValueError as e:
                    raise ApiError(422, "invalid_body", str(e)) from None
            if body.call_mode:
                if not hasattr(sim.hub.caller, "set_mode"):
                    raise ApiError(409, "real_calls", "Twilio is configured: calls are real, not pretended.")
                try:
                    sim.hub.caller.set_mode(body.call_mode)
                except ValueError as e:
                    raise ApiError(422, "invalid_body", str(e)) from None
            if body.agent_mode is not None:
                if body.agent_mode and not (sim.hub.conversation and sim.hub.conversation.enabled):
                    raise ApiError(409, "agent_off", "Set CONVERSATION_AGENT_ENABLED=true, a free model and the key in .env first.")
                sim.hub.agent_mode = body.agent_mode
            if body.target:
                if body.target not in ("local", "tunnel"):
                    raise ApiError(422, "invalid_body", "target must be 'local' or 'tunnel'")
                if body.target == "tunnel" and not sim.cfg.public_url:
                    raise ApiError(409, "no_tunnel", "Set PUBLIC_URL in .env to the tunnel URL first.")
                sim.target = body.target
            sim.changed()
            return {"ok": True}

        @router.post("/api/clear-log")
        async def clear_log():
            sim.calls.clear()
            sim.request_log.items.clear()
            sim.hub.phone_log.clear()
            sim.changed()
            return {"ok": True}

        return router


def _mask(secret: str | None) -> str:
    if not secret:
        return "(none)"
    return secret[:4] + "…" if len(secret) > 6 else "…"


def _lan_addresses() -> list[str]:
    import socket

    found: list[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith(("127.", "169.254.")) and ip not in found:
                found.append(ip)
    except OSError:
        pass
    return found
