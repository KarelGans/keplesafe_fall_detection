"""The incident JSON the dashboard API returns (docs/API.md §4.7, §4.7b, §4.9)."""
from __future__ import annotations

from typing import TYPE_CHECKING

from . import messages as msg
from .db import loads

if TYPE_CHECKING:  # pragma: no cover
    from .hub import Hub

_INCIDENT_SQL = """
SELECT i.*, e.name AS elder_name, r.room_name,
       (SELECT MIN(at) FROM fall_events f WHERE f.incident_id = i.id) AS fall_at
FROM incidents i JOIN elders e ON e.id = i.elder_id JOIN rooms r ON r.id = i.room_id
"""


def _calls(hub: "Hub", incident_id: str) -> list[dict]:
    """One entry per person and purpose: the latest attempt's status, and how many attempts."""
    rows = hub.conn.execute(
        """SELECT c.*, ct.name, ct.relation, ct.phone, ct.role FROM calls c JOIN contacts ct ON ct.id = c.contact_id
           WHERE c.incident_id = ? ORDER BY c.id""",
        (incident_id,),
    ).fetchall()
    out: dict[tuple, dict] = {}
    for r in rows:
        key = (r["contact_id"], r["purpose"])
        entry = out.setdefault(key, {
            "contact_id": r["contact_id"], "role": r["role"], "name": r["name"], "relation": r["relation"],
            "phone": r["phone"], "purpose": r["purpose"], "attempts": 0, "status": r["status"],
            "answered_at": None, "started_at": r["started_at"],
        })
        entry["attempts"] = max(entry["attempts"], r["attempt"])
        entry["status"] = r["status"]
        entry["answered_at"] = entry["answered_at"] or r["answered_at"]
    return list(out.values())


def _calls_summary(calls: list[dict]) -> str:
    return "; ".join(f"{c['relation'] or c['name']}: {msg.CALL_STATUS_WORDS.get(c['status'], c['status'])}" for c in calls)


def _last_answer(hub: "Hub", incident_id: str) -> str | None:
    rows = hub.conn.execute(
        "SELECT data_json FROM incident_events WHERE incident_id = ? AND kind = 'answer' ORDER BY id DESC",
        (incident_id,),
    ).fetchall()
    for r in rows:
        text = (loads(r["data_json"], {}) or {}).get("text")
        if text:
            return text
    heard = hub.conn.execute(  # a recorded answer: what the conversation agent heard
        "SELECT data_json FROM incident_events WHERE incident_id = ? AND kind = 'agent' ORDER BY id DESC LIMIT 1",
        (incident_id,),
    ).fetchone()
    return ((loads(heard["data_json"], {}) or {}).get("heard") or None) if heard else None


def incident_view(hub: "Hub", incident_id: str) -> dict | None:
    row = hub.conn.execute(_INCIDENT_SQL + " WHERE i.id = ?", (incident_id,)).fetchone()
    if row is None:
        return None
    events = hub.conn.execute(
        "SELECT at, kind, text, data_json FROM incident_events WHERE incident_id = ? ORDER BY id", (incident_id,)
    ).fetchall()
    timeline = []
    for e in events:
        item = {"at": e["at"], "kind": e["kind"], "text": e["text"]}
        data = loads(e["data_json"])
        if data:
            item["data"] = data
        timeline.append(item)
    return {
        "id": row["id"],
        "elder_id": row["elder_id"],
        "elder_name": row["elder_name"],
        "room_name": row["room_name"],
        "source": hub.source_of(row["elder_id"]),
        "state": row["state"],
        "outcome": row["outcome"],
        "resolution": row["resolution"],
        "resolution_note": row["resolution_note"],
        "resolved_by": row["resolved_by"],
        "flags": loads(row["flags"], []),
        "fall_at": row["fall_at"],
        "opened_at": row["opened_at"],
        "closed_at": row["closed_at"],
        "deadline_at": row["deadline_at"],
        "timeline": timeline,
        "calls": [
            {k: c[k] for k in ("role", "name", "relation", "phone", "purpose", "attempts", "status")}
            for c in _calls(hub, incident_id)
        ],
        "agent": _agent_view(hub, incident_id),
        "recordings": [
            {"id": r["id"], "at": r["at"], "prompt_id": r["prompt_id"], "seconds": r["seconds"],
             "speech": None if r["speech"] is None else bool(r["speech"]), "url": f"/api/v1/recordings/{r['id']}"}
            for r in hub.conn.execute("SELECT * FROM recordings WHERE incident_id = ? ORDER BY id", (incident_id,))
        ],
    }


def _agent_view(hub: "Hub", incident_id: str) -> dict | None:
    """What the conversation agent concluded (US-3.5), or None when it didn't take part: its decision,
    its latest view of the severity, and the notes it took while keeping the elder company."""
    rows = hub.conn.execute(
        "SELECT data_json FROM incident_events WHERE incident_id = ? AND kind = 'agent' ORDER BY id", (incident_id,)
    ).fetchall()
    decided, latest, notes = None, None, []
    for row in rows:
        data = loads(row["data_json"], {}) or {}
        latest = data
        if data.get("companion"):
            if data.get("notes") and data["notes"].lower() not in (n.lower() for n in notes):
                notes.append(data["notes"])
        else:
            decided = data
    if latest is None:
        return None
    view = {k: (decided or {}).get(k) for k in ("pain", "can_get_up", "severity", "intent", "heard", "action")}
    view["severity"] = latest.get("severity") or view["severity"]
    view["notes"] = notes
    return view


def incident_row(hub: "Hub", row) -> dict:
    """A §4.9 row."""
    return {
        "id": row["id"],
        "opened_at": row["opened_at"],
        "elder_id": row["elder_id"],
        "elder_name": row["elder_name"],
        "room_name": row["room_name"],
        "source": hub.source_of(row["elder_id"]),
        "state": row["state"],
        "outcome": row["outcome"],
        "resolution": row["resolution"],
        "answer": _last_answer(hub, row["id"]),
        "calls": _calls_summary(_calls(hub, row["id"])),
    }


def open_incidents(hub: "Hub") -> list[dict]:
    """§4.7b: nobody reached first, then escalated, then the rest; newest first in each group."""
    rows = hub.conn.execute(
        _INCIDENT_SQL + " WHERE i.state IN ('asking', 'get_up', 'move_check', 'escalated') ORDER BY i.opened_at DESC"
    ).fetchall()
    items = []
    for row in rows:
        item = incident_row(hub, row)
        item["nobody_reached"] = "nobody_reached" in loads(row["flags"], [])
        items.append(item)
    rank = {True: 0, False: 1}
    items.sort(key=lambda it: (rank[it["nobody_reached"]], 0 if it["state"] == "escalated" else 1))
    return items
