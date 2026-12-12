"""The simulated elders (SIM-1): 15 fictional elders with 60 days of movement in 4 rooms,
incidents, visits and visit suggestions, written into the same tables as the live system.
Every elder that is not in config/seed.json is simulated, and the dashboard labels them.

The movement covers up to the end of today; the API never shows minutes after now, so the
day fills in as time passes. The server makes the data again when it starts on a new day.
Names, numbers and addresses are fictional; phone numbers are placeholders that are never called."""
from __future__ import annotations

import hashlib
import logging
import random
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

from . import insights as ins
from .clock import iso
from .db import dumps, transaction

if TYPE_CHECKING:  # pragma: no cover
    from .hub import Hub

log = logging.getLogger("keplesafe.sim")
DAYS = 60
PREFIX = "e-s"
STAFF = ("Amy Chen", "Jason Lee", "Grace Wu")
HOSPITAL = ("Hospital line", "Hospital", "+886900000199")
ROOM_KEYS = {"bedroom": "bed", "bathroom": "bath", "kitchen": "kit", "living_room": "liv"}


@dataclass
class Person:
    n: int
    name: str
    age: int
    district: str
    house: int
    notes: str
    family: tuple[str, str]
    case: str | None
    last_visit_days_ago: int
    wake: float
    sleep: float
    activity: float
    incident_rate: float
    rng: random.Random = field(default_factory=random.Random)

    @property
    def id(self) -> str:
        return f"{PREFIX}{self.n:02d}"

    def room(self, name: str) -> str:
        return f"r-s{self.n:02d}-{ROOM_KEYS[name]}"

    def radar(self, name: str) -> str:
        return f"radar-s{self.n:02d}-{ROOM_KEYS[name]}"


PEOPLE = [
    Person(1, "Chen Wei-ming", 82, "North", 28, "Diabetic. Morning walks.", ("Chen Yu-ting", "Daughter"), None, 9, 6, 22, 1.1, 0.10),
    Person(2, "Huang Shu-fen", 85, "East", 7, "Hip replacement in 2024.", ("Huang Chien-ming", "Son"), "escalated_fall", 18, 7, 22, 0.9, 0.10),
    Person(3, "Chang Chih-hao", 79, "Xiangshan", 41, "Lives alone since 2025.", ("Chang Ya-wen", "Daughter"), "declining", 14, 6, 23, 1.0, 0.10),
    Person(4, "Kao Li-hua", 74, "North", 3, "Hearing aid in the left ear.", ("Kao Ming-hsun", "Son"), None, 6, 7, 23, 1.15, 0.10),
    Person(5, "Li Ya-ting", 88, "East", 56, "Mild memory problems.", ("Li Pei-shan", "Niece"), "restless_nights", 16, 6, 21, 0.85, 0.10),
    Person(6, "Wang Kuo-hua", 91, "Xiangshan", 19, "Walks with a cane.", ("Wang Shu-hui", "Daughter"), "accepted_visit", 22, 7, 21, 0.8, 0.12),
    Person(7, "Wu Hsiu-lan", 83, "North", 64, "Takes a diuretic in the evening.", ("Wu Chia-hao", "Son"), "night_bathroom", 11, 6, 22, 0.95, 0.10),
    Person(8, "Liu Chun-mei", 77, "East", 9, "Active, gardens every morning.", ("Liu Kai-wen", "Son"), None, 4, 6, 22, 1.2, 0.08),
    Person(9, "Tsai Ming-te", 86, "Xiangshan", 33, "Heart condition. Naps after lunch.", ("Tsai Hsin-yi", "Daughter"), "inactive", 8, 7, 22, 0.9, 0.10),
    Person(10, "Yang Li-chu", 80, "North", 15, "Uses a walker.", ("Yang Tsung-han", "Son"), None, 19, 6, 22, 1.0, 0.10),
    Person(11, "Hsu Wen-hsiung", 76, "East", 72, "Sits down heavily, which the radar sees as fast movement.", ("Hsu Ya-ling", "Daughter"), "false_alarms", 13, 6, 23, 1.1, 0.08),
    Person(12, "Cheng Pao-yu", 89, "Xiangshan", 5, "Family lives in Taichung.", ("Cheng Wei-lun", "Son"), "nobody_reached", 10, 7, 21, 0.85, 0.10),
    Person(13, "Hsieh Mei-chu", 81, "North", 47, "The kitchen radar was moved in November.", ("Hsieh Chun-hung", "Son"), "sensor_offline", 7, 6, 22, 1.0, 0.09),
    Person(14, "Kuo Chien-hung", 84, "East", 21, "Prefers visits in the afternoon.", ("Kuo Shu-ping", "Daughter"), "overdue", 41, 7, 23, 1.0, 0.09),
    Person(15, "Lai Shu-chen", 72, "North", 38, "Recently moved in.", ("Lai Po-han", "Son"), None, 3, 6, 23, 1.15, 0.08),
]

ANSWERS = {
    "ok": ["I'm OK", "I'm fine", "No, I didn't fall", "I'm alright, I just sat down", "I'm OK, thank you"],
    "fell_ok": ["I fell, but I'm OK", "I fell, I'm fine"],
    "help": ["Help", "Help me", "It hurts", "I'm not OK", "Help, I can't get up"],
}
NOTES = {
    "real_fall": ["Daughter found her on the floor. No injury.", "Fell in the bathroom. Bruised hip, treated at home.",
                  "Neighbor helped him up. Family visited in the evening."],
    "not_a_fall": ["Was in the garden and did not hear the phone.", "Dropped into the sofa. The phone was in another room."],
}


def needs_data(hub: "Hub", now: datetime) -> bool:
    """True when there are no simulated elders yet, or their movement ends before today."""
    row = hub.conn.execute(
        "SELECT MAX(minute_start) FROM activity_minutes WHERE elder_id LIKE ?", (PREFIX + "%",)
    ).fetchone()[0]
    return row is None or row < ins.iso_s(ins.day_start(ins.today_of(now)))


def clear(hub: "Hub") -> None:
    like = PREFIX + "%"
    with transaction(hub.conn):
        c = hub.conn
        c.execute("DELETE FROM calls WHERE incident_id IN (SELECT id FROM incidents WHERE elder_id LIKE ?)", (like,))
        c.execute("DELETE FROM fall_events WHERE incident_id IN (SELECT id FROM incidents WHERE elder_id LIKE ?)", (like,))
        c.execute("DELETE FROM incident_events WHERE incident_id IN (SELECT id FROM incidents WHERE elder_id LIKE ?)", (like,))
        c.execute("DELETE FROM incidents WHERE elder_id LIKE ?", (like,))
        c.execute("DELETE FROM reports WHERE elder_id LIKE ?", (like,))
        c.execute("DELETE FROM visits WHERE elder_id LIKE ?", (like,))
        c.execute("DELETE FROM visit_suggestions WHERE elder_id LIKE ?", (like,))
        c.execute("DELETE FROM elders WHERE id LIKE ?", (like,))  # cascades to rooms, devices, contacts, minutes, signals


def generate(hub: "Hub", now: datetime, seed: int = 7) -> int:
    """Writes the simulated elders. Returns how many."""
    clear(hub)
    _seq[0] = 0
    today = ins.today_of(now)
    first = today - timedelta(days=DAYS - 1)
    created = ins.day_start(first - timedelta(days=30))
    with transaction(hub.conn):
        for p in PEOPLE:
            p.rng = random.Random(f"{seed}-{p.n}-{today.isoformat()}")
            _write_elder(hub, p, created, today)
            _write_movement(hub, p, first, today, now)
            _write_incidents(hub, p, first, today, now)
    with transaction(hub.conn):
        for p in PEOPLE:
            _write_suggestion(hub, p, now)
    log.info("Made %d simulated elders with %d days of data", len(PEOPLE), DAYS)
    return len(PEOPLE)


def ensure(hub: "Hub", now: datetime, force: bool = False) -> bool:
    if force or needs_data(hub, now):
        generate(hub, now)
        return True
    return False


# ---------------------------------------------------------------- elders, rooms, devices, contacts, visits

def _write_elder(hub: "Hub", p: Person, created: datetime, today: date) -> None:
    c = hub.conn
    address = f"No. {p.house}, Lane {p.house % 9 + 2}, Zhongzheng Rd, {p.district} Dist., Hsinchu"
    c.execute(
        "INSERT INTO elders (id, name, age, address, notes, visit_interval_days, created_at) VALUES (?, ?, ?, ?, ?, 30, ?)",
        (p.id, p.name, p.age, address, p.notes, iso(created)),
    )
    for name in ins.ROOM_ORDER:
        c.execute("INSERT INTO rooms (id, elder_id, room_name) VALUES (?, ?, ?)", (p.room(name), p.id, name))
        c.execute("INSERT INTO devices (id, kind, elder_id, room_id, secret_hash) VALUES (?, 'radar', ?, ?, ?)",
                  (p.radar(name), p.id, p.room(name), _never(p.radar(name))))
    c.execute("INSERT INTO devices (id, kind, elder_id, room_id, secret_hash) VALUES (?, 'phone', ?, NULL, ?)",
              (f"phone-s{p.n:02d}", p.id, _never(f"phone-s{p.n:02d}")))
    c.execute("INSERT INTO contacts (id, elder_id, name, relation, phone, role) VALUES (?, ?, ?, ?, ?, 'hospital')",
              (f"c-s{p.n:02d}-h", p.id, *HOSPITAL))
    c.execute("INSERT INTO contacts (id, elder_id, name, relation, phone, role) VALUES (?, ?, ?, ?, ?, 'family')",
              (f"c-s{p.n:02d}-f", p.id, p.family[0], p.family[1], f"+8869002{p.n:02d}{p.n % 10}01"))
    last = today - timedelta(days=p.last_visit_days_ago)
    for k, d in enumerate((last - timedelta(days=30), last)):
        c.execute("INSERT INTO visits (id, elder_id, date, visitor, type, notes) VALUES (?, ?, ?, ?, 'care', ?)",
                  (f"v-s{p.n:02d}{k}", p.id, d.isoformat(), STAFF[(p.n + k) % 3], "Routine visit."))


def _never(device_id: str) -> str:
    """A secret hash no key matches: simulated devices never call the API."""
    return hashlib.sha256(f"simulated:{device_id}:{random.random()}".encode()).hexdigest()


# ---------------------------------------------------------------- movement

def _write_movement(hub: "Hub", p: Person, first: date, today: date, now: datetime) -> None:
    rng = p.rng
    moves: dict[str, set[datetime]] = {name: set() for name in ins.ROOM_ORDER}
    for i in range(DAYS):
        d = first + timedelta(days=i)
        back = (today - d).days  # 0 = today
        factor = p.activity * rng.uniform(0.9, 1.1)
        if p.case == "declining" and back <= 5 and (back in (0, 1, 2, 4) or back == 5 and rng.random() < 0.3):
            factor *= rng.uniform(0.5, 0.62)
        if p.case == "accepted_visit" and back in (2, 4):
            factor *= 0.6
        wake = p.wake + rng.gauss(0, 0.25)
        sleep = p.sleep + rng.gauss(0, 0.25)
        for h in range(24):
            hour_start = ins.at(d, h)
            if not (wake <= h + 0.5 < sleep):
                continue
            total = max(0, min(55, int(rng.gauss(24, 6) * factor * (0.45 if h in (13, 14) else 1))))
            weights = _weights(h, wake)
            for _ in range(total):
                room = rng.choices(ins.ROOM_ORDER, weights=[weights[r] for r in ins.ROOM_ORDER])[0]
                moves[room].add(hour_start + timedelta(minutes=rng.randrange(60)))
        # The night that starts this evening: bathroom trips and, rarely, bedroom movement.
        night = 7 - back  # 0..6 for the last 7 nights (the evenings of today-7 ... today-1)
        trips = _poisson(rng, 0.8)
        if p.case == "night_bathroom" and night in (0, 2, 3, 5):
            trips = rng.randint(3, 4)
        for _ in range(trips):
            start = ins.at(d, 22) + timedelta(minutes=rng.randrange(8 * 60 - 10))
            for k in range(rng.randint(2, 5)):
                moves["bathroom"].add(start + timedelta(minutes=k))
        restless = p.case == "restless_nights" and night in (0, 1, 3, 4, 6)
        if restless or rng.random() < 0.05:
            n_min = rng.randint(8, 18) if restless else rng.randint(1, 3)
            for _ in range(n_min):
                moves["bedroom"].add(ins.at(d + timedelta(days=1), 0, 30) + timedelta(minutes=rng.randrange(4 * 60)))
    end = ins.day_start(today + timedelta(days=1))
    if p.case == "inactive":  # still since at most 4.5 h ago, for the rest of the day
        still_from = max(ins.at(today, 7), now - timedelta(hours=4, minutes=30))
        for room in moves:
            moves[room] = {m for m in moves[room] if not (still_from <= m < ins.at(today, 22))}
    if p.case == "sensor_offline":  # the kitchen radar went silent 30 h ago
        silent = now - timedelta(hours=30)
        moves["kitchen"] = {m for m in moves["kitchen"] if m < silent}
        hub.conn.execute("UPDATE devices SET last_seen_at = ? WHERE id = ?", (iso(silent), p.radar("kitchen")))
    rows = [(p.room(room), ins.iso_s(m), p.id) for room, ms in moves.items() for m in ms if ins.day_start(first) <= m < end]
    hub.conn.executemany(
        "INSERT OR IGNORE INTO activity_minutes (room_id, minute_start, elder_id, moving) VALUES (?, ?, ?, 1)", rows
    )


def _weights(h: int, wake: float) -> dict[str, float]:
    if h < wake + 1:
        return {"bedroom": 0.35, "bathroom": 0.35, "kitchen": 0.25, "living_room": 0.05}
    if h in (7, 8, 12, 18):
        return {"bedroom": 0.05, "bathroom": 0.1, "kitchen": 0.6, "living_room": 0.25}
    if h in (13, 14):
        return {"bedroom": 0.5, "bathroom": 0.1, "kitchen": 0.05, "living_room": 0.35}
    if h >= 20:
        return {"bedroom": 0.25, "bathroom": 0.15, "kitchen": 0.05, "living_room": 0.55}
    return {"bedroom": 0.15, "bathroom": 0.1, "kitchen": 0.15, "living_room": 0.6}


def _poisson(rng: random.Random, lam: float) -> int:
    k, p, limit = 0, 1.0, 2.718281828 ** -lam
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


# ---------------------------------------------------------------- incidents

_seq = [0]


def _write_incidents(hub: "Hub", p: Person, first: date, today: date, now: datetime) -> None:
    rng = p.rng
    plans: list[tuple[date, str]] = []
    for i in range(DAYS - 1):
        if rng.random() < p.incident_rate:
            kind = rng.choices(["closed_ok", "family_only", "help", "silence", "staff_closed"], [70, 15, 3, 3, 9])[0]
            plans.append((first + timedelta(days=i), kind))
    if p.case == "false_alarms":
        plans += [(today - timedelta(days=b), "closed_ok") for b in (1, 2, 4, 6)]
    if p.case == "escalated_fall":
        plans.append((today - timedelta(days=2), "help"))
    if p.case == "nobody_reached":
        plans.append((today - timedelta(days=5), "nobody"))
    if p.n in (1, 8) and now - ins.at(today, 8) > timedelta(hours=1):  # something happened today too
        plans.append((today, "closed_ok"))
    for d, kind in plans:
        latest = min(ins.at(d, 21), now - timedelta(minutes=30)) if d == today else ins.at(d, 21)
        earliest = ins.at(d, 8)
        if latest <= earliest:
            continue
        t0 = earliest + timedelta(seconds=rng.randrange(int((latest - earliest).total_seconds())))
        room = rng.choices(ins.ROOM_ORDER, [30, 35, 15, 20])[0]
        if p.case == "false_alarms" and kind == "closed_ok":
            room = "living_room"
        _incident(hub, p, t0, room, kind)


def _incident(hub: "Hub", p: Person, fall_at: datetime, room: str, kind: str) -> None:
    rng, c = p.rng, hub.conn
    _seq[0] += 1
    iid = f"inc-s{_seq[0]:04d}"
    opened = fall_at + timedelta(seconds=2)
    t = opened
    events: list[tuple[datetime, str, str, dict | None]] = []
    room_words = room.replace("_", " ")

    def ev(after_s: float, kind_: str, text: str, data: dict | None = None) -> datetime:
        nonlocal t
        t = t + timedelta(seconds=after_s)
        events.append((t, kind_, text, data))
        return t

    ev(0, "detection", f"Fall detected in the {room_words}", {"event_id": f"{p.radar(room)}-{_seq[0]}", "device_id": p.radar(room)})
    ev(0.4, "question", "Possible fall detected. Are you OK? Say 'I'm OK', or say 'Help'.", {"prompt_id": f"p-s{_seq[0]}-1"})
    state, outcome, resolution, note, flags, calls = "closed", "closed_ok", None, None, [], []
    resolver = rng.choice(STAFF)
    if kind in ("closed_ok", "staff_closed"):
        said = rng.choice(ANSWERS["ok"])
        ev(rng.uniform(5, 20), "answer", f'"{said}"', {"text": said, "class": "ok", "confidence": 0.9, "source": "app"})
        if kind == "staff_closed":
            state, outcome, resolution = "resolved", "open", "not_a_fall"
            note = rng.choice(NOTES["not_a_fall"])
            ev(rng.uniform(20, 50), "resolve", f"Resolved by {resolver}: not a fall. {note}", {"resolution": resolution, "note": note})
        else:
            ev(0.2, "decision", "They say they are OK: waiting up to 1 min for movement (the radar has seen no movement since the fall)",
               {"from": "asking", "to": "move_check", "reason": "ok"})
            ev(0.1, "say", "OK. I will keep watching for a few minutes.")
            ev(rng.uniform(8, 40), "detection", f"The radar saw movement in the {room_words}", {"device_id": p.radar(room)})
            ev(0.2, "decision", "Movement seen after \"I'm OK\": closed as not a fall", {"from": "move_check", "to": "closed", "reason": "moved"})
            ev(0.1, "say", "Thank you. I will keep watching over you.")
    elif kind == "family_only":
        said = rng.choice(ANSWERS["fell_ok"])
        ev(rng.uniform(5, 15), "answer", f'"{said}"', {"text": said, "class": "fell_ok", "confidence": 0.9, "source": "app"})
        ev(0.2, "decision", "They fell but say they are OK: asking whether they can get up", {"from": "asking", "to": "get_up", "reason": "fell_ok"})
        ev(0.2, "question", "Can you get up by yourself? Say 'Yes' or 'No'.", {"prompt_id": f"p-s{_seq[0]}-2"})
        ev(rng.uniform(4, 10), "answer", '"Yes"', {"text": "Yes", "class": "yes", "confidence": 0.9, "source": "app"})
        ev(0.2, "decision", "They say they can get up: waiting up to 60 s for movement (the radar has seen no movement since the fall)",
           {"from": "get_up", "to": "move_check", "reason": "got_up"})
        ev(rng.uniform(5, 30), "detection", f"The radar saw movement in the {room_words}", {"device_id": p.radar(room)})
        ev(0.2, "decision", "Movement seen after they said they can get up: closed, and the family is called",
           {"from": "move_check", "to": "closed", "reason": "got_up"})
        ev(0.1, "say", "OK. I will let your family know.")
        outcome = "family_only"
        calls = [("family", "family_only", ["completed"])]
    else:  # help, silence, nobody: escalated, then staff resolve it
        if kind == "help":
            said = rng.choice(ANSWERS["help"])
            ev(rng.uniform(4, 12), "answer", f'"{said}"', {"text": said, "class": "help", "confidence": 0.88, "source": "app"})
            reason = "They asked for help"
        else:
            ev(30, "decision", "No clear answer yet: asking again", {"from": "asking", "to": "asking", "reason": "reminder"})
            ev(0.1, "question", "I did not hear you. If you are OK, say 'I'm OK'. If you need help, say 'Help'.", {"prompt_id": f"p-s{_seq[0]}-2"})
            t = opened + timedelta(seconds=60)
            reason = "They did not answer for 1 minute"
        ev(0.1, "decision", f"Escalated: {reason[0].lower() + reason[1:]}", {"from": "asking", "to": "escalated", "reason": reason})
        ev(0.1, "say", "I am calling the hospital and your family now. Please stay still.")
        state, outcome = "resolved", "escalated"
        if kind == "nobody":
            calls = [("hospital", "escalation", ["no-answer"] * 3), ("family", "escalation", ["no-answer"] * 3)]
            flags = ["nobody_reached"]
        else:
            calls = [("hospital", "escalation", ["completed"]),
                     ("family", "escalation", ["no-answer", "completed"] if rng.random() < 0.3 else ["completed"])]
        resolution = "real_fall" if kind != "silence" or rng.random() < 0.5 else "not_a_fall"
        note = rng.choice(NOTES[resolution])
    # Calls, with their own timeline entries.
    call_rows = []
    for role, purpose, outcomes in calls:
        contact = f"c-s{p.n:02d}-{'h' if role == 'hospital' else 'f'}"
        who = HOSPITAL[0] if role == "hospital" else f"{p.family[0]} ({p.family[1].lower()})"
        start = t + timedelta(seconds=0.2)
        for attempt, result in enumerate(outcomes, start=1):
            ring = rng.uniform(5, 9) if result == "completed" else 25
            answered = start + timedelta(seconds=ring) if result == "completed" else None
            ended = start + timedelta(seconds=ring + (40 if result == "completed" else 0))
            call_rows.append((contact, purpose, attempt, result, start, answered, ended))
            events.append((start, "call", f"{who}: calling (attempt {attempt})", {"role": role, "status": "queued", "purpose": purpose}))
            words = "connected" if result == "completed" else "no answer"
            events.append(((answered or ended), "call", f"{who}: {words} (attempt {attempt})", {"role": role, "status": result, "purpose": purpose}))
            start = ended + timedelta(seconds=2 * attempt)
    end_t = max([e[0] for e in events] + [r[6] for r in call_rows])
    if flags:
        events.append((end_t + timedelta(seconds=0.1), "decision", "Nobody was reached: the phone sounds its alarm", {"reason": "nobody_reached"}))
    if outcome == "escalated":
        resolved_at = end_t + timedelta(minutes=rng.randint(15, 70))
        events.append((resolved_at, "resolve", f"Resolved by {resolver}: {resolution.replace('_', ' ')}. {note}",
                       {"resolution": resolution, "note": note}))
        end_t = resolved_at
    events.sort(key=lambda e: e[0])
    closed_at = end_t if state in ("closed", "resolved") else None
    c.execute(
        """INSERT INTO incidents (id, elder_id, room_id, state, outcome, resolution, resolution_note, resolved_by, opened_at,
             closed_at, flags) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (iid, p.id, p.room(room), state, outcome, resolution, note, resolver if resolution else None,
         iso(opened), iso(closed_at) if closed_at else None, dumps(flags)),
    )
    c.execute("INSERT INTO fall_events (event_id, device_id, incident_id, at) VALUES (?, ?, ?, ?)",
              (f"{p.radar(room)}-sim-{_seq[0]}", p.radar(room), iid, iso(fall_at)))
    c.executemany("INSERT INTO incident_events (incident_id, at, kind, text, data_json) VALUES (?, ?, ?, ?, ?)",
                  [(iid, iso(a), k, txt, dumps(d) if d else None) for a, k, txt, d in events])
    c.executemany(
        """INSERT INTO calls (incident_id, contact_id, purpose, attempt, status, started_at, answered_at, ended_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        [(iid, ct, pu, at_, st, iso(s), iso(a) if a else None, iso(e)) for ct, pu, at_, st, s, a, e in call_rows],
    )


# ---------------------------------------------------------------- visit suggestions

def _write_suggestion(hub: "Hub", p: Person, now: datetime) -> None:
    """What the fallback rules conclude today, so every tile has a suggestion before the analyst
    agent's first run. The "accepted_visit" elder gets a suggestion staff already accepted."""
    signals = ins.compute_signals(hub, p.id, now)
    if p.case == "accepted_visit":
        low = next(s for s in signals if s["signal"] == "low_activity_days")
        made = now - timedelta(days=1, hours=2)
        visit_by = (ins.today_of(now) + timedelta(days=2)).isoformat()
        hub.conn.execute(
            """INSERT INTO visit_suggestions (id, elder_id, created_at, source, model, visit_needed, visit_by, urgency,
                 reasons_json, confidence, status, reviewer, reviewed_at, review_note, final_date)
               VALUES (?, ?, ?, 'analyst_agent', ?, 1, ?, 'medium', ?, 0.7, 'accepted', 'Grace Wu', ?, ?, ?)""",
            (ins.next_id(hub, "visit_suggestions", "vs-"), p.id, iso(made), hub.cfg.openrouter_model_analyst or None,
             visit_by, dumps([{"finding": f"Active time below 70% of the 14-day average on {low['value']} of the last 5 days",
                               "evidence": {k: low[k] for k in ("signal", "value", "baseline", "window_days")}}]),
             iso(made + timedelta(hours=3)), "Agreed: sounded tired on the phone.", visit_by),
        )
        return
    result = ins.rules_suggestion(signals, now)
    ins.store_suggestion(hub, p.id, result, "rules", None, now - timedelta(minutes=5))
