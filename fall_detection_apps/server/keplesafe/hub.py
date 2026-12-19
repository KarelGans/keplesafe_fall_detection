"""The hub: one state machine per incident (docs/REQUIREMENTS.md §5).

Inputs: fall events and activity from the radar PC, answers from the phone, staff resolving an
incident, and the clock (tick). Outputs: what the phone says and asks (prompt, say, state, alarm,
clear), calls, the incident timeline in SQLite, and live events for the dashboard.

    asking      -- "help" / no clear answer in 60 s ----> escalated
    asking      -- "I fell but I'm OK" ------------------> get_up
    asking      -- "I'm OK" -----------------------------> move_check
    get_up      -- "yes" --------------------------------> move_check, then the family is told
    get_up      -- "no" / "help" / silence --------------> escalated
    move_check  -- the radar sees movement --------------> closed
    move_check  -- no movement --------------------------> asking (the 2nd time: family-only call, flagged)
    asking, get_up, move_check -- the radar goes quiet --> escalated
    any open state -- staff resolve ---------------------> resolved

With FAMILY_CALLS=false (the demo, decided 18 Dec) nobody in the family is called: escalating calls only the
hospital line, and where the family would be called the incident closes instead, flagged for the staff
(fell_not_hurt, ok_without_movement). Its outcome stays family_only: a fall handled without the hospital.

Rules decide. Nothing here waits for an agent or the dashboard (HUB-5). Every timed step is saved
with its incident (incidents.hub_json), so an incident resumes after a restart (HUB-4).

Everything runs on the server's one event loop: no locks are needed, and no method may await."""
from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import deque
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Callable

from . import messages as msg
from .calls import PretendCaller
from .clock import Clock, iso, iso_minute, parse
from .config import FAST_TIMERS, Config, Timers
from .db import dumps, loads, transaction
from .conversation import check_certainty
from .parser import classify
from .seed import Seed

log = logging.getLogger("keplesafe")

OPEN_STATES = ("asking", "get_up", "move_check", "escalated")
ASK_STATES = ("asking", "get_up")
CHECK_STATES = ("asking", "get_up", "move_check")
FINAL_CALL = ("completed", "busy", "no-answer", "failed", "canceled")
CLOCK_SKEW_S = 10  # radar PC clock vs server clock, when deciding if movement is new


def _td(seconds: float) -> timedelta:
    return timedelta(seconds=seconds)


@dataclass
class Device:
    id: str
    kind: str  # radar or phone
    elder_id: str
    room_id: str | None
    room_name: str | None
    secret_hash: str
    secret: str | None = None  # plain text, for live devices only (the simulator signs in with it)


@dataclass
class Run:
    """The hub's working state for one open incident."""

    incident_id: str
    elder_id: str
    room_id: str
    room_name: str
    fall_at: datetime
    state: str
    state_since: datetime
    path: str = "ok"  # "fell_ok" once they said they fell
    moved_since_fall: bool = False
    timers: dict[str, datetime] = field(default_factory=dict)  # name -> when it fires
    prompt: dict | None = None  # the question the phone is answering
    prompt_seq: int = 0
    help_connected_said: bool = False
    escalation_reason: str | None = None
    move_check_failures: int = 0
    mode: str = "rules"  # or "agent": the conversation agent talks and decides
    history: list[dict] = field(default_factory=list)  # [{"role": "phone"|"elder", "text"}]
    turn: int = 0
    agent: dict | None = None  # the agent's latest view: assessment, severity, pain, can_get_up
    # After the agent called for help it stays with the elder (decided 11 Dec): it checks in, keeps quiet
    # while the family is on the line, and notes what it learns in the timeline.
    companion: bool = False
    companion_turns: int = 0
    companion_silent: int = 0  # unanswered questions in a row
    companion_failures: int = 0
    notes: list[str] = field(default_factory=list)  # what the agent learned, for the staff
    helped_at: datetime | None = None  # when help was called
    talking: dict | None = None  # the family is on the line: {"call_id", "who", "since"}
    talked: list[dict] = field(default_factory=list)  # finished family calls: {"call_id", "seconds"}
    news: list[str] = field(default_factory=list)  # to tell the agent on its next turn

    def to_json(self) -> str:
        return dumps({
            "mode": self.mode,
            "history": self.history,
            "turn": self.turn,
            "agent": self.agent,
            "companion": self.companion,
            "companion_turns": self.companion_turns,
            "notes": self.notes,
            "helped_at": iso(self.helped_at) if self.helped_at else None,
            "path": self.path,
            "moved_since_fall": self.moved_since_fall,
            "timers": {k: iso(v) for k, v in self.timers.items()},
            "prompt": self.prompt,
            "prompt_seq": self.prompt_seq,
            "help_connected_said": self.help_connected_said,
            "escalation_reason": self.escalation_reason,
            "state_since": iso(self.state_since),
        })


class Hub:
    def __init__(self, conn, cfg: Config, seed: Seed, clock: Clock | None = None, caller=None):
        self.conn = conn
        self.cfg = cfg
        self.seed = seed
        self.clock = clock or Clock()
        self.base_timers: Timers = seed.timers
        self.speed = "real"
        self.caller = caller or PretendCaller()
        self.caller.attach(self)
        self.started_at = self.clock.now()

        self.devices: dict[str, Device] = {}
        self.by_hash: dict[str, Device] = {}
        self.radar_seen: dict[str, datetime] = {}
        self.radar_online: dict[str, bool] = {}
        self.phone_seen: dict[str, datetime] = {}
        self.phone_online: dict[str, bool] = {}
        self.last_movement: dict[str, tuple[str | None, datetime]] = {}  # elder_id -> (room_name, at)

        self.runs: dict[str, Run] = {}  # open incidents
        self.active_calls: dict[int, dict] = {}  # calls still in progress
        self.retries: list[dict] = []  # call attempts waiting for their backoff
        self.pending_clears: list[tuple[datetime, str, str]] = []  # (when, elder_id, incident_id)

        self.phone_queues: dict[str, set[asyncio.Queue]] = {}  # elder_id -> open phone streams
        self.phone_streams: dict[str, int] = {}  # phone device_id -> open streams
        self.dashboard_queues: set[asyncio.Queue] = set()
        self.phone_log: deque[dict] = deque(maxlen=80)  # what the phones were sent (simulator page)
        self.listeners: list[Callable[[], None]] = []
        self.on_resolved: list[Callable[[str], None]] = []  # elder_id; the analyst agent looks again
        self.conversation = None  # ConversationAgent, set by build()
        self.chat = None  # ChatAgent, the dashboard's data assistant, set by build()
        self.voice = None  # Voice (Kokoro), set by build(): prepares what the phone is about to say
        self.agent_mode = cfg.conversation_configured  # the simulator can switch it for new incidents
        self._tasks: set = set()
        self._last_retention: datetime | None = None
        self._load_devices()

    # ------------------------------------------------------------------ basics

    @property
    def timers(self) -> Timers:
        return replace(self.base_timers, **FAST_TIMERS) if self.speed == "fast" else self.base_timers

    def now(self) -> datetime:
        return self.clock.now()

    @property
    def family(self) -> bool:
        """False: nobody in the family is called (FAMILY_CALLS=false, the demo)."""
        return self.cfg.family_calls

    def set_speed(self, speed: str) -> None:
        if speed not in ("real", "fast"):
            raise ValueError("speed must be 'real' or 'fast'")
        self.speed = speed
        self._changed()

    def source_of(self, elder_id: str) -> str:
        return "live" if elder_id in self.seed.live_elder_ids else "simulated"

    def _load_devices(self) -> None:
        rows = self.conn.execute(
            "SELECT d.*, r.room_name FROM devices d LEFT JOIN rooms r ON r.id = d.room_id"
        ).fetchall()
        recent = _td(300)  # seen in the 5 minutes before this start: give it time to report again
        for row in rows:
            seed_dev = self.seed.devices.get(row["id"])
            dev = Device(row["id"], row["kind"], row["elder_id"], row["room_id"], row["room_name"], row["secret_hash"],
                         seed_dev.secret if seed_dev else None)
            self.devices[dev.id] = dev
            self.by_hash[dev.secret_hash] = dev
            seen = parse(row["last_seen_at"]) if row["last_seen_at"] else None
            seen_map, online_map = (self.radar_seen, self.radar_online) if dev.kind == "radar" else (self.phone_seen, self.phone_online)
            if seen is not None and self.started_at - seen <= recent:
                seen_map[dev.id] = self.started_at
                online_map[dev.id] = True
            else:
                if seen is not None:
                    seen_map[dev.id] = seen
                online_map[dev.id] = False
            if dev.kind == "radar":
                last = self.conn.execute(
                    "SELECT MAX(at) FROM activity_samples WHERE device_id = ? AND moving = 1", (dev.id,)
                ).fetchone()[0]
                if last and (dev.elder_id not in self.last_movement or parse(last) > self.last_movement[dev.elder_id][1]):
                    self.last_movement[dev.elder_id] = (dev.room_name, parse(last))

    def device_for_secret(self, secret_hash: str) -> Device | None:
        return self.by_hash.get(secret_hash)

    # ------------------------------------------------------------------ start and resume (HUB-4)

    def start(self) -> None:
        rows = self.conn.execute(
            """SELECT i.*, r.room_name, (SELECT MIN(at) FROM fall_events f WHERE f.incident_id = i.id) AS fall_at
               FROM incidents i JOIN rooms r ON r.id = i.room_id
               WHERE i.state IN ('asking', 'get_up', 'move_check', 'escalated')"""
        ).fetchall()
        for row in rows:
            if row["elder_id"] not in self.seed.live_elder_ids:
                continue  # the hub runs live elders only; simulated incidents are history
            run = self._run_from_row(row)
            if run.companion:
                run.timers, run.prompt = {"companion": self.now() + _td(3)}, None  # check in again soon
            elif run.mode == "agent" and run.state in ASK_STATES and not run.timers:
                run.timers = {"reply_wait": self.now()}  # an answer was being judged: the agent takes the next turn
            elif run.state in CHECK_STATES and not run.timers:
                run.timers = {"timeout": self.now()}  # nothing saved: time it out now (fail-safe)
            self.runs[run.incident_id] = run
            self._log(run.incident_id, "state", "The server restarted; this incident continues",
                      {"from": run.state, "to": run.state, "reason": "restart"})
            log.warning("Resumed %s in state %s", run.incident_id, run.state)
        self._resume_calls()

    _RUN_SQL = """SELECT i.*, r.room_name, (SELECT MIN(at) FROM fall_events f WHERE f.incident_id = i.id) AS fall_at
                  FROM incidents i JOIN rooms r ON r.id = i.room_id"""

    def _run_from_row(self, row) -> Run:
        """The hub's working state for an incident, rebuilt from its database row (_RUN_SQL)."""
        data = loads(row["hub_json"], {}) or {}
        opened = parse(row["opened_at"])
        return Run(
            incident_id=row["id"], elder_id=row["elder_id"], room_id=row["room_id"], room_name=row["room_name"],
            fall_at=parse(row["fall_at"]) if row["fall_at"] else opened, state=row["state"],
            state_since=parse(data["state_since"]) if data.get("state_since") else opened,
            path=data.get("path", "ok"), moved_since_fall=bool(data.get("moved_since_fall")),
            timers={k: parse(v) for k, v in (data.get("timers") or {}).items()},
            prompt=data.get("prompt"), prompt_seq=int(data.get("prompt_seq", 0)),
            help_connected_said=bool(data.get("help_connected_said")),
            escalation_reason=data.get("escalation_reason"), move_check_failures=row["move_check_failures"],
            mode=data.get("mode", "rules"), history=data.get("history") or [], turn=int(data.get("turn", 0)),
            agent=data.get("agent"), companion=bool(data.get("companion")),
            companion_turns=int(data.get("companion_turns", 0)), notes=data.get("notes") or [],
            helped_at=parse(data["helped_at"]) if data.get("helped_at") else None,
        )

    def _resume_calls(self) -> None:
        rows = self.conn.execute(
            """SELECT c.*, i.state AS incident_state, i.elder_id FROM calls c JOIN incidents i ON i.id = c.incident_id
               ORDER BY c.id"""
        ).fetchall()
        latest: dict[tuple, dict] = {}
        for row in rows:
            latest[(row["incident_id"], row["contact_id"], row["purpose"])] = dict(row)
        for (incident_id, contact_id, purpose), call in latest.items():
            if call["incident_state"] == "resolved":
                continue
            contact = self.conn.execute("SELECT * FROM contacts WHERE id = ?", (contact_id,)).fetchone()
            if contact is None:
                continue
            run = self.runs.get(incident_id)
            bridge = bool(run and run.companion and contact["role"] == "family")
            message = self._call_message(incident_id, "bridge" if bridge else purpose, run)
            if call["status"] not in FINAL_CALL:
                self.active_calls[call["id"]] = {"incident_id": incident_id, "contact": dict(contact), "purpose": purpose,
                                                 "attempt": call["attempt"], "message": message, "connected_logged": False,
                                                 "bridge": bridge}
                self.caller.resume(call["id"], contact["phone"], message, call["twilio_sid"], bridge=bridge)
            elif call["answered_at"] is None and call["status"] != "completed" and call["attempt"] < self.timers.call_attempts:
                self.retries.append({"due": self.now(), "incident_id": incident_id, "contact": dict(contact),
                                     "purpose": purpose, "attempt": call["attempt"] + 1, "message": message,
                                     "bridge": bridge})
        for run in list(self.runs.values()):
            if run.state == "escalated":
                self._check_nobody_reached(run.incident_id)

    # ------------------------------------------------------------------ the clock

    def tick(self) -> None:
        now = self.now()
        for run in list(self.runs.values()):
            while run.incident_id in self.runs and run.timers:
                name, due = min(run.timers.items(), key=lambda kv: kv[1])
                if due > now:
                    break
                del run.timers[name]
                self._fire(run, name)
        self.caller.tick(now)
        for retry in [r for r in self.retries if r["due"] <= now]:
            self.retries.remove(retry)
            self._place_call(retry["incident_id"], retry["contact"], retry["purpose"], retry["attempt"], retry["message"],
                             bridge=retry.get("bridge", False))
        self._check_devices(now)
        for item in [c for c in self.pending_clears if c[0] <= now]:
            self.pending_clears.remove(item)
            _, elder_id, incident_id = item
            if self.open_run(elder_id) is None:  # a newer incident keeps the phone busy
                self.to_phone(elder_id, "clear", {"incident_id": incident_id})
        if self._last_retention is None or now - self._last_retention >= _td(3600):
            self._last_retention = now
            self.conn.execute("DELETE FROM activity_samples WHERE at < ?", (iso(now - timedelta(days=7)),))

    async def run_forever(self, every_s: float = 0.25) -> None:
        while True:
            try:
                self.tick()
            except Exception:  # noqa: BLE001  never let one bad step stop the clock
                log.exception("The hub's clock step failed")
            await asyncio.sleep(every_s)

    def _fire(self, run: Run, name: str) -> None:
        t = self.timers
        if run.companion:
            if name == "companion":
                self._companion_check_in(run)
            elif name == "reply_wait":
                self._log(run.incident_id, "answer", "(no recording arrived from the phone)", {"reason": "no_reply"})
                self._agent_answer(run, {"note": "No answer arrived from the phone: silence, or the phone is off."},
                                   filler=False)
            elif name == "agent_wait":
                self._companion_failed(run, "the conversation agent took too long")
            self._changed()
            return
        if run.mode == "agent" and name == "reply_wait":
            self._log(run.incident_id, "answer", "(no recording arrived from the phone)", {"reason": "no_reply"})
            self._agent_answer(run, {"note": "No recording arrived from the phone: it may be off or disconnected, "
                                              "or nobody answered."}, filler=False)
            self._changed()
            return
        if run.mode == "agent" and name == "agent_wait":
            self._agent_failed(run, "the conversation agent took too long")
            self._changed()
            return
        if run.state == "asking" and name == "reminder":
            self._log(run.incident_id, "decision", "No clear answer yet: asking again",
                      {"from": "asking", "to": "asking", "reason": "reminder"})
            self._prompt(run, msg.SAY["ask_again"], self._seconds_to_next_timer(run))
            self._save(run)
        elif run.state == "asking" and name == "timeout":
            self._escalate(run, msg.reason_no_answer(t.ask_timeout_s))
        elif run.state == "get_up" and name == "timeout":
            self._escalate(run, msg.reason_no_answer(t.get_up_timeout_s))
        elif run.state == "move_check" and name == "timeout":
            self._move_check_failed(run)
        if run.incident_id in self.runs and run.state != "escalated":
            self._emit_incident(run, "updated")
        self._changed()

    # ------------------------------------------------------------------ the radar PC (API.md §2)

    def fall(self, device: Device, event_id: str, at: datetime) -> dict:
        existing = self.conn.execute("SELECT incident_id FROM fall_events WHERE event_id = ?", (event_id,)).fetchone()
        if existing:
            return {"accepted": True, "duplicate": True, "incident_id": existing["incident_id"]}
        room = msg.room_words(device.room_name)
        run = self.open_run(device.elder_id)
        if run is not None:  # HUB-3: it joins the open incident
            with transaction(self.conn):
                self.conn.execute("INSERT INTO fall_events (event_id, device_id, incident_id, at) VALUES (?, ?, ?, ?)",
                                  (event_id, device.id, run.incident_id, iso(at)))
                self._log(run.incident_id, "detection", f"Another fall detected in the {room}; it joins this incident",
                          {"event_id": event_id, "device_id": device.id, "at": iso(at)})
                if run.mode == "rules" and run.state == "move_check":
                    self._log(run.incident_id, "decision", "Another fall while waiting for movement: asking again",
                              {"from": "move_check", "to": "asking", "reason": "fell_again"})
                    self._enter_asking(run, msg.SAY["ask_fell_again"])
                elif run.companion:  # the agent asks about it at once, or after the family call
                    run.news.append(f"The radar detected another fall in the {room} just now: ask about it.")
                    if not run.talking and run.prompt is None and "agent_wait" not in run.timers:
                        run.timers["companion"] = self.now()
                elif run.state == "escalated" and "nobody_reached" not in self._flags(run.incident_id):
                    self._say(run, msg.SAY["fell_again_help_coming"])  # never silent: help is already coming
            self._emit_incident(run, "updated")
            self._changed()
            return {"accepted": True, "duplicate": False, "incident_id": run.incident_id}

        now = self.now()
        incident_id = self._new_incident_id()
        run = Run(incident_id, device.elder_id, device.room_id or "", device.room_name or "", fall_at=at,
                  state="asking", state_since=now)
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO incidents (id, elder_id, room_id, state, outcome, opened_at) VALUES (?, ?, ?, 'asking', 'open', ?)",
                (incident_id, device.elder_id, device.room_id, iso(now)),
            )
            self.conn.execute("INSERT INTO fall_events (event_id, device_id, incident_id, at) VALUES (?, ?, ?, ?)",
                              (event_id, device.id, incident_id, iso(at)))
            self._log(incident_id, "detection", f"Fall detected in the {room}",
                      {"event_id": event_id, "device_id": device.id, "at": iso(at)})
            self.runs[incident_id] = run
            if self.agent_mode and self.conversation is not None and self.conversation.enabled:
                run.mode = "agent"
                self._agent_ask(run, msg.SAY["agent_first"])
            else:
                self._enter_asking(run, msg.SAY["ask_first"])
        self._emit_incident(run, "started")
        self._emit_elder(run.elder_id)
        self._changed()
        return {"accepted": True, "duplicate": False, "incident_id": incident_id}

    def activity(self, device: Device, samples: list[tuple[datetime, bool]]) -> int:
        now = self.now()
        with transaction(self.conn):
            for at, moving in samples:
                self.conn.execute("INSERT OR REPLACE INTO activity_samples (device_id, at, moving) VALUES (?, ?, ?)",
                                  (device.id, iso(at), int(moving)))
                self.conn.execute(
                    """INSERT INTO activity_minutes (room_id, minute_start, elder_id, moving) VALUES (?, ?, ?, ?)
                       ON CONFLICT (room_id, minute_start) DO UPDATE SET moving = MAX(moving, excluded.moving)""",
                    (device.room_id, iso_minute(at), device.elder_id, int(moving)),
                )
            self.conn.execute("UPDATE devices SET last_seen_at = ? WHERE id = ?", (iso(now), device.id))
        self.radar_seen[device.id] = now
        if not self.radar_online.get(device.id):
            self.radar_online[device.id] = True
            self._emit("device", {"device_id": device.id, "online": True})
            self._emit_elder(device.elder_id)
        moving_at = sorted(at for at, moving in samples if moving)
        if moving_at:
            previous = self.last_movement.get(device.elder_id)
            if previous is None or moving_at[-1] >= previous[1]:
                self.last_movement[device.elder_id] = (device.room_name, moving_at[-1])
                if previous is None or previous[0] != device.room_name or iso_minute(previous[1]) != iso_minute(moving_at[-1]):
                    self._emit_elder(device.elder_id)  # at most once a minute per room
            self._movement(device, moving_at)
        self._changed()
        return len(samples)

    def _movement(self, device: Device, moving_at: list[datetime]) -> None:
        run = self.open_run(device.elder_id)
        if run is None:
            return
        after_fall = [at for at in moving_at if at >= run.fall_at + _td(self.timers.settle_s)]
        if not after_fall:
            return
        if not run.moved_since_fall:
            run.moved_since_fall = True
            self._log(run.incident_id, "detection", f"The radar saw movement in the {msg.room_words(device.room_name)}",
                      {"device_id": device.id, "at": iso(after_fall[0])})
            self._save(run)
        if run.state == "move_check" and any(at >= run.state_since - _td(CLOCK_SKEW_S) for at in after_fall):
            self._close_moved(run)

    # ------------------------------------------------------------------ the phone (API.md §3)

    def answer(self, phone: Device, incident_id: str, prompt_id: str, text: str, confidence: float | None,
               alternatives: list[str], source: str) -> tuple[int, dict]:
        run = self.runs.get(incident_id)
        if run is None or run.elder_id != phone.elder_id:
            row = self.conn.execute("SELECT elder_id FROM incidents WHERE id = ?", (incident_id,)).fetchone()
            if row is None or row["elder_id"] != phone.elder_id:
                return 404, {"error": {"code": "not_found", "message": "No such incident for this phone."}}
            return 409, {"error": {"code": "not_open", "message": "This incident is no longer open."}}
        if (run.state not in ASK_STATES and not run.companion) or run.prompt is None or prompt_id != run.prompt["prompt_id"]:
            return 409, {"error": {"code": "stale_prompt", "message": "That question is no longer current."}}

        said = (text or "").strip()
        cls = classify(said, run.state if run.state in ASK_STATES else "asking", confidence, self.cfg.min_answer_confidence)
        self._log(run.incident_id, "answer", f'"{said}"' if said else "(nothing heard)", {
            "prompt_id": prompt_id, "text": said, "class": cls, "confidence": confidence, "source": source,
            "alternatives": alternatives[:5],
        })
        if run.mode == "agent":  # the conversation agent decides, not the keywords
            self._agent_answer(run, {"text": said})
            self._changed()
            return 200, {"class": cls, "next_state": run.state}
        if run.state == "asking":
            if cls == "help":
                self._escalate(run, msg.REASON_HELP)
            elif cls == "fell_ok":
                self._enter_get_up(run)
            elif cls == "ok":
                self._enter_move_check(run, got_up=False)
            elif said:
                self._prompt(run, msg.SAY["ask_sorry"], self._seconds_to_next_timer(run))
        else:  # get_up
            if cls == "help":
                self._escalate(run, msg.REASON_HELP)
            elif cls == "no":
                self._escalate(run, msg.REASON_CANT_GET_UP)
            elif cls == "yes":
                self._enter_move_check(run, got_up=True)
            elif said:
                self._prompt(run, msg.SAY["get_up_sorry"], self._seconds_to_next_timer(run))
        if run.incident_id in self.runs:
            self._save(run)
        if run.state != "escalated":  # _escalate sends its own "escalated" event
            self._emit_incident(run, "updated")
        self._changed()
        return 200, {"class": cls, "next_state": run.state}

    def heartbeat(self, phone: Device) -> None:
        now = self.now()
        self.conn.execute("UPDATE devices SET last_seen_at = ? WHERE id = ?", (iso(now), phone.id))
        self.phone_seen[phone.id] = now
        if not self.phone_online.get(phone.id):
            self.phone_online[phone.id] = True
            self._emit("device", {"device_id": phone.id, "online": True})
        self._changed()

    def set_push_token(self, phone: Device, token: str) -> None:
        self.conn.execute("UPDATE devices SET push_token = ? WHERE id = ?", (token, phone.id))
        self._changed()

    def connect_phone(self, phone: Device) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue()
        self.phone_queues.setdefault(phone.elder_id, set()).add(queue)
        self.phone_streams[phone.id] = self.phone_streams.get(phone.id, 0) + 1
        log.info("Phone %s connected (%d stream(s) open)", phone.id, self.phone_streams[phone.id])
        self._changed()
        return queue

    def disconnect_phone(self, phone: Device, queue: asyncio.Queue) -> None:
        self.phone_queues.get(phone.elder_id, set()).discard(queue)
        self.phone_streams[phone.id] = max(0, self.phone_streams.get(phone.id, 1) - 1)
        log.info("Phone %s stream closed (%d open)", phone.id, self.phone_streams[phone.id])
        self._changed()

    def drop_phone_streams(self, elder_id: str | None = None) -> int:
        """Ends the phone streams, like a Wi-Fi drop. The app must reconnect by itself (APP-2)."""
        count = 0
        for eid, queues in self.phone_queues.items():
            if elder_id is None or eid == elder_id:
                for queue in list(queues):
                    queue.put_nowait(None)
                    count += 1
        return count

    def catch_up(self, elder_id: str) -> list[tuple[str, dict]]:
        """What a phone that (re)connects needs to know (API.md §3.1)."""
        run = self.open_run(elder_id)
        if run is None:
            return []
        events: list[tuple[str, dict]] = [("state", self._state_payload(run))]
        if run.state in ASK_STATES and run.prompt:
            if run.prompt.get("answer_with"):  # a recording: the same length as before
                events.append(("prompt", dict(run.prompt)))
            else:
                events.append(("prompt", {**run.prompt, "listen_s": max(1, round(self._seconds_to_next_timer(run)))}))
        if run.companion and run.prompt and run.state not in ASK_STATES:
            events.append(("prompt", dict(run.prompt)))
        if run.talking:
            events.append(("talk", self._talk_payload(run, "talking")))
        if "nobody_reached" in self._flags(run.incident_id):
            events.append(("alarm", {"incident_id": run.incident_id, "reason": "nobody_reached"}))
        return events

    # ------------------------------------------------------------------ staff (API.md §4.8)

    def resolve(self, incident_id: str, resolution: str, note: str, resolved_by: str) -> int:
        """200, 404 or 409."""
        row = self.conn.execute("SELECT elder_id, state FROM incidents WHERE id = ?", (incident_id,)).fetchone()
        if row is None:
            return 404
        if row["state"] == "closed":
            return self._label_closed(incident_id, row["elder_id"], resolution, note, resolved_by)
        if row["state"] not in OPEN_STATES:
            return 409
        now = self.now()
        words = {"real_fall": "real fall", "not_a_fall": "not a fall", "unknown": "unknown"}[resolution]
        with transaction(self.conn):
            self.conn.execute(
                """UPDATE incidents SET state = 'resolved', closed_at = ?, deadline_at = NULL, current_prompt_id = NULL,
                     resolution = ?, resolution_note = ?, resolved_by = ? WHERE id = ?""",
                (iso(now), resolution, note or None, resolved_by, incident_id),
            )
            self._log(incident_id, "resolve", f"Resolved by {resolved_by}: {words}" + (f". {note}" if note else ""),
                      {"resolution": resolution, "note": note, "by": resolved_by})
        self.retries = [r for r in self.retries if r["incident_id"] != incident_id]
        if resolution == "not_a_fall":
            self._recordings_gone(incident_id)
        run = self.runs.pop(incident_id, None)
        if run is not None:
            run.state, run.timers, run.prompt = "resolved", {}, None
            self._save(run)
        elder_id = row["elder_id"]
        self.to_phone(elder_id, "state", {"incident_id": incident_id, "state": "resolved", "label": msg.LABEL["resolved"]})
        self.to_phone(elder_id, "clear", {"incident_id": incident_id})
        self._emit("incident", {"id": incident_id, "elder_id": elder_id, "state": "resolved", "change": "resolved"})
        self._emit_elder(elder_id)
        for hook in list(self.on_resolved):
            try:
                hook(elder_id)
            except Exception:  # noqa: BLE001  a helper's failure never affects the incident
                log.exception("An after-resolve step failed")
        self._changed()
        return 200

    def _recordings_gone(self, incident_id: str) -> None:
        n = self._delete_recordings(incident_id)
        if n:
            self._log(incident_id, "resolve", f"{n} recording{'s' if n != 1 else ''} deleted: not a fall",
                      {"recordings_deleted": n})

    def _label_closed(self, incident_id: str, elder_id: str, resolution: str, note: str, by: str) -> int:
        """An incident the system closed by itself (OK, or family only): staff label what really happened.
        It stays closed; "not a fall" deletes its recordings."""
        words = {"real_fall": "real fall", "not_a_fall": "not a fall", "unknown": "unknown"}[resolution]
        with transaction(self.conn):
            self.conn.execute("UPDATE incidents SET resolution = ?, resolution_note = ?, resolved_by = ? WHERE id = ?",
                              (resolution, note or None, by, incident_id))
            self._log(incident_id, "resolve", f"Labeled by {by}: {words}" + (f". {note}" if note else ""),
                      {"resolution": resolution, "note": note, "by": by})
        if resolution == "not_a_fall":
            self._recordings_gone(incident_id)
        run = self.runs.pop(incident_id, None)  # the agent was still keeping them company
        if run is not None:
            run.companion, run.timers, run.prompt = False, {}, None
            self._save(run)
            self.to_phone(elder_id, "clear", {"incident_id": incident_id})
        self._emit("incident", {"id": incident_id, "elder_id": elder_id, "state": "closed", "change": "updated"})
        self._emit_elder(elder_id)
        self._changed()
        return 200

    def escalate_by_staff(self, incident_id: str, by: str, note: str) -> tuple[int, str]:
        """Staff listened to the recordings and call for help now (decided 11 Dec). Works on an incident that
        is still asking, or one the system closed by itself (it opens again). (status, message)"""
        row = self.conn.execute(self._RUN_SQL + " WHERE i.id = ?", (incident_id,)).fetchone()
        if row is None:
            return 404, f"No incident {incident_id}."
        if row["state"] in ("escalated", "resolved"):
            return 409, "It has already escalated, or been resolved."
        if row["elder_id"] not in self.seed.live_elder_ids:
            return 409, "Simulated incidents are history; they can't be escalated."
        reason = f"The care team ({by}) called for help" + (f": {note}" if note else "")
        sentence = msg.say("staff_escalate", self.family)
        run = self.runs.get(incident_id)
        if run is None:  # closed by itself: it opens again
            other = self.open_run(row["elder_id"])
            if other is not None:
                return 409, f"{other.incident_id} is open for this elder; escalate that one."
            run = self._run_from_row(row)
            run.timers, run.prompt, run.companion = {}, None, False
            self.runs[incident_id] = run
            self.conn.execute("UPDATE incidents SET closed_at = NULL WHERE id = ?", (incident_id,))
            self._log(incident_id, "state", f"Opened again by {by}", {"from": "closed", "to": "escalated", "reason": "staff"})
        agent = run.mode == "agent" and self.conversation is not None
        if run.state == "closed" and run.companion:  # the agent is keeping a family-only incident company
            self._companion_escalate(run, reason, sentence)
        else:
            self._escalate(run, reason, sentence=sentence, bridge_family=agent)
            if agent:
                self._start_companion(run)
        self._changed()
        return 200, "escalated"

    # ------------------------------------------------------------------ states

    def _enter_asking(self, run: Run, sentence: str) -> None:
        now, t = self.now(), self.timers
        self._set_state(run, "asking", deadline=now + _td(t.ask_timeout_s))
        run.timers = {"reminder": now + _td(t.ask_reminder_s), "timeout": now + _td(t.ask_timeout_s)}
        self._send_state(run)
        self._prompt(run, sentence, t.ask_reminder_s)
        self._save(run)

    def _enter_get_up(self, run: Run) -> None:
        now, t = self.now(), self.timers
        before = run.state
        run.path = "fell_ok"
        self._log(run.incident_id, "decision", "They fell but say they are OK: asking whether they can get up",
                  {"from": before, "to": "get_up", "reason": "fell_ok"})
        self._set_state(run, "get_up", deadline=now + _td(t.get_up_timeout_s))
        run.timers = {"timeout": now + _td(t.get_up_timeout_s)}
        self._send_state(run)
        self._prompt(run, msg.SAY["get_up"], t.get_up_timeout_s)
        self._save(run)

    def _enter_move_check(self, run: Run, got_up: bool) -> None:
        now, t = self.now(), self.timers
        before = run.state
        # D3: after "I can get up", movement must come within 1 min. D4: after "I'm OK", 1 min if the
        # radar has seen no movement since the fall, otherwise 5 min.
        window = t.move_check_still_s if (got_up or not run.moved_since_fall) else t.move_check_moved_s
        why = "They say they can get up" if got_up else "They say they are OK"
        seen = "the radar saw movement since the fall" if run.moved_since_fall else "the radar has seen no movement since the fall"
        self._log(run.incident_id, "decision", f"{why}: waiting up to {msg.short_duration(window)} for movement ({seen})",
                  {"from": before, "to": "move_check", "reason": "got_up" if got_up else "ok"})
        self._set_state(run, "move_check", deadline=now + _td(window))
        run.timers = {"timeout": now + _td(window)}
        self._send_state(run)
        self._say(run, msg.SAY["move_check"])
        self._save(run)

    def _move_check_failed(self, run: Run) -> None:
        run.move_check_failures += 1
        self.conn.execute("UPDATE incidents SET move_check_failures = ? WHERE id = ?",
                          (min(run.move_check_failures, 2), run.incident_id))
        if run.move_check_failures >= self.timers.move_check_failures_for_family:
            if self.family:
                self._family_only_no_movement(run)
            else:
                run.path = "no_movement"
                self._add_flag(run.incident_id, "ok_without_movement")
                self._close_without_calls(
                    run, f"No movement after {run.move_check_failures} \"I'm OK\" answers: closed without a call, "
                         "flagged for the care team to check on them", "ok_without_movement", msg.say("family_only", False))
        else:
            self._log(run.incident_id, "decision", "No movement seen: asking again",
                      {"from": "move_check", "to": "asking", "reason": "no_movement"})
            self._enter_asking(run, msg.SAY["ask_no_movement"])

    def _escalate(self, run: Run, reason: str, sentence: str | None = None, bridge_family: bool = False) -> None:
        before = run.state
        run.escalation_reason = reason
        self._log(run.incident_id, "decision", f"Escalated: {msg.lower_first(reason)}",
                  {"from": before, "to": "escalated", "reason": reason})
        self._set_state(run, "escalated", outcome="escalated")
        run.timers = {}
        self._send_state(run)
        self._say(run, sentence or msg.say("escalate", self.family))
        self._save(run)
        self._start_calls(run.incident_id, run.elder_id, ("hospital", "family"), "escalation",
                          self._call_message(run.incident_id, "escalation", run), bridge_family=bridge_family)
        self._emit_incident(run, "escalated")
        self._emit_elder(run.elder_id)

    def _close_moved(self, run: Run) -> None:
        before = run.state
        if run.path == "fell_ok" and not self.family:
            self._add_flag(run.incident_id, "fell_not_hurt")
            self._close_without_calls(
                run, "Movement seen after they said they can get up: closed without a call, flagged for the care team",
                "got_up", msg.say("family_only", False))
            return
        if run.path == "fell_ok":
            self._log(run.incident_id, "decision", "Movement seen after they said they can get up: closed, and the family is called",
                      {"from": before, "to": "closed", "reason": "got_up"})
            self._set_state(run, "closed", outcome="family_only", closed=True)
            self._send_state(run, label=msg.LABEL["family_only"])
            self._say(run, msg.SAY["family_only"])
            self._finish(run, self.timers.clear_after_s * 2)
            self._start_calls(run.incident_id, run.elder_id, ("family",), "family_only",
                              self._call_message(run.incident_id, "family_only", run))
        else:
            self._log(run.incident_id, "decision", "Movement seen after \"I'm OK\": closed as not a fall",
                      {"from": before, "to": "closed", "reason": "moved"})
            self._set_state(run, "closed", outcome="closed_ok", closed=True)
            self._send_state(run)
            self._say(run, msg.SAY["closed_ok"])
            self._finish(run, self.timers.clear_after_s)
        self._emit_incident(run, "updated")
        self._emit_elder(run.elder_id)

    def _family_only_no_movement(self, run: Run) -> None:
        self._add_flag(run.incident_id, "ok_without_movement")
        self._log(run.incident_id, "decision",
                  f"No movement after {run.move_check_failures} \"I'm OK\" answers: calling the family only (flagged)",
                  {"from": "move_check", "to": "closed", "reason": "ok_without_movement"})
        run.path = "no_movement"
        self._set_state(run, "closed", outcome="family_only", closed=True)
        self._send_state(run, label=msg.LABEL["family_only"])
        self._say(run, msg.SAY["family_only"])
        self._finish(run, self.timers.clear_after_s * 2)
        self._start_calls(run.incident_id, run.elder_id, ("family",), "family_only",
                          self._call_message(run.incident_id, "family_only", run))
        self._emit_incident(run, "updated")
        self._emit_elder(run.elder_id)

    def _close_without_calls(self, run: Run, text: str, reason: str, sentence: str) -> None:
        """FAMILY_CALLS=false: where the family would be called, the incident closes without a call. Its flag
        (set by the caller) shows the care team on the dashboard that someone should follow up."""
        self._log(run.incident_id, "decision", text, {"from": run.state, "to": "closed", "reason": reason})
        self._set_state(run, "closed", outcome="family_only", closed=True)
        self._send_state(run, label=msg.label("family_only", False))
        self._say(run, sentence)
        self._finish(run, self.timers.clear_after_s * 2)
        self._emit_incident(run, "updated")
        self._emit_elder(run.elder_id)

    # ------------------------------------------------------------------ the conversation agent

    REPLY_GRACE_S = 25  # after the listening time, how long to wait for the phone's recording
    FILLER = "One moment, please."

    def _agent_ask(self, run: Run, sentence: str) -> None:
        """The phone says the sentence, records the answer and sends the recording."""
        now = self.now()
        listen = self.cfg.conversation_listen_s
        wait = now + _td(self._recording_window_s())
        self._set_state(run, "asking", deadline=wait)
        run.timers = {"reply_wait": wait}
        run.history.append({"role": "phone", "text": sentence})
        self._send_state(run)
        self._prompt(run, sentence, listen, answer_with="audio")
        self._save(run)

    def audio_answer(self, phone: Device, incident_id: str, prompt_id: str, wav: bytes, seconds: float,
                     source: str, speech: bool | None = None, waited_s: float | None = None) -> tuple[int, dict]:
        """The recorded answer to a question (API.md §3.2b)."""
        run = self.runs.get(incident_id)
        current = (run is not None and run.elder_id == phone.elder_id and run.mode == "agent"
                   and run.prompt is not None and prompt_id == run.prompt["prompt_id"])
        if not current:
            return self._late_recording(phone, incident_id, prompt_id, wav, seconds, speech, waited_s, source)
        recording_id = self._keep_recording(run.incident_id, prompt_id, wav, seconds, speech, waited_s, source)
        heard = "" if speech is not False else ", no voice heard"
        self._log(run.incident_id, "answer", f"(recording, {seconds:.1f} s{heard})",
                  {"prompt_id": prompt_id, "recording_s": round(seconds, 1), "source": source, "bytes": len(wav),
                   "recording_id": recording_id, "speech": speech, "waited_s": waited_s})
        self._agent_answer(run, {"wav": wav, "seconds": seconds, "speech": speech})
        self._changed()
        return 202, {"received": True, "next_state": run.state, "judged": True}

    def _late_recording(self, phone: Device, incident_id: str, prompt_id: str, wav: bytes, seconds: float,
                        speech: bool | None, waited_s: float | None, source: str) -> tuple[int, dict]:
        """A recording for a question that has moved on: something newer (help called, the family on the line,
        staff) cut the answer short. Every recording is kept (decided 11 Dec), so it is, for staff to play;
        nobody judges it any more."""
        row = self.conn.execute("SELECT elder_id, state, resolution FROM incidents WHERE id = ?", (incident_id,)).fetchone()
        if row is None or row["elder_id"] != phone.elder_id:
            return 404, {"error": {"code": "not_found", "message": "No such incident for this phone."}}
        asked = any((loads(r["data_json"], {}) or {}).get("answer_with") == "audio" for r in self.conn.execute(
            "SELECT data_json FROM incident_events WHERE incident_id = ? AND kind = 'question' AND data_json LIKE ?",
            (incident_id, f'%"prompt_id":"{prompt_id}"%')))
        if not asked:
            return 409, {"error": {"code": "stale_prompt", "message": "That question is no longer current."}}
        if row["resolution"] == "not_a_fall":  # its recordings were deleted on purpose
            return 409, {"error": {"code": "not_open", "message": "This incident was resolved as not a fall."}}
        recording_id = self._keep_recording(incident_id, prompt_id, wav, seconds, speech, waited_s, source)
        heard = "" if speech is not False else ", no voice heard"
        self._log(incident_id, "answer", f"(recording, {seconds:.1f} s{heard}; cut short by what happened next: kept, not judged)",
                  {"prompt_id": prompt_id, "recording_s": round(seconds, 1), "source": source, "bytes": len(wav),
                   "recording_id": recording_id, "speech": speech, "waited_s": waited_s, "late": True})
        self._emit_incident_id(incident_id, "updated")
        self._changed()
        return 202, {"received": True, "next_state": row["state"], "judged": False}

    def _recording_window_s(self) -> float:
        """How long to wait for a recording: speaking the question (about 8 s), waiting for a voice, the
        longest answer, and the upload."""
        c = self.cfg
        return 8 + c.conversation_listen_s + c.conversation_talk_s + c.conversation_end_silence_s + self.REPLY_GRACE_S

    def _keep_recording(self, incident_id: str, prompt_id: str, wav: bytes, seconds: float, speech: bool | None,
                        waited_s: float | None, source: str) -> int | None:
        """Every recorded answer is kept on this laptop (decided 11 Dec), for the dashboard to play."""
        now = self.now()
        name = f"{incident_id}/{now.strftime('%Y%m%d-%H%M%S')}-{prompt_id}.wav"
        try:
            path = self.cfg.recordings_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(wav)
        except OSError:
            log.exception("Could not keep the recording for %s", incident_id)
            return None
        cur = self.conn.execute(
            """INSERT INTO recordings (incident_id, prompt_id, at, seconds, speech, waited_s, bytes, file, source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (incident_id, prompt_id, iso(now), round(seconds, 1), None if speech is None else int(speech),
             None if waited_s is None else round(waited_s, 1), len(wav), name, source),
        )
        return int(cur.lastrowid)

    def recording_file(self, recording_id: int):
        """The WAV file of a kept recording, or None."""
        row = self.conn.execute("SELECT file FROM recordings WHERE id = ?", (recording_id,)).fetchone()
        if row is None:
            return None
        path = (self.cfg.recordings_path / row["file"]).resolve()
        return path if path.is_file() and self.cfg.recordings_path.resolve() in path.parents else None

    def _delete_recordings(self, incident_id: str) -> int:
        rows = self.conn.execute("SELECT id, file FROM recordings WHERE incident_id = ?", (incident_id,)).fetchall()
        for row in rows:
            try:
                (self.cfg.recordings_path / row["file"]).unlink(missing_ok=True)
            except OSError:
                log.exception("Could not delete the recording %s", row["file"])
        self.conn.execute("DELETE FROM recordings WHERE incident_id = ?", (incident_id,))
        folder = self.cfg.recordings_path / incident_id
        with contextlib.suppress(OSError):
            folder.rmdir()  # only when empty
        return len(rows)

    def _agent_answer(self, run: Run, answer: dict, filler: bool = True) -> None:
        """Closes the question and lets the agent judge the answer, without blocking anything."""
        run.prompt = None
        self.conn.execute("UPDATE incidents SET current_prompt_id = NULL WHERE id = ?", (run.incident_id,))
        timeout = (self.conversation.cfg.conversation_timeout_s if self.conversation else 45) + 15
        run.timers = {"agent_wait": self.now() + _td(timeout)}
        if filler and self.cfg.conversation_filler:  # off since 19 Dec: the phone waits quietly
            self.to_phone(run.elder_id, "say", {"incident_id": run.incident_id, "say": self.FILLER})
        self._save(run)
        if run.companion:
            self._spawn(self._companion_turn(run.incident_id, run.companion_turns + 1, answer))
        else:
            self._spawn(self._agent_turn(run.incident_id, run.turn + 1, answer))

    def _spawn(self, coro) -> None:
        try:
            task = asyncio.get_running_loop().create_task(coro)
        except RuntimeError:  # no event loop (some tests): run it now
            asyncio.run(coro)
            return
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _agent_turn(self, incident_id: str, turn: int, answer: dict) -> None:
        run = self.runs.get(incident_id)
        if run is None or run.mode != "agent":
            return
        run.turn = turn
        radars = [d for d in self.devices.values() if d.kind == "radar" and d.room_id == run.room_id]
        context = {"turn": turn, "max_turns": self.cfg.conversation_max_turns,
                   "seconds_since_fall": max(0, round((self.now() - run.fall_at).total_seconds())),
                   "moved": run.moved_since_fall,
                   "known": {k: (run.agent or {}).get(k, "unknown") for k in ("fell", "hurt", "can_get_up")},
                   "radar_online": all(self.radar_online.get(d.id) for d in radars) if radars else False}
        try:
            result = await self.conversation.turn(list(run.history), answer, context)
        except Exception as e:  # noqa: BLE001  any failure hands the incident to the rules
            log.exception("The conversation agent failed")
            result, self.conversation.last_error = None, f"{type(e).__name__}: {e}"
        run = self.runs.get(incident_id)
        if run is None or run.mode != "agent" or run.state not in ASK_STATES or run.turn != turn:
            return  # resolved, handed to the rules, or another turn started meanwhile
        if result is None:
            self._agent_failed(run, self.conversation.last_error or "no answer")
        else:
            self._agent_decided(run, result, answer)
        self._changed()

    def _agent_decided(self, run: Run, r: dict, answer: dict) -> None:
        known = {k: (run.agent or {}).get(k, "unknown") for k in ("fell", "hurt", "can_get_up")}
        wanted = r["action"]
        r = check_certainty(r, known, last_turn=run.turn >= self.cfg.conversation_max_turns, family=self.family,
                            companion=self.cfg.conversation_companion)
        heard = r["heard"] or answer.get("text") or ""
        run.history.append({"role": "elder", "text": heard})
        run.agent = {**{k: r[k] for k in ("assessment", "severity", "can_get_up", "fell", "hurt")}, "pain": r["hurt"]}
        words = ({"continue": "asks another question", "close": "closes it: they are OK",
                  "call_family": "calls the family", "call_hospital_and_family": "calls the hospital and the family"}
                 if self.family else
                 {"continue": "asks another question", "close": "closes it: they are OK",
                  "call_family": "closes it: they fell but are not hurt", "call_hospital_and_family": "calls the hospital"})
        self._log(run.incident_id, "agent",
                  (f'Heard "{heard}"' if heard else "Heard nothing clear")
                  + f": {r['assessment'].replace('_', ' ')}, severity {r['severity']}. Fell {r['fell']}, hurt {r['hurt']}, "
                    f"can get up {r['can_get_up']}. The agent {words[wanted]}.",
                  {"intent": r["assessment"], "heard": heard, "severity": r["severity"], "pain": r["hurt"], "fell": r["fell"],
                   "can_get_up": r["can_get_up"], "action": wanted, "latency_ms": r.get("latency_ms"),
                   "model": self.conversation.model if self.conversation else None})
        if r.get("overruled"):
            wanted_words = {"close": "close it", "call_family": "call only the family" if self.family
                            else "close it as a fall without injury"}.get(wanted, wanted)
            self._log(run.incident_id, "decision",
                      f"Not certain yet, so the phone asks again: the agent wanted to {wanted_words} without clear answers"
                      if r["action"] == "continue" else "Still not certain on the last turn: calling for help",
                      {"from": run.state, "to": "asking" if r["action"] == "continue" else "escalated",
                       "reason": "not_certain", "detail": r["overruled"]})
        action = r["action"]
        if action == "continue" and run.turn >= self.cfg.conversation_max_turns:
            self._log(run.incident_id, "decision", f"The agent had not decided after {run.turn} turns: calling for help",
                      {"from": run.state, "to": "escalated", "reason": "agent_undecided"})
            self._escalate(run, "Their answers did not settle whether they are OK",
                           sentence=msg.undecided(self.family, self.cfg.conversation_companion), bridge_family=True)
            self._start_companion(run)
        elif action == "continue":
            self._agent_ask(run, r["reply"])
            self._emit_incident(run, "updated")
        elif action == "close":
            self._log(run.incident_id, "decision", "The conversation agent closed it: they are OK",
                      {"from": run.state, "to": "closed", "reason": "agent_ok"})
            self._set_state(run, "closed", outcome="closed_ok", closed=True)
            self._send_state(run)
            self._say(run, r["reply"])
            self._finish(run, self.timers.clear_after_s * 2)
            self._emit_incident(run, "updated")
            self._emit_elder(run.elder_id)
        elif action == "call_family" and not self.family:
            run.path = "agent_fell_ok"
            self._add_flag(run.incident_id, "fell_not_hurt")
            self._close_without_calls(
                run, "The conversation agent closed it: they fell, are not hurt and can get up. Nobody is called; "
                     "flagged for the care team", "agent_fell_ok", r["reply"])
        elif action == "call_family":
            run.path = "agent_family"
            self._log(run.incident_id, "decision",
                      "The conversation agent calls the family only and puts them through to the room phone; it stays with them",
                      {"from": run.state, "to": "closed", "reason": "agent_family"})
            self._set_state(run, "closed", outcome="family_only", closed=True)
            self._send_state(run, label=msg.LABEL["family_only"])
            self._say(run, r["reply"])
            self._start_calls(run.incident_id, run.elder_id, ("family",), "family_only",
                              self._call_message(run.incident_id, "family_only", run), bridge_family=True)
            self._start_companion(run)
            self._emit_incident(run, "updated")
            self._emit_elder(run.elder_id)
        else:
            self._escalate(run, msg.agent_reason(r["assessment"]), sentence=r["reply"], bridge_family=True)
            self._start_companion(run)

    def _agent_failed(self, run: Run, why: str) -> None:
        """OpenRouter failed or answered nonsense: the fixed rules take this incident over."""
        self._log(run.incident_id, "decision", f"The conversation agent could not answer ({why[:120]}): the fixed rules take over",
                  {"from": run.state, "to": "asking", "reason": "agent_failed"})
        run.mode = "rules"
        self._enter_asking(run, msg.SAY["ask_again"])
        self._emit_incident(run, "updated")

    # ------------------------------------------------------------------ keeping the elder company (decided 11 Dec)
    # After the agent calls for help it stays with the elder: the family is put through to the room phone
    # so they can talk; meanwhile the agent keeps quiet, and before and after it checks in, tells the elder
    # how the calls are going and notes what it learns in the timeline. It can call the hospital if things
    # get worse, never cancel anything. Staff resolving the incident ends it.

    COMPANION_FIRST_S = 10  # the first check-in, once the decision has been said

    def _start_companion(self, run: Run) -> None:
        # Off since 19 Dec (CONVERSATION_COMPANION): once it has decided, the phone says so and goes quiet.
        if self.conversation is None or run.incident_id not in self.runs or not self.cfg.conversation_companion:
            return
        run.companion, run.companion_turns, run.companion_silent, run.companion_failures = True, 0, 0, 0
        run.helped_at = self.now()
        run.timers = {} if run.talking else {"companion": self.now() + _td(self.COMPANION_FIRST_S)}
        self._save(run)

    def _companion_check_in(self, run: Run) -> None:
        if run.talking or run.prompt is not None or "agent_wait" in run.timers:
            return  # the family is on the line, or a question is open: the check-in comes after
        if run.companion_turns >= self.cfg.conversation_companion_max_turns:
            self._companion_stop(run, f"it has checked in {run.companion_turns} times")
            return
        self._agent_answer(run, {"note": "Time to check in on them.", "check_in": True}, filler=False)

    def _radar_ok(self, run: Run) -> bool:
        radars = [d for d in self.devices.values() if d.kind == "radar" and d.room_id == run.room_id]
        return all(self.radar_online.get(d.id) for d in radars) if radars else False

    def _call_words(self, run: Run, row) -> str:
        """How a call stands, in words for the agent (no names, no numbers)."""
        if run.talking and run.talking["call_id"] == row["id"]:
            return "on the line now, talking with the elder through this phone"
        status = row["status"]
        if status in ("queued", "ringing"):
            return "being called now" if row["attempt"] == 1 else f"being called again (try {row['attempt']})"
        if status == "in-progress":
            return "answered"
        if status == "completed":
            talk = next((t for t in run.talked if t["call_id"] == row["id"]), None)
            if talk:
                return f"talked with the elder for {msg.spoken_duration(talk['seconds'])} and has hung up"
            return "answered and has the alert"
        if any(r["incident_id"] == run.incident_id and r["contact"]["id"] == row["contact_id"] for r in self.retries):
            return "did not answer; calling again soon"
        return "could not be reached"

    def _companion_context(self, run: Run) -> dict:
        now = self.now()
        rows = self.conn.execute(
            """SELECT c.id, c.contact_id, c.status, c.attempt, k.role, k.relation FROM calls c
               JOIN contacts k ON k.id = c.contact_id WHERE c.incident_id = ? ORDER BY c.id""",
            (run.incident_id,),
        ).fetchall()
        latest: dict = {}
        for row in rows:
            latest[row["contact_id"]] = row
        calls = []
        for row in latest.values():
            who = ("the hospital line" if row["role"] == "hospital"
                   else f"their {row['relation'].lower()}" if row["relation"] else "a family member")
            calls.append(f"{who}: {self._call_words(run, row)}")
        news, run.news = run.news, []
        return {"check_in": run.companion_turns, "max": self.cfg.conversation_companion_max_turns,
                "seconds_since_fall": max(0, round((now - run.fall_at).total_seconds())),
                "seconds_since_help": max(0, round((now - (run.helped_at or now)).total_seconds())),
                "help": ("the hospital line" if not self.family
                         else "the hospital and the family" if run.state == "escalated"
                         else "the family only; the hospital was not called"),
                "calls": calls, "notes": run.notes[-8:], "news": news, "moved": run.moved_since_fall,
                "radar_online": self._radar_ok(run)}

    async def _companion_turn(self, incident_id: str, turn: int, answer: dict) -> None:
        run = self.runs.get(incident_id)
        if run is None or not run.companion:
            return
        run.companion_turns = turn
        context = self._companion_context(run)
        try:
            result = await self.conversation.companion_turn(list(run.history), answer, context)
        except Exception as e:  # noqa: BLE001  never let the agent break the incident
            log.exception("The conversation agent failed while keeping them company")
            result, self.conversation.last_error = None, f"{type(e).__name__}: {e}"
        run = self.runs.get(incident_id)
        if run is None or not run.companion or run.companion_turns != turn:
            return  # resolved, stopped, or another turn started meanwhile
        run.timers.pop("agent_wait", None)
        if result is None:
            self._companion_failed(run, self.conversation.last_error or "no answer")
        else:
            self._companion_decided(run, result, answer)
        self._changed()

    def _companion_decided(self, run: Run, r: dict, answer: dict) -> None:
        heard = r["heard"] or answer.get("text") or ""
        replied = not answer.get("check_in")  # an answer to its question, not a check-in
        if replied:
            run.history.append({"role": "elder", "text": heard})
            silent = not heard or heard.startswith("[")
            run.companion_silent = run.companion_silent + 1 if silent else 0
        if r["notes"] and r["notes"].lower() not in (n.lower() for n in run.notes):  # only what is new
            run.notes = [*run.notes, r["notes"]][-20:]
        run.agent = {**(run.agent or {}), "severity": r["severity"], "notes": run.notes[-8:]}
        escalated = run.state == "escalated"
        family_busy = run.talking is not None or any(
            c["incident_id"] == run.incident_id and c["contact"]["role"] == "family" for c in self.active_calls.values())
        wanted = action = r["action"]
        reply = r["reply"]
        overruled = None
        if action == "call_hospital" and escalated:
            action = "stay"  # already called
        if action == "goodbye" and (escalated or family_busy or not run.talked):
            action, overruled = "stay", "goodbye before the family had talked with them"
        if not escalated and action != "call_hospital" and run.companion_silent >= 2:
            action, overruled = "call_hospital", "two questions in a row went unanswered"
            reply = "I am calling the hospital now, to be safe. Please stay still. I am here with you."
        words = {"stay": "stays with them", "call_hospital": "calls the hospital",
                 "goodbye": "says goodbye: their family has talked with them and they are fine"}
        start = (f'Heard "{heard}"' if heard else "Heard nothing") if replied else "Checked in"
        self._log(run.incident_id, "agent",
                  start + (f". Noted: {r['notes']}" if r["notes"] else "") + f". Severity {r['severity']}. "
                  f"The agent {words[action]}.",
                  {"companion": True, "heard": heard, "notes": r["notes"], "severity": r["severity"], "action": wanted,
                   "latency_ms": r.get("latency_ms"), "model": self.conversation.model if self.conversation else None})
        if overruled:
            self._log(run.incident_id, "decision", f"The server changed the agent's choice: {overruled}",
                      {"reason": "companion_overruled", "detail": overruled})
        if action == "call_hospital":
            if overruled:
                reason = "They stopped answering the phone"
            elif r.get("reason"):
                reason = r["reason"][:1].upper() + r["reason"][1:]
            else:
                reason = "The phone's assistant judged that they need the hospital"
            self._companion_escalate(run, reason, reply)
        elif action == "goodbye":
            self._say(run, reply)
            run.history.append({"role": "phone", "text": reply})
            self._companion_stop(run, "their family has talked with them and they say they are fine")
        elif run.talking:
            self._save(run)  # the family came on the line meanwhile: speak again after they hang up
        elif r["expects_answer"]:
            self._companion_ask(run, reply)
        else:
            self._say(run, reply)
            run.history.append({"role": "phone", "text": reply})
            run.timers = {"companion": self.now() + _td(self.timers.companion_every_s)}
            self._save(run)
        self._emit_incident_id(run.incident_id, "updated")

    def _companion_ask(self, run: Run, sentence: str) -> None:
        """A check-in question: the phone says it, records the answer and sends the recording."""
        listen = self.cfg.conversation_listen_s
        run.timers = {"reply_wait": self.now() + _td(self._recording_window_s())}
        run.history.append({"role": "phone", "text": sentence})
        self._prompt(run, sentence, listen, answer_with="audio")
        self._save(run)

    def _companion_failed(self, run: Run, why: str) -> None:
        run.companion_failures += 1
        sentence = msg.SAY["help_connected"] if run.state == "escalated" else msg.say("companion_family", self.family)
        self._log(run.incident_id, "decision",
                  f"The conversation agent could not answer ({why[:120]}): the phone says a fixed sentence",
                  {"reason": "agent_failed", "companion": True})
        if not run.talking:
            self._say(run, sentence)
        if run.companion_failures >= 3:
            self._companion_stop(run, "the conversation agent failed 3 times")
            return
        run.timers = {} if run.talking else {"companion": self.now() + _td(self.timers.companion_every_s)}
        self._save(run)

    def _companion_stop(self, run: Run, why: str) -> None:
        run.companion, run.timers, run.prompt = False, {}, None
        self.conn.execute("UPDATE incidents SET current_prompt_id = NULL WHERE id = ?", (run.incident_id,))
        self._log(run.incident_id, "decision", f"The agent stops keeping them company: {why}", {"reason": "companion_end"})
        if run.state == "closed":
            self._finish(run, self.timers.clear_after_s * 2)
            self._emit_elder(run.elder_id)
        else:
            self._save(run)  # escalated: open until staff resolve it
        self._emit_incident_id(run.incident_id, "updated")

    def _companion_escalate(self, run: Run, reason: str, sentence: str) -> None:
        """Family only so far, but now they are worse: the hospital is called too."""
        before = run.state
        run.escalation_reason = reason
        self._log(run.incident_id, "decision", f"Escalated: {msg.lower_first(reason)}; the hospital is called now",
                  {"from": before, "to": "escalated", "reason": reason})
        self._set_state(run, "escalated", outcome="escalated")
        self.conn.execute("UPDATE incidents SET closed_at = NULL WHERE id = ?", (run.incident_id,))
        self._send_state(run)
        self._say(run, sentence)
        run.history.append({"role": "phone", "text": sentence})
        self._start_calls(run.incident_id, run.elder_id, ("hospital",), "escalation",
                          self._call_message(run.incident_id, "escalation", run))
        run.timers = {} if run.talking else {"companion": self.now() + _td(self.timers.companion_every_s)}
        self._save(run)
        self._emit_incident(run, "escalated")
        self._emit_elder(run.elder_id)

    # ------------------------------------------------------------------ the family on the line

    def _talk_payload(self, run: Run, state: str) -> dict:
        data = {"incident_id": run.incident_id, "state": state, "simulated": not self.caller.real}
        if run.talking:
            data["with"] = run.talking["who"]
        return data

    def _talk_started(self, incident_id: str, call_id: int, contact: dict) -> None:
        """A bridged family call was answered: the family can now talk with the elder through the room phone."""
        info = self.active_calls.get(call_id)
        if info is not None:
            info["talking"], info["talk_since"] = True, self.now()
        who = self._who(contact)
        elder = self.conn.execute("SELECT name FROM elders WHERE id = ?", (contact["elder_id"],)).fetchone()
        self._log(incident_id, "call",
                  f"{who} is put through to the room phone and talks with {elder['name'] if elder else 'the elder'}"
                  + ("" if self.caller.real else " (simulated: no sound)"),
                  {"call_id": call_id, "role": contact["role"], "status": "talking"})
        run = self.runs.get(incident_id)
        if run is None:
            return
        run.talking = {"call_id": call_id, "who": who, "since": iso(self.now())}
        run.timers.pop("companion", None)
        run.timers.pop("reply_wait", None)
        if run.prompt is not None:  # the open question is dropped: the family is on the line
            run.prompt = None
            self.conn.execute("UPDATE incidents SET current_prompt_id = NULL WHERE id = ?", (incident_id,))
        sentence = msg.on_the_line(contact.get("relation"), contact["name"])
        self._log(incident_id, "say", sentence)
        run.history.append({"role": "phone", "text": sentence})
        self.to_phone(run.elder_id, "talk", {**self._talk_payload(run, "talking"), "say": sentence})
        self._save(run)

    def _talk_ended(self, incident_id: str, call_id: int, contact: dict) -> None:
        info = self.active_calls.get(call_id) or {}
        since = info.get("talk_since")
        seconds = max(1, round((self.now() - since).total_seconds())) if since else 0
        self._log(incident_id, "call", f"{self._who(contact)} hung up after talking for {msg.spoken_duration(seconds)}",
                  {"call_id": call_id, "role": contact["role"], "status": "talk_ended", "seconds": seconds})
        run = self.runs.get(incident_id)
        if run is None or run.talking is None or run.talking["call_id"] != call_id:
            return
        run.talked.append({"call_id": call_id, "seconds": seconds})
        self.to_phone(run.elder_id, "talk", self._talk_payload(run, "ended"))
        run.talking = None
        if run.companion:
            relation = (contact.get("relation") or "family member").lower()
            run.news.append(f"Their {relation} has just finished talking with them on this phone.")
            if "agent_wait" not in run.timers:
                run.timers["companion"] = self.now() + _td(2)
        self._save(run)

    def _finish(self, run: Run, clear_after_s: float) -> None:
        run.timers = {}
        self._save(run)
        self.runs.pop(run.incident_id, None)
        self.pending_clears.append((self.now() + _td(clear_after_s), run.elder_id, run.incident_id))

    def _set_state(self, run: Run, state: str, outcome: str = "open", deadline: datetime | None = None,
                   closed: bool = False) -> None:
        now = self.now()
        run.state, run.state_since, run.prompt = state, now, None
        self.conn.execute(
            "UPDATE incidents SET state = ?, outcome = ?, deadline_at = ?, current_prompt_id = NULL"
            + (", closed_at = ?" if closed else "") + " WHERE id = ?",
            (state, outcome, iso(deadline) if deadline else None, *((iso(now),) if closed else ()), run.incident_id),
        )

    # ------------------------------------------------------------------ calls (ESC)

    def _contacts(self, elder_id: str, roles: tuple[str, ...]) -> list[dict]:
        rows = self.conn.execute(
            f"SELECT * FROM contacts WHERE elder_id = ? AND role IN ({','.join('?' * len(roles))}) ORDER BY role DESC, call_order, id",
            (elder_id, *roles),
        ).fetchall()
        allowed = self.seed.contact_ids.get(elder_id)  # live elders: only the contacts in the seed file
        return [dict(r) for r in rows if (allowed is None or r["id"] in allowed)
                and (self.family or r["role"] != "family")]  # FAMILY_CALLS=false: the family is never called

    def _call_message(self, incident_id: str, purpose: str, run: Run | None = None) -> str:
        row = self.conn.execute(
            """SELECT e.name, e.address, r.room_name, i.flags, i.hub_json,
                      (SELECT MIN(at) FROM fall_events f WHERE f.incident_id = i.id) AS fall_at, i.opened_at
               FROM incidents i JOIN elders e ON e.id = i.elder_id JOIN rooms r ON r.id = i.room_id WHERE i.id = ?""",
            (incident_id,),
        ).fetchone()
        data = loads(row["hub_json"], {}) or {}
        fall_at = parse(row["fall_at"] or row["opened_at"])
        drill = self.cfg.drill_mode
        if purpose == "escalation":
            reason = (run.escalation_reason if run else None) or data.get("escalation_reason") or "They may need help"
            moved = run.moved_since_fall if run else bool(data.get("moved_since_fall"))
            return msg.escalation_call(row["name"], row["address"], row["room_name"], fall_at, reason, moved, drill)
        if purpose == "bridge":
            state = run.state if run else self.conn.execute("SELECT state FROM incidents WHERE id = ?", (incident_id,)).fetchone()["state"]
            hospital = state == "escalated"
            reason = (run.escalation_reason if run else None) or data.get("escalation_reason")
            condition = reason if (hospital and reason) else "They told the phone they are not hurt"
            return msg.family_bridge_call(row["name"], row["room_name"], fall_at, condition, hospital, drill)
        path = run.path if run else data.get("path")
        if path == "fell_ok":
            return msg.family_got_up_call(row["name"], row["room_name"], fall_at, drill)
        if path == "agent_family":
            return msg.family_agent_call(row["name"], row["room_name"], fall_at, drill)
        return msg.family_no_movement_call(row["name"], row["room_name"], fall_at, drill)

    def _start_calls(self, incident_id: str, elder_id: str, roles: tuple[str, ...], purpose: str, message: str,
                     bridge_family: bool = False) -> None:
        """bridge_family: the family is put through to the room phone after a short introduction."""
        contacts = self._contacts(elder_id, roles)
        if not contacts:
            self._log(incident_id, "decision", f"There is nobody to call ({' and '.join(roles)})", {"reason": "no_contacts"})
            if purpose == "escalation":
                self._check_nobody_reached(incident_id)
            return
        bridge_message = self._call_message(incident_id, "bridge", self.runs.get(incident_id)) if bridge_family else None
        for contact in contacts:
            bridge = bridge_family and contact["role"] == "family"
            self._place_call(incident_id, contact, purpose, 1, bridge_message if bridge else message, bridge=bridge)

    def _who(self, contact: dict) -> str:
        if contact["role"] == "family" and contact.get("relation"):
            return f"{contact['name']} ({contact['relation'].lower()})"
        return contact["name"]

    def _place_call(self, incident_id: str, contact: dict, purpose: str, attempt: int, message: str,
                    bridge: bool = False) -> None:
        cur = self.conn.execute(
            """INSERT INTO calls (incident_id, contact_id, purpose, attempt, status, started_at)
               VALUES (?, ?, ?, ?, 'queued', ?)""",
            (incident_id, contact["id"], purpose, attempt, iso(self.now())),
        )
        call_id = int(cur.lastrowid)
        kind = "" if self.caller.real else ", simulated"
        through = ", to put them through to the room phone" if bridge else ""
        self._log(incident_id, "call", f"{self._who(contact)}: calling (attempt {attempt}{kind}){through}",
                  {"call_id": call_id, "role": contact["role"], "status": "queued", "purpose": purpose, "bridge": bridge,
                   "message": message if attempt == 1 else None})
        self.active_calls[call_id] = {"incident_id": incident_id, "contact": contact, "purpose": purpose,
                                      "attempt": attempt, "message": message, "connected_logged": False, "bridge": bridge}
        self.caller.place(call_id, contact["phone"], message, bridge=bridge)
        self._changed()

    def call_update(self, call_id: int, status: str, sid: str | None = None) -> None:
        """A caller reports a call's progress (Twilio's status strings)."""
        info = self.active_calls.get(call_id)
        if info is None:
            return
        now = iso(self.now())
        sets, args = ["status = ?"], [status]
        if sid:
            sets.append("twilio_sid = ?")
            args.append(sid)
        if status in ("in-progress", "completed"):
            sets.append("answered_at = COALESCE(answered_at, ?)")
            args.append(now)
        if status in FINAL_CALL:
            sets.append("ended_at = ?")
            args.append(now)
        self.conn.execute(f"UPDATE calls SET {', '.join(sets)} WHERE id = ?", (*args, call_id))
        incident_id, contact, attempt = info["incident_id"], info["contact"], info["attempt"]
        data = {"call_id": call_id, "role": contact["role"], "status": status, "purpose": info["purpose"]}
        if status in ("in-progress", "completed") and not info["connected_logged"]:
            info["connected_logged"] = True
            self._log(incident_id, "call", f"{self._who(contact)}: connected (attempt {attempt})", data)
            self._help_is_coming(incident_id, info["purpose"])
            if info.get("bridge") and status == "in-progress":
                self._talk_started(incident_id, call_id, contact)
        if status in FINAL_CALL and info.get("talking"):
            self._talk_ended(incident_id, call_id, contact)
        if status in FINAL_CALL:
            self.active_calls.pop(call_id, None)
            if status != "completed":
                self._log(incident_id, "call", f"{self._who(contact)}: {msg.CALL_STATUS_WORDS[status]} (attempt {attempt})", data)
                state = self.conn.execute("SELECT state FROM incidents WHERE id = ?", (incident_id,)).fetchone()["state"]
                if attempt < self.timers.call_attempts and state != "resolved":
                    backoff = self.timers.call_backoff_s * 2 ** (attempt - 1)
                    self.retries.append({"due": self.now() + _td(backoff), "incident_id": incident_id, "contact": contact,
                                         "purpose": info["purpose"], "attempt": attempt + 1, "message": info["message"]})
                elif info["purpose"] == "escalation":
                    self._check_nobody_reached(incident_id)
                else:
                    self._log(incident_id, "decision", "The family could not be reached", {"reason": "family_not_reached"})
        self._emit_incident_id(incident_id, "updated")
        self._changed()

    def _help_is_coming(self, incident_id: str, purpose: str) -> None:
        run = self.runs.get(incident_id)
        if run is not None and run.companion:
            return  # the agent tells them, in its own words, on its next turn
        if purpose == "escalation" and run is not None and run.state == "escalated" and not run.help_connected_said:
            run.help_connected_said = True
            self._say(run, msg.SAY["help_connected"])
            self._save(run)

    def _check_nobody_reached(self, incident_id: str) -> None:
        """ESC-4: escalated, every attempt finished, and no call was answered."""
        row = self.conn.execute("SELECT elder_id, state, flags FROM incidents WHERE id = ?", (incident_id,)).fetchone()
        if row is None or row["state"] != "escalated" or "nobody_reached" in loads(row["flags"], []):
            return
        if any(c["incident_id"] == incident_id and c["purpose"] == "escalation" for c in self.active_calls.values()):
            return
        if any(r["incident_id"] == incident_id and r["purpose"] == "escalation" for r in self.retries):
            return
        answered = self.conn.execute(
            "SELECT 1 FROM calls WHERE incident_id = ? AND purpose = 'escalation' AND answered_at IS NOT NULL LIMIT 1",
            (incident_id,),
        ).fetchone()
        if answered:
            return
        self._add_flag(incident_id, "nobody_reached")
        self._log(incident_id, "decision", "Nobody was reached: the phone sounds its alarm", {"reason": "nobody_reached"})
        run = self.runs.get(incident_id)
        if run is not None and run.companion:  # the alarm and its sentence own the phone now
            self._companion_stop(run, "nobody could be reached, so the phone sounds its alarm")
        self.to_phone(row["elder_id"], "alarm", {"incident_id": incident_id, "reason": "nobody_reached"})
        self._emit("incident", {"id": incident_id, "elder_id": row["elder_id"], "state": "escalated", "change": "nobody_reached"})
        self._emit_elder(row["elder_id"])

    # ------------------------------------------------------------------ devices (HUB-1, ESC-6)

    def _check_devices(self, now: datetime) -> None:
        t = self.timers
        for dev in self.devices.values():
            radar = dev.kind == "radar"
            seen = (self.radar_seen if radar else self.phone_seen).get(dev.id)
            limit = t.radar_offline_s if radar else t.phone_offline_s
            online = seen is not None and (now - seen).total_seconds() <= limit
            online_map = self.radar_online if radar else self.phone_online
            if online == online_map.get(dev.id, False):
                continue
            online_map[dev.id] = online
            self._emit("device", {"device_id": dev.id, "online": online})
            log.info("%s %s is %s", dev.kind.capitalize(), dev.id, "online" if online else "OFFLINE")
            if radar and not online:
                self._radar_lost(dev)
            self._emit_elder(dev.elder_id)
            self._changed()

    def _radar_lost(self, dev: Device) -> None:
        for run in list(self.runs.values()):
            if run.elder_id == dev.elder_id and run.room_id == dev.room_id and run.state in CHECK_STATES:
                self._log(run.incident_id, "detection", f"The radar in the {msg.room_words(dev.room_name)} stopped sending",
                          {"device_id": dev.id})
                if run.mode == "agent":
                    continue  # the agent hears about it on its next turn and decides
                self._escalate(run, msg.REASON_SENSOR)

    def elder_status(self, elder_id: str) -> str:
        run = self.open_run(elder_id)
        if run is not None and run.state != "closed":  # closed: the agent is only keeping them company
            if "nobody_reached" in self._flags(run.incident_id):
                return "nobody_reached"
            return "emergency" if run.state == "escalated" else "asking"
        radars = [d for d in self.devices.values() if d.elder_id == elder_id and d.kind == "radar"]
        if radars and not all(self.radar_online.get(d.id) for d in radars):
            return "sensor_offline"
        return "ok"

    def last_movement_view(self, elder_id: str) -> dict | None:
        item = self.last_movement.get(elder_id)
        return {"room_name": item[0], "at": iso(item[1])} if item else None

    # ------------------------------------------------------------------ output

    def to_phone(self, elder_id: str, event: str, data: dict) -> None:
        self.phone_log.append({"at": iso(self.now()), "elder_id": elder_id, "event": event, "data": data})
        if self.voice is not None and event in ("prompt", "say", "talk"):
            self.voice.prefetch(data.get("say", ""), urgent=True)
        for queue in list(self.phone_queues.get(elder_id, ())):
            queue.put_nowait((event, data))

    def _state_payload(self, run: Run, label: str | None = None) -> dict:
        if label is None and run.state == "closed" and run.companion:
            label = msg.label("family_only", self.family)  # decided, but the agent is still with them
        if label is None:
            label = msg.label(run.state, self.family) if run.state in msg.LABEL else run.state
        return {"incident_id": run.incident_id, "state": run.state, "label": label}

    def _send_state(self, run: Run, label: str | None = None) -> None:
        self.to_phone(run.elder_id, "state", self._state_payload(run, label))

    def _say(self, run: Run, sentence: str) -> None:
        self._log(run.incident_id, "say", sentence)
        self.to_phone(run.elder_id, "say", {"incident_id": run.incident_id, "say": sentence})

    def _prompt(self, run: Run, sentence: str, listen_s: float, answer_with: str | None = None) -> None:
        run.prompt_seq += 1
        prompt_id = f"p-{run.incident_id.removeprefix('inc-')}-{run.prompt_seq}"
        deadline = run.timers.get("timeout") or run.timers.get("reply_wait")
        run.prompt = {
            "incident_id": run.incident_id, "prompt_id": prompt_id, "state": run.state, "say": sentence,
            "listen_s": max(1, round(listen_s)), "deadline_at": iso(deadline) if deadline else None,
        }
        if answer_with:
            run.prompt["answer_with"] = answer_with  # "audio": record the answer and send the recording
            # listen_s: how long to wait for a voice; then record until end_silence_s of quiet, at most talk_s.
            run.prompt["talk_s"] = self.cfg.conversation_talk_s
            run.prompt["end_silence_s"] = self.cfg.conversation_end_silence_s
        self.conn.execute("UPDATE incidents SET current_prompt_id = ? WHERE id = ?", (prompt_id, run.incident_id))
        self._log(run.incident_id, "question", sentence,
                  {"prompt_id": prompt_id, "say": sentence, "listen_s": run.prompt["listen_s"],
                   **({"answer_with": answer_with} if answer_with else {})})
        self.to_phone(run.elder_id, "prompt", run.prompt)

    def _emit(self, event: str, data: dict) -> None:
        for queue in list(self.dashboard_queues):
            queue.put_nowait((event, data))

    def _emit_incident(self, run: Run, change: str) -> None:
        self._emit("incident", {"id": run.incident_id, "elder_id": run.elder_id, "state": run.state, "change": change})

    def _emit_incident_id(self, incident_id: str, change: str) -> None:
        row = self.conn.execute("SELECT elder_id, state FROM incidents WHERE id = ?", (incident_id,)).fetchone()
        if row:
            self._emit("incident", {"id": incident_id, "elder_id": row["elder_id"], "state": row["state"], "change": change})

    def _emit_elder(self, elder_id: str) -> None:
        self._emit("elder", {"id": elder_id, "status": self.elder_status(elder_id),
                             "last_movement": self.last_movement_view(elder_id)})

    def _changed(self) -> None:
        for listener in list(self.listeners):
            try:
                listener()
            except Exception:  # noqa: BLE001
                log.exception("A change listener failed")

    # ------------------------------------------------------------------ helpers

    def open_run(self, elder_id: str) -> Run | None:
        for run in self.runs.values():
            if run.elder_id == elder_id:
                return run
        return None

    def _seconds_to_next_timer(self, run: Run) -> float:
        if not run.timers:
            return 1
        return max(1.0, (min(run.timers.values()) - self.now()).total_seconds())

    def _new_incident_id(self) -> str:
        row = self.conn.execute(
            "SELECT MAX(CAST(SUBSTR(id, 5) AS INTEGER)) FROM incidents WHERE id LIKE 'inc-%'"
        ).fetchone()
        return f"inc-{(row[0] or 0) + 1:04d}"

    def _log(self, incident_id: str, kind: str, text: str, data: dict | None = None) -> None:
        self.conn.execute(
            "INSERT INTO incident_events (incident_id, at, kind, text, data_json) VALUES (?, ?, ?, ?, ?)",
            (incident_id, iso(self.now()), kind, text, dumps(data) if data is not None else None),
        )
        log.info("%s  %-9s %s", incident_id, kind, text)

    def _flags(self, incident_id: str) -> list[str]:
        row = self.conn.execute("SELECT flags FROM incidents WHERE id = ?", (incident_id,)).fetchone()
        return loads(row["flags"], []) if row else []

    def _add_flag(self, incident_id: str, flag: str) -> None:
        flags = self._flags(incident_id)
        if flag not in flags:
            flags.append(flag)
            self.conn.execute("UPDATE incidents SET flags = ? WHERE id = ?", (dumps(flags), incident_id))

    def _save(self, run: Run) -> None:
        self.conn.execute("UPDATE incidents SET hub_json = ? WHERE id = ?", (run.to_json(), run.incident_id))
