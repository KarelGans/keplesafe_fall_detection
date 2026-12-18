"""The dashboard's endpoints on the local port (docs/API.md §4.1–§4.6b, §4.9, §4.10). The incident
endpoints and the live stream are in local_api.py."""
# No `from __future__ import annotations` here: FastAPI must see the body types declared below.
import statistics
from datetime import date, datetime, timedelta

Day = date  # a field named `date` must not share its type's name
from typing import Literal

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import insights as ins
from . import views
from .analyst import Analyst, given_name
from .clock import iso
from .db import dumps
from .errors import ApiError
from .hub import Hub


class VisitIn(BaseModel):
    date: Day
    visitor: str = Field(min_length=1, max_length=100)
    type: Literal["care", "device"] = "care"
    notes: str = Field(default="", max_length=2000)


class ReviewIn(BaseModel):
    action: Literal["accept", "change", "dismiss"]
    date: Day | None = None
    note: str = Field(default="", max_length=2000)
    reviewer: str = Field(min_length=1, max_length=100)


class ReportIn(BaseModel):
    elder_id: str | None = None
    period: Literal["day", "week", "month"] = "week"
    date: Day


def create_dashboard_router(hub: Hub, analyst: Analyst) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["dashboard"])

    def now() -> datetime:
        return hub.now()

    def need_elder(elder_id: str):
        row = ins.elder_row(hub, elder_id)
        if row is None:
            raise ApiError(404, "not_found", f"No elder {elder_id}.")
        return row

    # ------------------------------------------------------------ settings the dashboard adapts to

    @router.get("/settings")
    async def settings():
        """What this server does, so the dashboard can word itself to match (decided 18 Dec)."""
        chat = getattr(hub, "chat", None)
        return {"family_calls": hub.family, "real_calls": hub.caller.real,
                "chat": {"enabled": bool(chat and chat.enabled), "model": chat.model if chat else None}}

    # ------------------------------------------------------------ elders

    def tile(row, t: datetime) -> dict:
        status, since, open_id = ins.elder_status(hub, row["id"], t)
        nv = ins.next_visit(hub, row["id"], t)
        today = ins.today_of(t)
        detections = hub.conn.execute(
            "SELECT COUNT(*) FROM incidents WHERE elder_id = ? AND opened_at >= ?",
            (row["id"], iso(ins.day_start(today))),
        ).fetchone()[0]
        pending = hub.conn.execute(
            "SELECT 1 FROM visit_suggestions WHERE elder_id = ? AND status = 'pending'", (row["id"],)
        ).fetchone()
        return {
            "id": row["id"], "name": row["name"], "age": row["age"], "simulated": ins.is_simulated(hub, row["id"]),
            "status": status, "status_since": since, "open_incident_id": open_id,
            "last_movement": ins.last_movement(hub, row["id"], t),
            "movement_today": ins.movement_today_tile(hub, row["id"], t),
            "detections_today": detections,
            "next_visit": {"date": nv["date"], "badge": nv["badge"]},
            "visit_suggestion_pending": pending is not None,
        }

    def detail(row, t: datetime) -> dict:
        status, _, open_id = ins.elder_status(hub, row["id"], t)
        contacts = hub.conn.execute(
            "SELECT name, relation, phone, role FROM contacts WHERE elder_id = ? ORDER BY role, call_order, id", (row["id"],)
        ).fetchall()
        devs = ins.devices(hub, row["id"])
        rooms = []
        for r in ins.rooms(hub, row["id"]):
            radar = next((d for d in devs if d["kind"] == "radar" and d["room_id"] == r["id"]), None)
            rooms.append({"id": r["id"], "room_name": r["room_name"], "device_id": radar["id"] if radar else None,
                          "online": bool(radar) and ins.device_online(hub, radar, t),
                          "last_movement_at": ins.room_last_movement(hub, r["id"], t)})
        phone = next((d for d in devs if d["kind"] == "phone"), None)
        return {
            "id": row["id"], "name": row["name"], "age": row["age"], "simulated": ins.is_simulated(hub, row["id"]),
            "address": row["address"], "notes": row["notes"], "status": status, "open_incident_id": open_id,
            "contacts": [dict(c) for c in contacts],
            "rooms": rooms,
            "phone": {"device_id": phone["id"], "online": ins.device_online(hub, phone, t)} if phone else None,
            "next_visit": ins.next_visit(hub, row["id"], t),
            "visit_suggestion": ins.suggestion_view(ins.latest_suggestion(hub, row["id"])),
        }

    @router.get("/elders")
    async def elders():
        """§4.1: the Monitoring tiles, most urgent first."""
        t = now()
        rows = hub.conn.execute("SELECT * FROM elders").fetchall()
        tiles = [tile(r, t) for r in rows]
        tiles.sort(key=lambda x: (ins.STATUS_RANK[x["status"]], x["simulated"], x["name"]))
        return tiles

    @router.get("/elders/{elder_id}")
    async def elder(elder_id: str):
        """§4.2: the Elder page header."""
        return detail(need_elder(elder_id), now())

    @router.get("/elders/{elder_id}/movement")
    async def movement(elder_id: str, date_: date | None = Query(default=None, alias="date"), room: str = "all"):
        """§4.3: minutes with movement per hour, per room. `room` is `all` or a room ID."""
        need_elder(elder_id)
        t = now()
        if room != "all" and room not in {r["id"] for r in ins.rooms(hub, elder_id)}:
            raise ApiError(404, "not_found", f"No room {room} for {elder_id}.")
        return ins.movement_day(hub, elder_id, date_ or ins.today_of(t), room, t)

    @router.get("/elders/{elder_id}/stats")
    async def stats(elder_id: str, period: Literal["today", "7d", "30d"] = "7d"):
        """§4.4: statistics for a period, with the period before it."""
        need_elder(elder_id)
        return ins.stats(hub, elder_id, period, now())

    @router.get("/elders/{elder_id}/nights")
    async def nights(elder_id: str, days: int = Query(default=14, ge=1, le=60)):
        """§4.4b: night activity per room (ANA-5)."""
        need_elder(elder_id)
        return ins.nights(hub, elder_id, days, now())

    @router.get("/elders/{elder_id}/incidents")
    async def elder_incidents(elder_id: str, limit: int = Query(default=10, ge=1, le=200)):
        """§4.5: the elder's incidents, newest first."""
        need_elder(elder_id)
        rows = hub.conn.execute(views._INCIDENT_SQL + " WHERE i.elder_id = ? ORDER BY i.opened_at DESC LIMIT ?",
                                (elder_id, limit)).fetchall()
        return [views.incident_row(hub, r) for r in rows]

    # ------------------------------------------------------------ visits (§4.6, §4.6b)

    @router.get("/elders/{elder_id}/visits")
    async def visits(elder_id: str):
        need_elder(elder_id)
        rows = hub.conn.execute(
            "SELECT date, visitor, type, notes FROM visits WHERE elder_id = ? ORDER BY date DESC, id DESC", (elder_id,)
        ).fetchall()
        return {"next_visit": ins.next_visit(hub, elder_id, now()), "history": [dict(r) for r in rows]}

    @router.post("/elders/{elder_id}/visits", status_code=201)
    async def record_visit(elder_id: str, body: VisitIn):
        """VIS-7: a visit happened. Signals from before it stop counting."""
        row = need_elder(elder_id)
        t = now()
        if body.date > ins.today_of(t):
            raise ApiError(422, "invalid_body", "date: a visit can't be in the future")
        answered = hub.conn.execute(
            """SELECT id FROM visit_suggestions WHERE elder_id = ? AND (status = 'pending' OR
                 (status IN ('accepted', 'changed') AND final_date IS NOT NULL)) ORDER BY created_at DESC LIMIT 1""",
            (elder_id,),
        ).fetchone()
        hub.conn.execute(
            """UPDATE visit_suggestions SET status = 'dismissed', reviewer = 'system', reviewed_at = ?, review_note = ?
               WHERE elder_id = ? AND status = 'pending'""", (iso(t), f"Visited on {body.date.isoformat()}", elder_id),
        )
        hub.conn.execute(
            "UPDATE visit_suggestions SET final_date = NULL WHERE elder_id = ? AND status IN ('accepted', 'changed')",
            (elder_id,),
        )
        hub.conn.execute(
            "INSERT INTO visits (id, elder_id, date, visitor, type, notes, suggestion_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (ins.next_id(hub, "visits", "v-"), elder_id, body.date.isoformat(), body.visitor.strip(), body.type,
             body.notes.strip() or None, answered["id"] if answered else None),
        )
        ins.compute_signals(hub, elder_id, t)
        hub._emit("elder", {"id": elder_id, "status": ins.elder_status(hub, elder_id, t)[0],
                            "last_movement": ins.last_movement(hub, elder_id, t)})
        return JSONResponse(detail(row, t), status_code=201)

    @router.post("/elders/{elder_id}/visit-suggestion/check")
    async def check(elder_id: str):
        """§4.6b "Check again": the analyst agent looks at this elder now (up to about 45 s).
        The rules answer if it can't."""
        need_elder(elder_id)
        return await analyst.check(elder_id, "check_again")

    @router.post("/visit-suggestions/{suggestion_id}/review")
    async def review(suggestion_id: str, body: ReviewIn):
        """§4.6b: staff accept, change the date of, or dismiss a suggestion."""
        row = hub.conn.execute("SELECT * FROM visit_suggestions WHERE id = ?", (suggestion_id,)).fetchone()
        if row is None:
            raise ApiError(404, "not_found", f"No suggestion {suggestion_id}.")
        if row["status"] != "pending":
            raise ApiError(409, "already_reviewed", f"This suggestion is already {row['status']}.")
        if body.action == "change" and body.date is None:
            raise ApiError(422, "invalid_body", "date: give the new date to change to")
        if body.action == "dismiss" and not body.note.strip():
            raise ApiError(422, "invalid_body", "note: say why it is dismissed")
        reviewer = body.reviewer.strip()
        if not reviewer:
            raise ApiError(422, "invalid_body", "reviewer: type your name")
        t = now()
        status = {"accept": "accepted", "change": "changed", "dismiss": "dismissed"}[body.action]
        final = row["visit_by"] if body.action == "accept" else body.date.isoformat() if body.action == "change" else None
        hub.conn.execute(
            """UPDATE visit_suggestions SET status = ?, reviewer = ?, reviewed_at = ?, review_note = ?, final_date = ?
               WHERE id = ?""", (status, reviewer, iso(t), body.note.strip() or None, final, suggestion_id),
        )
        hub._emit("visit_suggestion", {"elder_id": row["elder_id"], "id": suggestion_id, "urgency": row["urgency"],
                                       "status": status})
        return detail(ins.elder_row(hub, row["elder_id"]), t)

    # ------------------------------------------------------------ analytics (§4.9)

    def filters(from_: date | None, to: date | None, elder: str, room: str, outcome: str, source: str):
        t = now()
        to = to or ins.today_of(t)
        from_ = from_ or (to - timedelta(days=29))
        if from_ > to:
            raise ApiError(422, "invalid_body", "from must be on or before to")
        where = ["i.opened_at >= ?", "i.opened_at < ?"]
        args: list = [iso(ins.day_start(from_)), iso(ins.day_start(to + timedelta(days=1)))]
        if elder != "all":
            where.append("i.elder_id = ?")
            args.append(elder)
        if room != "all":
            where.append("r.room_name = ?")
            args.append(room)
        if outcome != "all":
            where.append("i.outcome = ?")
            args.append(outcome)
        live = sorted(ins.live_ids(hub))
        if source in ("live", "simulated"):
            marks = ",".join("?" * len(live)) or "''"
            where.append(f"i.elder_id {'IN' if source == 'live' else 'NOT IN'} ({marks})")
            args += live
        return " AND ".join(where), tuple(args), from_, to

    Room = Literal["all", "bedroom", "bathroom", "kitchen", "living_room"]
    Outcome = Literal["all", "escalated", "family_only", "closed_ok", "open"]
    Source = Literal["all", "live", "simulated"]

    @router.get("/analytics")
    async def analytics(from_: date | None = Query(default=None, alias="from"), to: date | None = None,
                        elder: str = "all", room: Room = "all", outcome: Outcome = "all", source: Source = "all"):
        """§4.9: key numbers and charts for the filtered incidents."""
        where, args, d_from, d_to = filters(from_, to, elder, room, outcome, source)
        facts = ins.incident_facts(hub, where, args)
        nums = ins.incident_numbers(facts)
        total = len(facts)
        per_day = {d_from + timedelta(days=i): {"escalated": 0, "family_only": 0, "closed_ok": 0, "open": 0}
                   for i in range((d_to - d_from).days + 1)}
        by_hour = [0] * 24
        by_room: dict[str, int] = {}
        for f in facts:
            local = f.opened_at.astimezone(ins.clock.tz())
            per_day.setdefault(local.date(), {"escalated": 0, "family_only": 0, "closed_ok": 0, "open": 0})[f.outcome] += 1
            by_hour[local.hour] += 1
            by_room[f.room_name] = by_room.get(f.room_name, 0) + 1
        return {
            "kpis": {"total": total, "confirmed_falls": nums["confirmed_falls"], "false_alarms": nums["false_alarms"],
                     "false_alarm_rate": round(nums["false_alarms"] / total, 2) if total else None,
                     "median_fall_to_question_s": ins.median([f.fall_to_question_s for f in facts]),
                     "median_escalation_to_call_s": ins.median([f.escalation_to_call_s for f in facts])},
            "per_day": [{"date": d.isoformat(), **v} for d, v in sorted(per_day.items())],
            "by_hour": [{"hour": h, "count": c} for h, c in enumerate(by_hour)],
            "by_room": [{"room_name": k, "count": v} for k, v in sorted(by_room.items(), key=lambda kv: -kv[1])],
        }

    @router.get("/incidents")
    async def incidents(from_: date | None = Query(default=None, alias="from"), to: date | None = None,
                        elder: str = "all", room: Room = "all", outcome: Outcome = "all", source: Source = "all",
                        sort: str = "-opened_at", limit: int = Query(default=50, ge=1, le=5000),
                        offset: int = Query(default=0, ge=0)):
        """§4.9: the filtered incidents as table rows."""
        where, args, _, _ = filters(from_, to, elder, room, outcome, source)
        key = sort.lstrip("-")
        column = {"opened_at": "i.opened_at", "elder_name": "e.name", "room_name": "r.room_name", "outcome": "i.outcome"}.get(key)
        if column is None:
            raise ApiError(422, "invalid_body", "sort must be opened_at, elder_name, room_name or outcome, with an optional -")
        direction = "DESC" if sort.startswith("-") else "ASC"
        total = hub.conn.execute(
            f"SELECT COUNT(*) FROM incidents i JOIN rooms r ON r.id = i.room_id JOIN elders e ON e.id = i.elder_id WHERE {where}",
            args,
        ).fetchone()[0]
        rows = hub.conn.execute(
            views._INCIDENT_SQL + f" WHERE {where} ORDER BY {column} {direction}, i.opened_at DESC LIMIT ? OFFSET ?",
            (*args, limit, offset),
        ).fetchall()
        return {"total": total, "rows": [views.incident_row(hub, r) for r in rows]}

    # ------------------------------------------------------------ reports (§4.10)

    @router.post("/reports")
    async def report(body: ReportIn):
        """§4.10: a report on one elder or all of them. One elder's summary is written by the analyst
        agent (or the template); a report on all elders uses the template, to keep it quick."""
        t = now()
        span = {"day": 1, "week": 7, "month": 30}[body.period]
        d_to = body.date
        d_from = d_to - timedelta(days=span - 1)
        if body.elder_id is not None:
            need_elder(body.elder_id)
            ids = [body.elder_id]
        else:
            ids = [r["id"] for r in hub.conn.execute("SELECT id FROM elders ORDER BY name").fetchall()]
        sections = []
        for elder_id in ids:
            sections.append(await section(elder_id, body.period, d_from, d_to, t, use_agent=body.elder_id is not None))
        fleet = None
        if body.elder_id is None:
            fleet = {"elders": len(sections),
                     **{k: sum(s["numbers"][k] for s in sections)
                        for k in ("detections", "confirmed_falls", "false_alarms", "hospital_calls")},
                     "visits_suggested": hub.conn.execute(
                         "SELECT COUNT(*) FROM visit_suggestions WHERE status = 'pending'").fetchone()[0]}
        rid = ins.next_id(hub, "reports", "rep-")
        payload = {"id": rid, "generated_at": iso(t), "elder_id": body.elder_id, "period": body.period,
                   "from": d_from.isoformat(), "to": d_to.isoformat(),
                   "simulated": any(s["elder"]["simulated"] for s in sections), "fleet": fleet, "sections": sections}
        written = "analyst_agent" if sections and all(s["summary"]["written_by"] == "analyst_agent" for s in sections) else "template"
        hub.conn.execute(
            "INSERT INTO reports (id, created_at, elder_id, period, date, payload_json, written_by, model) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (rid, iso(t), body.elder_id, body.period, d_to.isoformat(), dumps(payload), written,
             analyst.model if written == "analyst_agent" else None),
        )
        return payload

    async def section(elder_id: str, period: str, d_from: date, d_to: date, t: datetime, use_agent: bool) -> dict:
        row = ins.elder_row(hub, elder_id)
        end = min(ins.day_start(d_to + timedelta(days=1)), t)
        facts = ins.facts_between(hub, elder_id, ins.day_start(d_from), end)
        nums = ins.incident_numbers(facts)
        daily = ins.active_by_day(hub, elder_id, d_from, d_to, t)
        complete = [v for d, v in daily.items() if ins.day_start(d + timedelta(days=1)) <= t] or list(daily.values())
        nums["active_min_per_day"] = round(statistics.fmean(complete)) if complete else 0
        nums["baseline_14d"] = ins.baseline_14d(hub, elder_id, d_from, t)
        rows = hub.conn.execute(
            views._INCIDENT_SQL + " WHERE i.elder_id = ? AND i.opened_at >= ? AND i.opened_at < ? ORDER BY i.opened_at DESC",
            (elder_id, iso(ins.day_start(d_from)), iso(end)),
        ).fetchall()
        incident_rows = [views.incident_row(hub, r) for r in rows]
        false_ids = {f.id for f in facts if f.false_alarm}
        nv = ins.next_visit(hub, elder_id, t)
        suggestion = ins.suggestion_view(ins.latest_suggestion(hub, elder_id))
        first = given_name(row["name"])
        hours = nums["active_min_per_day"] / 60
        pct = round(100 * nums["active_min_per_day"] / nums["baseline_14d"]) if nums["baseline_14d"] else None
        word = {"day": "day", "week": "week", "month": "month"}[period]
        template = (
            f"{first} was active about {hours:.1f} hours a day this {word}"
            + (f" ({pct}% of the 14-day average)" if pct is not None else "") + ". "
            + f"There {'was' if nums['detections'] == 1 else 'were'} {nums['detections']} detection"
            + ("" if nums["detections"] == 1 else "s")
            + f": {nums['false_alarms']} false alarm{'' if nums['false_alarms'] == 1 else 's'}, "
            + f"{nums['confirmed_falls']} confirmed fall{'' if nums['confirmed_falls'] == 1 else 's'}, "
            + f"{nums['hospital_calls']} hospital call{'' if nums['hospital_calls'] == 1 else 's'} and "
            + (f"{nums['family_only_calls']} family-only call{'' if nums['family_only_calls'] == 1 else 's'}. "
               if hub.family else
               f"{nums['family_only_calls']} fall{'' if nums['family_only_calls'] == 1 else 's'} without injury. ")
            + f"The next visit is due on {nv['date']}."
        )
        if use_agent:
            summary = await analyst.summarize({
                "first_name": first, "period": word, "from": d_from.isoformat(), "to": d_to.isoformat(),
                "numbers": nums, "daily_active_minutes": [{"date": d.isoformat(), "minutes": m} for d, m in daily.items()],
                "incidents": [{"opened_at": r["opened_at"][:16], "room": r["room_name"], "outcome": r["outcome"]}
                              for r in incident_rows],
                "next_visit": nv["date"],
                "visit_suggestion": ({"visit_by": suggestion["visit_by"], "status": suggestion["status"],
                                      "findings": [x["finding"] for x in suggestion["reasons"]]} if suggestion else None),
            }, template)
        else:
            summary = {"text": template, "written_by": "template", "model": None}
        return {
            "elder": {"id": elder_id, "name": row["name"], "age": row["age"], "simulated": ins.is_simulated(hub, elder_id)},
            "numbers": nums,
            "daily_active": [] if period == "day" else [{"date": d.isoformat(), "minutes": m} for d, m in daily.items()],
            "movement": ins.movement_day(hub, elder_id, d_to, "all", t) if period == "day" else None,
            "incidents": incident_rows,
            "false_alarms": [r for r in incident_rows if r["id"] in false_ids],
            "next_visit": nv,
            "visit_suggestion": suggestion,
            "summary": summary,
        }

    return router
