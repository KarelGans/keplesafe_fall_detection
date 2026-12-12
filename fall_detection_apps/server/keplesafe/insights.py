"""What the numbers say about each elder: movement per hour and per room, nights, active time,
incident statistics, the daily visit signals (VIS-1), the next visit (VIS-5) and the tile
status. Shared by the dashboard API, the analyst agent and the simulated elders.

Definitions follow docs/REQUIREMENTS.md §8 and docs/ERD.md §3.10–3.13."""
from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING

from . import clock
from .clock import iso, parse
from .db import dumps, loads

if TYPE_CHECKING:  # pragma: no cover
    from .hub import Hub

ROOM_ORDER = ("bedroom", "bathroom", "kitchen", "living_room")
STATUS_RANK = {"nobody_reached": 0, "emergency": 1, "asking": 2, "sensor_offline": 3, "inactive": 4, "ok": 5}
OPEN_STATES = ("asking", "get_up", "move_check", "escalated")
BATHROOM_GAP_MIN = 10  # a night bathroom visit ends after 10 minutes without movement there
INACTIVE_HOURS = 4  # ANA-4: no movement for 4 h between 07:00 and 22:00
DAY_START_H, DAY_END_H = 7, 22

# The signals (ERD §3.11): what each one means, when the fallback rules act, and how soon.
SIGNALS = {
    "low_activity_days": ("Days in the last 5 with active time below 70% of the 14-day average", ">= 3", 3),
    "deep_night_bedroom_nights": ("Nights in the last 7 with bedroom movement between 00:00 and 05:00",
                                  ">= 3, when the baseline is <= 1", 7),
    "night_bathroom_high_nights": ("Nights in the last 7 with at least twice the usual number of night bathroom visits",
                                   ">= 3", 7),
    "false_alarms_7d": ("False alarms in the last 7 days", ">= 3", 7),
    "escalations_since_visit": ("Escalated incidents since the last visit", ">= 1", 2),
    "inactivity_alerts_since_visit": ("Days since the last visit with no movement for 4 hours or more between 07:00 and 22:00",
                                      ">= 1", 2),
    "device_offline_hours": ("Hours the longest-silent radar or phone has been offline", "> 24", 1),
}


# ---------------------------------------------------------------- time helpers

def day_start(d: date) -> datetime:
    return datetime.combine(d, time(0, 0), tzinfo=clock.tz())


def at(d: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(d, time(0, 0), tzinfo=clock.tz()) + timedelta(hours=hour, minutes=minute)


def iso_s(dt: datetime) -> str:
    """Second precision, the format of activity_minutes.minute_start."""
    return dt.astimezone(clock.tz()).replace(microsecond=0).isoformat(timespec="seconds")


def today_of(now: datetime) -> date:
    return now.astimezone(clock.tz()).date()


# ---------------------------------------------------------------- elders, rooms, devices

def live_ids(hub: "Hub") -> set[str]:
    return hub.seed.live_elder_ids


def is_simulated(hub: "Hub", elder_id: str) -> bool:
    return elder_id not in hub.seed.live_elder_ids


def elder_row(hub: "Hub", elder_id: str):
    return hub.conn.execute("SELECT * FROM elders WHERE id = ?", (elder_id,)).fetchone()


def all_elder_ids(hub: "Hub") -> list[str]:
    return [r["id"] for r in hub.conn.execute("SELECT id FROM elders ORDER BY id").fetchall()]


def rooms(hub: "Hub", elder_id: str) -> list[dict]:
    rows = hub.conn.execute("SELECT id, room_name FROM rooms WHERE elder_id = ?", (elder_id,)).fetchall()
    return sorted(({"id": r["id"], "room_name": r["room_name"]} for r in rows), key=lambda r: ROOM_ORDER.index(r["room_name"]))


def device_online(hub: "Hub", row, now: datetime) -> bool:
    """Live devices: what the hub saw. Simulated devices have no last_seen_at and count as
    online, except a planted silent one, whose last_seen_at is old."""
    if not is_simulated(hub, row["elder_id"]):
        return bool((hub.radar_online if row["kind"] == "radar" else hub.phone_online).get(row["id"]))
    if row["last_seen_at"] is None:
        return True
    limit = hub.timers.radar_offline_s if row["kind"] == "radar" else hub.timers.phone_offline_s
    return (now - parse(row["last_seen_at"])).total_seconds() <= limit


def devices(hub: "Hub", elder_id: str):
    return hub.conn.execute("SELECT * FROM devices WHERE elder_id = ? ORDER BY id", (elder_id,)).fetchall()


# ---------------------------------------------------------------- movement

def moving_minutes(hub: "Hub", elder_id: str, start: datetime, end: datetime) -> list[tuple[str, str, datetime]]:
    """(room_id, room_name, minute) for every minute with movement in [start, end)."""
    rows = hub.conn.execute(
        """SELECT m.room_id, r.room_name, m.minute_start FROM activity_minutes m JOIN rooms r ON r.id = m.room_id
           WHERE m.elder_id = ? AND m.moving = 1 AND m.minute_start >= ? AND m.minute_start < ? ORDER BY m.minute_start""",
        (elder_id, iso_s(start), iso_s(end)),
    ).fetchall()
    return [(r["room_id"], r["room_name"], parse(r["minute_start"])) for r in rows]


def active_by_day(hub: "Hub", elder_id: str, first: date, last: date, now: datetime) -> dict[date, int]:
    """Minutes with movement per day, summed over rooms (§8 "active time"), never past now."""
    end = min(day_start(last + timedelta(days=1)), now)
    rows = hub.conn.execute(
        """SELECT substr(minute_start, 1, 10) AS d, COUNT(*) AS n FROM activity_minutes
           WHERE elder_id = ? AND moving = 1 AND minute_start >= ? AND minute_start < ? GROUP BY d""",
        (elder_id, iso_s(day_start(first)), iso_s(end)),
    ).fetchall()
    out = {first + timedelta(days=i): 0 for i in range((last - first).days + 1)}
    for r in rows:
        out[date.fromisoformat(r["d"])] = r["n"]
    return out


def movement_day(hub: "Hub", elder_id: str, day: date, room: str, now: datetime) -> dict:
    """§4.3: minutes with movement per hour and room. Hours not reached yet are null."""
    rs = rooms(hub, elder_id)
    if room != "all":
        rs = [r for r in rs if r["id"] == room]
    counts: dict[tuple[str, int], int] = {}
    for room_id, _, minute in moving_minutes(hub, elder_id, day_start(day), min(day_start(day + timedelta(days=1)), now)):
        key = (room_id, minute.hour)
        counts[key] = counts.get(key, 0) + 1
    hours = []
    for h in range(24):
        future = at(day, h) > now
        hours.append({"hour": h, "minutes": {r["id"]: (None if future else counts.get((r["id"], h), 0)) for r in rs}})
    return {"date": day.isoformat(), "rooms": rs, "hours": hours}


def movement_today_tile(hub: "Hub", elder_id: str, now: datetime) -> list[int | None]:
    """24 values: distinct minutes with movement in any room, per hour; null for hours to come."""
    day = today_of(now)
    minutes: dict[int, set] = {}
    for _, _, minute in moving_minutes(hub, elder_id, day_start(day), now):
        minutes.setdefault(minute.hour, set()).add(minute)
    return [None if at(day, h) > now else len(minutes.get(h, ())) for h in range(24)]


def last_movement(hub: "Hub", elder_id: str, now: datetime) -> dict | None:
    row = hub.conn.execute(
        """SELECT r.room_name, m.minute_start FROM activity_minutes m JOIN rooms r ON r.id = m.room_id
           WHERE m.elder_id = ? AND m.moving = 1 AND m.minute_start <= ? ORDER BY m.minute_start DESC LIMIT 1""",
        (elder_id, iso_s(now)),
    ).fetchone()
    live = hub.last_movement.get(elder_id) if not is_simulated(hub, elder_id) else None
    if live and (row is None or live[1] >= parse(row["minute_start"])):
        return {"room_name": live[0], "at": iso(live[1])}
    return {"room_name": row["room_name"], "at": row["minute_start"]} if row else None


def room_last_movement(hub: "Hub", room_id: str, now: datetime) -> str | None:
    row = hub.conn.execute(
        "SELECT MAX(minute_start) FROM activity_minutes WHERE room_id = ? AND moving = 1 AND minute_start <= ?",
        (room_id, iso_s(now)),
    ).fetchone()
    return row[0]


# ---------------------------------------------------------------- nights (ANA-5)

def nights(hub: "Hub", elder_id: str, days: int, now: datetime) -> dict:
    """§4.4b. A night is named after its evening: night D runs from D 22:00 to D+1 06:00; its
    deep night is D+1 00:00–05:00. The last night is the one that ended this morning."""
    today = today_of(now)
    first = today - timedelta(days=days)
    rs = rooms(hub, elder_id)
    out = nights_series(hub, elder_id, first, today - timedelta(days=1), now)
    avg_deep = {r["id"]: round(statistics.fmean([n["deep_night_min"].get(r["id"], 0) for n in out]), 1) if out else 0
                for r in rs}
    return {
        "days": days,
        "rooms": rs,
        "nights": [{"date": n["date"].isoformat(), "deep_night_min": n["deep_night_min"],
                    "night_active_min": n["night_active_min"], "bathroom_visits": n["bathroom_visits"]} for n in out],
        "average": {
            "deep_night_min": avg_deep,
            "night_active_min": round(statistics.fmean([n["night_active_min"] for n in out]), 1) if out else 0,
            "bathroom_visits": round(statistics.fmean([n["bathroom_visits"] for n in out]), 1) if out else 0,
        },
    }


def nights_series(hub: "Hub", elder_id: str, first: date, last: date, now: datetime) -> list[dict]:
    rs = rooms(hub, elder_id)
    mins = moving_minutes(hub, elder_id, at(first, 22), min(at(last + timedelta(days=1), 6), now))
    out = []
    for i in range((last - first).days + 1):
        d = first + timedelta(days=i)
        night_start, night_end = at(d, 22), at(d + timedelta(days=1), 6)
        deep_start, deep_end = at(d + timedelta(days=1), 0), at(d + timedelta(days=1), 5)
        deep = {r["id"]: 0 for r in rs}
        active = 0
        bath: list[datetime] = []
        for room_id, room_name, minute in mins:
            if night_start <= minute < night_end:
                active += 1
                if room_name == "bathroom":
                    bath.append(minute)
            if deep_start <= minute < deep_end:
                deep[room_id] = deep.get(room_id, 0) + 1
        visits, previous = 0, None
        for minute in bath:
            if previous is None or (minute - previous).total_seconds() >= BATHROOM_GAP_MIN * 60:
                visits += 1
            previous = minute
        bedroom_deep = sum(v for k, v in deep.items() if any(r["id"] == k and r["room_name"] == "bedroom" for r in rs))
        out.append({"date": d, "deep_night_min": deep, "night_active_min": active, "bathroom_visits": visits,
                    "bedroom_deep_min": bedroom_deep})
    return out


# ---------------------------------------------------------------- incidents

@dataclass
class IncidentFacts:
    id: str
    elder_id: str
    opened_at: datetime
    outcome: str
    state: str
    resolution: str | None
    room_name: str
    flags: list
    said_fell: bool
    answer_s: float | None  # first question to first clear answer
    fall_to_question_s: float | None
    escalation_to_call_s: float | None

    @property
    def confirmed_fall(self) -> bool:
        return self.said_fell or self.resolution == "real_fall"

    @property
    def false_alarm(self) -> bool:
        return self.outcome == "closed_ok" or self.resolution == "not_a_fall"


def incident_facts(hub: "Hub", where: str = "1 = 1", args: tuple = ()) -> list[IncidentFacts]:
    rows = hub.conn.execute(
        f"""SELECT i.id, i.elder_id, i.opened_at, i.outcome, i.state, i.resolution, i.flags, r.room_name,
                   (SELECT MIN(at) FROM fall_events f WHERE f.incident_id = i.id) AS fall_at
            FROM incidents i JOIN rooms r ON r.id = i.room_id WHERE {where} ORDER BY i.opened_at""",
        args,
    ).fetchall()
    if not rows:
        return []
    ids = [r["id"] for r in rows]
    events: dict[str, list] = {i: [] for i in ids}
    for chunk in range(0, len(ids), 500):
        part = ids[chunk:chunk + 500]
        for e in hub.conn.execute(
            f"""SELECT incident_id, at, kind, text, data_json FROM incident_events
                WHERE incident_id IN ({','.join('?' * len(part))}) AND kind IN ('question', 'answer', 'decision')
                ORDER BY id""", part,
        ).fetchall():
            events[e["incident_id"]].append(e)
    calls: dict[str, list] = {i: [] for i in ids}
    for chunk in range(0, len(ids), 500):
        part = ids[chunk:chunk + 500]
        for c in hub.conn.execute(
            f"""SELECT incident_id, answered_at FROM calls WHERE incident_id IN ({','.join('?' * len(part))})
                AND purpose = 'escalation' AND answered_at IS NOT NULL ORDER BY answered_at""", part,
        ).fetchall():
            calls[c["incident_id"]].append(parse(c["answered_at"]))
    out = []
    for r in rows:
        ev = events[r["id"]]
        first_q = next((parse(e["at"]) for e in ev if e["kind"] == "question"), None)
        said_fell, first_clear = False, None
        escalated_at = None
        for e in ev:
            data = loads(e["data_json"], {}) or {}
            if e["kind"] == "answer":
                if data.get("class") == "fell_ok":
                    said_fell = True
                if first_clear is None and data.get("class") not in (None, "unclear"):
                    first_clear = parse(e["at"])
            elif e["kind"] == "decision" and data.get("to") == "escalated" and escalated_at is None:
                escalated_at = parse(e["at"])
        fall_at = parse(r["fall_at"]) if r["fall_at"] else None
        first_call = calls[r["id"]][0] if calls[r["id"]] else None
        out.append(IncidentFacts(
            id=r["id"], elder_id=r["elder_id"], opened_at=parse(r["opened_at"]), outcome=r["outcome"], state=r["state"],
            resolution=r["resolution"], room_name=r["room_name"], flags=loads(r["flags"], []), said_fell=said_fell,
            answer_s=(first_clear - first_q).total_seconds() if first_q and first_clear else None,
            fall_to_question_s=(first_q - fall_at).total_seconds() if first_q and fall_at else None,
            escalation_to_call_s=(first_call - escalated_at).total_seconds() if escalated_at and first_call else None,
        ))
    return out


def median(values: list[float]) -> float | None:
    vals = [v for v in values if v is not None]
    return round(statistics.median(vals), 1) if vals else None


def incident_numbers(facts: list[IncidentFacts]) -> dict:
    return {
        "detections": len(facts),
        "confirmed_falls": sum(f.confirmed_fall for f in facts),
        "false_alarms": sum(f.false_alarm for f in facts),
        "hospital_calls": sum(f.outcome == "escalated" for f in facts),
        "family_only_calls": sum(f.outcome == "family_only" for f in facts),
        "median_answer_s": median([f.answer_s for f in facts]),
    }


def facts_between(hub: "Hub", elder_id: str, start: datetime, end: datetime) -> list[IncidentFacts]:
    return incident_facts(hub, "i.elder_id = ? AND i.opened_at >= ? AND i.opened_at < ?", (elder_id, iso(start), iso(end)))


# ---------------------------------------------------------------- statistics (§4.4)

def stats(hub: "Hub", elder_id: str, period: str, now: datetime) -> dict:
    today = today_of(now)
    n = {"today": 1, "7d": 7, "30d": 30}[period]
    start = day_start(today - timedelta(days=n - 1))
    prev_start = start - timedelta(days=n)
    cur = incident_numbers(facts_between(hub, elder_id, start, now))
    prev = incident_numbers(facts_between(hub, elder_id, prev_start, start))
    out = {"period": period}
    for k in ("detections", "confirmed_falls", "false_alarms", "hospital_calls", "family_only_calls", "median_answer_s"):
        out[k] = {"value": cur[k], "previous": prev[k]}
    active = active_by_day(hub, elder_id, start.date(), today, now)
    if period == "today":
        value = active[today]
    else:
        complete = [v for d, v in active.items() if d < today]
        value = round(statistics.fmean(complete)) if complete else active[today]
    out["active_min_per_day"] = {"value": value, "baseline_14d": baseline_14d(hub, elder_id, today, now)}
    return out


def baseline_14d(hub: "Hub", elder_id: str, before: date, now: datetime) -> int:
    days = active_by_day(hub, elder_id, before - timedelta(days=14), before - timedelta(days=1), now)
    return round(statistics.fmean(days.values())) if days else 0


# ---------------------------------------------------------------- visits (VIS-5)

def last_visit(hub: "Hub", elder_id: str) -> str | None:
    return hub.conn.execute("SELECT MAX(date) FROM visits WHERE elder_id = ?", (elder_id,)).fetchone()[0]


def next_visit(hub: "Hub", elder_id: str, now: datetime) -> dict:
    """The earlier of the routine date and an accepted (or changed) suggestion's date."""
    today = today_of(now)
    e = elder_row(hub, elder_id)
    lv = last_visit(hub, elder_id)
    base = date.fromisoformat(lv) if lv else parse(e["created_at"]).date()
    routine = base + timedelta(days=e["visit_interval_days"])
    when, based_on = routine, "routine"
    plan = hub.conn.execute(
        """SELECT status, final_date FROM visit_suggestions WHERE elder_id = ? AND status IN ('accepted', 'changed')
           AND final_date IS NOT NULL ORDER BY reviewed_at DESC LIMIT 1""", (elder_id,),
    ).fetchone()
    if plan and date.fromisoformat(plan["final_date"]) < when:
        when = date.fromisoformat(plan["final_date"])
        based_on = "accepted_suggestion" if plan["status"] == "accepted" else "changed_by_staff"
    if when < today:
        badge = "overdue"
    elif when <= today + timedelta(days=2):
        badge = "due_2_days"
    elif when <= today + timedelta(days=7):
        badge = "this_week"
    else:
        badge = "scheduled"
    return {"date": when.isoformat(), "badge": badge, "based_on": based_on, "last_visit": lv}


# ---------------------------------------------------------------- status (DSH-2, ANA-4)

def inactive_since(hub: "Hub", elder_id: str, now: datetime) -> datetime | None:
    """ANA-4: between 07:00 and 22:00, no movement for 4 hours. Counts only time the radar was
    reporting: a live radar that started an hour ago has watched for an hour, not since 07:00."""
    today = today_of(now)
    if not (at(today, DAY_START_H + INACTIVE_HOURS) <= now <= at(today, DAY_END_H)):
        return None
    watch_from = at(today, DAY_START_H)
    if not is_simulated(hub, elder_id):
        first = hub.conn.execute(
            "SELECT MIN(minute_start) FROM activity_minutes WHERE elder_id = ? AND minute_start >= ?",
            (elder_id, iso_s(day_start(today))),
        ).fetchone()[0]
        if first is None:
            return None
        watch_from = max(watch_from, parse(first))
    last = hub.conn.execute(
        "SELECT MAX(minute_start) FROM activity_minutes WHERE elder_id = ? AND moving = 1 AND minute_start <= ?",
        (elder_id, iso_s(now)),
    ).fetchone()[0]
    since = max(watch_from, parse(last)) if last else watch_from
    return since if (now - since).total_seconds() >= INACTIVE_HOURS * 3600 else None


def elder_status(hub: "Hub", elder_id: str, now: datetime) -> tuple[str, str | None, str | None]:
    """(status, since, open incident id)."""
    open_row = hub.conn.execute(
        """SELECT id, state, flags, opened_at FROM incidents WHERE elder_id = ?
           AND state IN ('asking', 'get_up', 'move_check', 'escalated') ORDER BY opened_at DESC LIMIT 1""", (elder_id,),
    ).fetchone()
    if open_row:
        if "nobody_reached" in loads(open_row["flags"], []):
            status = "nobody_reached"
        else:
            status = "emergency" if open_row["state"] == "escalated" else "asking"
        return status, open_row["opened_at"], open_row["id"]
    for d in devices(hub, elder_id):
        if d["kind"] == "radar" and not device_online(hub, d, now):
            return "sensor_offline", d["last_seen_at"], None
    since = inactive_since(hub, elder_id, now)
    if since is not None:
        return "inactive", iso(since), None
    return "ok", iso(day_start(today_of(now))), None


# ---------------------------------------------------------------- daily signals (VIS-1)

def _since_visit(hub: "Hub", elder_id: str, now: datetime) -> tuple[datetime, int]:
    lv = last_visit(hub, elder_id)
    start = day_start(date.fromisoformat(lv)) if lv else parse(elder_row(hub, elder_id)["created_at"])
    return start, max(1, (today_of(now) - start.date()).days)


def compute_signals(hub: "Hub", elder_id: str, now: datetime, store: bool = True) -> list[dict]:
    """The VIS-1 signals for today. The window ends with the last complete day (or night);
    "since the last visit" signals include today so far."""
    today = today_of(now)
    out: list[dict] = []

    # Little movement in the house: last 5 complete days against the 14 days before them.
    window = active_by_day(hub, elder_id, today - timedelta(days=5), today - timedelta(days=1), now)
    base_days = active_by_day(hub, elder_id, today - timedelta(days=19), today - timedelta(days=6), now)
    base_avg = statistics.fmean(base_days.values()) if base_days else 0
    low = sum(1 for v in window.values() if base_avg > 0 and v < 0.7 * base_avg)
    out.append({"signal": "low_activity_days", "value": low, "baseline": 0, "window_days": 5})

    # Nights: the last 7 against the 21 before.
    series = nights_series(hub, elder_id, today - timedelta(days=28), today - timedelta(days=1), now)
    recent, before = series[-7:], series[:-7]
    deep_now = sum(1 for n in recent if n["bedroom_deep_min"] > 0)
    deep_base = round(sum(1 for n in before if n["bedroom_deep_min"] > 0) / 3, 1) if before else 0
    out.append({"signal": "deep_night_bedroom_nights", "value": deep_now, "baseline": deep_base, "window_days": 7})
    usual = statistics.fmean([n["bathroom_visits"] for n in before]) if before else 0
    limit = max(3.0, 2 * usual)  # at least 3 visits, so 2 trips on a normal night don't count
    high_now = sum(1 for n in recent if n["bathroom_visits"] >= limit)
    high_base = round(sum(1 for n in before if n["bathroom_visits"] >= limit) / 3, 1) if before else 0
    out.append({"signal": "night_bathroom_high_nights", "value": high_now, "baseline": high_base, "window_days": 7})

    # Incidents.
    week = incident_facts(hub, "i.elder_id = ? AND i.opened_at >= ?", (elder_id, iso(day_start(today - timedelta(days=6)))))
    month = incident_facts(hub, "i.elder_id = ? AND i.opened_at >= ? AND i.opened_at < ?",
                           (elder_id, iso(day_start(today - timedelta(days=34))), iso(day_start(today - timedelta(days=6)))))
    out.append({"signal": "false_alarms_7d", "value": sum(f.false_alarm for f in week),
                "baseline": round(sum(f.false_alarm for f in month) / 4, 1), "window_days": 7})
    since, since_days = _since_visit(hub, elder_id, now)
    escalations = hub.conn.execute(
        "SELECT COUNT(*) FROM incidents WHERE elder_id = ? AND outcome = 'escalated' AND opened_at >= ?",
        (elder_id, iso(since)),
    ).fetchone()[0]
    out.append({"signal": "escalations_since_visit", "value": escalations, "baseline": 0, "window_days": since_days})

    # Inactivity alerts since the visit: days with a 4 h gap between 07:00 and 22:00.
    alerts = 0
    d = since.date()
    while d <= today:
        day_end = min(at(d, DAY_END_H), now)
        if day_end > at(d, DAY_START_H):
            mins = [m for _, _, m in moving_minutes(hub, elder_id, at(d, DAY_START_H), day_end)]
            has_data = bool(mins) if not is_simulated(hub, elder_id) else True
            if has_data:
                points = [at(d, DAY_START_H), *mins, day_end]
                if any((b - a).total_seconds() >= INACTIVE_HOURS * 3600 for a, b in zip(points, points[1:])):
                    alerts += 1
        d += timedelta(days=1)
    out.append({"signal": "inactivity_alerts_since_visit", "value": alerts, "baseline": 0, "window_days": since_days})

    # Devices: how long the longest-silent one has been offline.
    hours = 0.0
    for dev in devices(hub, elder_id):
        if dev["last_seen_at"] and not device_online(hub, dev, now):
            hours = max(hours, (now - parse(dev["last_seen_at"])).total_seconds() / 3600)
    out.append({"signal": "device_offline_hours", "value": round(hours, 1), "baseline": 0, "window_days": since_days})

    for s in out:
        s["value"] = float(s["value"]) if isinstance(s["value"], float) and not s["value"].is_integer() else int(s["value"])
        s["baseline"] = float(s["baseline"]) if isinstance(s["baseline"], float) and not s["baseline"].is_integer() else int(s["baseline"])
    if store:
        with_date = today.isoformat()
        for s in out:
            hub.conn.execute(
                """INSERT INTO daily_signals (elder_id, date, signal, value, baseline, window_days) VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT (elder_id, date, signal) DO UPDATE SET value = excluded.value, baseline = excluded.baseline,
                     window_days = excluded.window_days""",
                (elder_id, with_date, s["signal"], s["value"], s["baseline"], s["window_days"]),
            )
    return out


def fired(sig: dict) -> int | None:
    """VIS-6 fallback rules: the number of days within which to visit, or None."""
    v, b, name = sig["value"], sig["baseline"], sig["signal"]
    if name == "low_activity_days" and v >= 3:
        return 3
    if name == "deep_night_bedroom_nights" and v >= 3 and b <= 1:
        return 7
    if name == "night_bathroom_high_nights" and v >= 3:
        return 7
    if name == "false_alarms_7d" and v >= 3:
        return 7
    if name == "escalations_since_visit" and v >= 1:
        return 2
    if name == "inactivity_alerts_since_visit" and v >= 1:
        return 2
    if name == "device_offline_hours" and v > 24:
        return 1
    return None


def rule_finding(sig: dict) -> str:
    v, b, w = sig["value"], sig["baseline"], sig["window_days"]
    name = sig["signal"]
    if name == "low_activity_days":
        return f"Active time below 70% of the 14-day average on {v} of the last {w} days"
    if name == "deep_night_bedroom_nights":
        return f"Bedroom movement between 00:00 and 05:00 on {v} of the last {w} nights; usually {b} in 7"
    if name == "night_bathroom_high_nights":
        return f"At least twice the usual night bathroom visits on {v} of the last {w} nights"
    if name == "false_alarms_7d":
        return f"{v} false alarms in the last 7 days; usually {b} a week"
    if name == "escalations_since_visit":
        return f"{v} escalated incident{'s' if v != 1 else ''} since the last visit"
    if name == "inactivity_alerts_since_visit":
        return f"{v} day{'s' if v != 1 else ''} since the last visit with no movement for 4 hours or more"
    if name == "device_offline_hours":
        return f"A device has been offline for {v} hours"
    return name


def rules_suggestion(signals: list[dict], now: datetime) -> dict:
    """The fallback rules' conclusion (VIS-6), in the analyst agent's JSON shape (AGT-7)."""
    hits = [(fired(s), s) for s in signals if fired(s) is not None]
    if not hits:
        return {"visit_needed": False, "visit_by": None, "urgency": None, "reasons": [], "confidence": None}
    days = min(d for d, _ in hits)
    urgency = "high" if days <= 2 else "medium" if days <= 3 else "low"
    reasons = [{"finding": rule_finding(s), "evidence": {k: s[k] for k in ("signal", "value", "baseline", "window_days")}}
               for _, s in sorted(hits, key=lambda h: h[0])]
    return {"visit_needed": True, "visit_by": (today_of(now) + timedelta(days=days)).isoformat(), "urgency": urgency,
            "reasons": reasons, "confidence": None}


# ---------------------------------------------------------------- suggestions (VIS-2 to VIS-4)

def suggestion_view(row) -> dict | None:
    if row is None:
        return None
    return {
        "id": row["id"], "source": row["source"], "status": row["status"], "model": row["model"],
        "created_at": row["created_at"], "visit_needed": bool(row["visit_needed"]), "visit_by": row["visit_by"],
        "urgency": row["urgency"], "reasons": loads(row["reasons_json"], []), "confidence": row["confidence"],
        "reviewer": row["reviewer"], "reviewed_at": row["reviewed_at"], "review_note": row["review_note"],
        "final_date": row["final_date"],
    }


def latest_suggestion(hub: "Hub", elder_id: str):
    return hub.conn.execute(
        "SELECT * FROM visit_suggestions WHERE elder_id = ? ORDER BY created_at DESC, id DESC LIMIT 1", (elder_id,)
    ).fetchone()


def next_id(hub: "Hub", table: str, prefix: str) -> str:
    row = hub.conn.execute(
        f"SELECT MAX(CAST(SUBSTR(id, {len(prefix) + 1}) AS INTEGER)) FROM {table} WHERE id LIKE ?", (prefix + "%",)
    ).fetchone()
    return f"{prefix}{(row[0] or 0) + 1:04d}"


def store_suggestion(hub: "Hub", elder_id: str, result: dict, source: str, model: str | None, now: datetime) -> str | None:
    """Saves a conclusion. A new one replaces a pending one (ERD §6 Q3). An accepted or changed
    plan that hasn't passed stays, unless the new result adds a finding or needs an earlier date
    (API.md §4.6b); then nothing new is stored and None is returned."""
    today = today_of(now)
    plan = hub.conn.execute(
        """SELECT * FROM visit_suggestions WHERE elder_id = ? AND status IN ('accepted', 'changed')
           AND final_date IS NOT NULL AND final_date >= ? ORDER BY reviewed_at DESC LIMIT 1""",
        (elder_id, today.isoformat()),
    ).fetchone()
    if plan is not None and result["visit_needed"]:
        old = {r["evidence"]["signal"] for r in loads(plan["reasons_json"], [])}
        new = {r["evidence"]["signal"] for r in result["reasons"]}
        if new <= old and result["visit_by"] and result["visit_by"] >= plan["final_date"]:
            return None
    if plan is not None and not result["visit_needed"]:
        return None
    sid = next_id(hub, "visit_suggestions", "vs-")
    pending = hub.conn.execute(
        "SELECT id FROM visit_suggestions WHERE elder_id = ? AND status = 'pending'", (elder_id,)
    ).fetchone()
    if pending:
        hub.conn.execute(
            """UPDATE visit_suggestions SET status = 'dismissed', reviewer = 'system', reviewed_at = ?, review_note = ?
               WHERE id = ?""", (iso(now), f"Superseded by {sid}", pending["id"]),
        )
    hub.conn.execute(
        """INSERT INTO visit_suggestions (id, elder_id, created_at, source, model, visit_needed, visit_by, urgency,
             reasons_json, confidence, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (sid, elder_id, iso(now), source, model, int(result["visit_needed"]), result["visit_by"],
         result["urgency"] if result["visit_needed"] else None, dumps(result["reasons"]),
         result.get("confidence"), "pending" if result["visit_needed"] else "not_needed"),
    )
    return sid
