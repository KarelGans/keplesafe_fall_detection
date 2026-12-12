"""config/seed.json: the live elders with their rooms, devices and contacts, and the timers
(docs/API.md §6). The file is the source of truth for live elders: on every start the server
writes it into the database. Elders that are not in it are simulated."""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .config import Timers
from .db import transaction

ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no 0/o, 1/l/i: easy to type on a phone
PLACEHOLDER = "CHANGE-ME"
ROOM_NAMES = ("bedroom", "bathroom", "kitchen", "living_room")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


class SeedError(ValueError):
    """The seed file has a mistake. The message says where, in plain words."""


@dataclass(frozen=True)
class SeedDevice:
    id: str
    kind: str  # radar or phone
    elder_id: str
    room_id: str | None
    secret: str  # the device key (radar) or phone token, in plain text


@dataclass
class Seed:
    path: Path
    elders: list[dict]
    devices: dict[str, SeedDevice]
    timers: Timers
    contact_ids: dict[str, list[str]] = field(default_factory=dict)  # elder_id -> contact ids

    @property
    def live_elder_ids(self) -> set[str]:
        return {e["id"] for e in self.elders}


def new_secret() -> str:
    """About 80 bits, typeable: k7m2-q9xa-3fpe-w8tz."""
    return "-".join("".join(secrets.choice(ALPHABET) for _ in range(4)) for _ in range(4))


def hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def is_119(phone: str) -> bool:
    digits = re.sub(r"\D", "", phone)
    return digits in ("119", "886119", "0119")


def ensure_seed_file(seed_path: Path, example_path: Path) -> bool:
    """Makes config/seed.json from the example, with new random keys. True if it made one."""
    if seed_path.exists():
        return False
    data = json.loads(example_path.read_text(encoding="utf-8"))
    for elder in data.get("elders", []):
        for device in elder.get("devices", []):
            if device.get("kind") == "radar":
                device["key"] = new_secret()
            elif device.get("kind") == "phone":
                device["token"] = new_secret()
    seed_path.parent.mkdir(parents=True, exist_ok=True)
    seed_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return True


def _need(cond: bool, message: str) -> None:
    if not cond:
        raise SeedError(message)


def load_seed(path: Path) -> Seed:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise SeedError(f"{path.name} is not valid JSON: line {e.lineno}, column {e.colno}: {e.msg}") from e
    _need(isinstance(data, dict), f"{path.name} must hold one JSON object")
    elders = data.get("elders")
    _need(isinstance(elders, list) and elders, f"{path.name} needs an 'elders' list with at least one elder")

    seen_ids: set[str] = set()
    secrets_seen: set[str] = set()
    devices: dict[str, SeedDevice] = {}
    contact_ids: dict[str, list[str]] = {}

    def unique(kind: str, value) -> str:
        _need(isinstance(value, str) and ID_RE.match(value or ""), f"a {kind} has a missing or unusable id: {value!r}")
        _need(value not in seen_ids, f"the id {value!r} is used twice")
        seen_ids.add(value)
        return value

    for elder in elders:
        _need(isinstance(elder, dict), "each elder must be a JSON object")
        eid = unique("elder", elder.get("id"))
        where = f"elder {eid}"
        _need(isinstance(elder.get("name"), str) and elder["name"].strip(), f"{where} needs a name")
        age = elder.get("age")
        _need(age is None or (isinstance(age, int) and 0 <= age <= 130), f"{where}: age must be a whole number from 0 to 130")
        interval = elder.get("visit_interval_days", 30)
        _need(isinstance(interval, int) and interval > 0, f"{where}: visit_interval_days must be a whole number above 0")
        elder["visit_interval_days"] = interval

        rooms = elder.get("rooms") or []
        _need(isinstance(rooms, list) and rooms, f"{where} needs at least one room")
        room_ids, room_names = set(), set()
        for room in rooms:
            rid = unique("room", room.get("id"))
            name = room.get("room_name")
            _need(name in ROOM_NAMES, f"room {rid}: room_name must be one of {', '.join(ROOM_NAMES)}")
            _need(name not in room_names, f"{where} has two rooms named {name}")
            room_ids.add(rid)
            room_names.add(name)

        for device in elder.get("devices") or []:
            did = unique("device", device.get("id"))
            kind = device.get("kind")
            _need(kind in ("radar", "phone"), f"device {did}: kind must be 'radar' or 'phone'")
            secret = device.get("key") if kind == "radar" else device.get("token")
            label = "key" if kind == "radar" else "token"
            _need(isinstance(secret, str) and secret.strip(), f"device {did} needs a '{label}'")
            _need(
                secret != PLACEHOLDER,
                f"device {did} still has {PLACEHOLDER} as its {label}. Put a long random value there, "
                f"or delete {path.name} so the server makes a new one with fresh keys.",
            )
            _need(len(secret) >= 12, f"device {did}: the {label} must be at least 12 characters")
            _need(secret not in secrets_seen, f"device {did} has the same {label} as another device")
            secrets_seen.add(secret)
            room_id = device.get("room_id")
            if kind == "radar":
                _need(room_id in room_ids, f"radar {did}: room_id must be one of {where}'s rooms ({', '.join(sorted(room_ids))})")
            else:
                _need(room_id is None, f"phone {did} must not have a room_id")
            devices[did] = SeedDevice(did, kind, eid, room_id, secret)

        contacts = elder.get("contacts") or []
        _need(isinstance(contacts, list), f"{where}: contacts must be a list")
        roles = set()
        ids = []
        for contact in contacts:
            cid = unique("contact", contact.get("id"))
            _need(isinstance(contact.get("name"), str) and contact["name"].strip(), f"contact {cid} needs a name")
            phone = contact.get("phone")
            _need(isinstance(phone, str) and re.sub(r"\D", "", phone), f"contact {cid} needs a phone number")
            _need(not is_119(phone), f"contact {cid}: 119 is never called automatically (ESC-5). Use the hospital line's own number.")
            _need(contact.get("role") in ("family", "hospital"), f"contact {cid}: role must be 'family' or 'hospital'")
            roles.add(contact["role"])
            ids.append(cid)
        _need("hospital" in roles, f"{where} needs at least one contact with the role 'hospital'")
        contact_ids[eid] = ids

        visit = elder.get("last_visit")
        if visit is not None:
            _need(isinstance(visit, dict), f"{where}: last_visit must be an object")
            try:
                date.fromisoformat(str(visit.get("date")))
            except ValueError:
                raise SeedError(f"{where}: last_visit.date must look like 2026-11-20") from None
            _need(visit.get("type", "care") in ("care", "device"), f"{where}: last_visit.type must be 'care' or 'device'")

    try:
        timers = Timers.from_dict(data.get("timers"))
    except (TypeError, ValueError) as e:
        raise SeedError(f"{path.name}: {e}") from e
    _need(timers.move_check_failures_for_family in (1, 2), "timers.move_check_failures_for_family must be 1 or 2")
    _need(1 <= timers.call_attempts <= 3, "timers.call_attempts must be from 1 to 3")
    _need(0 < timers.ask_reminder_s < timers.ask_timeout_s, "timers.ask_reminder_s must be above 0 and below ask_timeout_s")
    for name in ("ask_timeout_s", "get_up_timeout_s", "move_check_still_s", "move_check_moved_s", "radar_offline_s",
                 "phone_offline_s", "pretend_call_s", "pretend_talk_s", "companion_every_s", "clear_after_s"):
        _need(getattr(timers, name) > 0, f"timers.{name} must be above 0")
    return Seed(path=path, elders=elders, devices=devices, timers=timers, contact_ids=contact_ids)


def _next_id(conn: sqlite3.Connection, table: str, prefix: str, width: int = 4) -> str:
    row = conn.execute(
        f"SELECT MAX(CAST(SUBSTR(id, {len(prefix) + 1}) AS INTEGER)) FROM {table} WHERE id LIKE ?", (prefix + "%",)
    ).fetchone()
    return f"{prefix}{(row[0] or 0) + 1:0{width}d}"


def apply_seed(conn: sqlite3.Connection, seed: Seed, now_iso: str) -> None:
    """Writes the live elders into the database (insert or update; never deletes history)."""
    with transaction(conn):
        for e in seed.elders:
            conn.execute(
                """INSERT INTO elders (id, name, age, address, notes, visit_interval_days, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT (id) DO UPDATE SET name = excluded.name, age = excluded.age,
                     address = excluded.address, notes = excluded.notes,
                     visit_interval_days = excluded.visit_interval_days""",
                (e["id"], e["name"].strip(), e.get("age"), e.get("address"), e.get("notes"), e["visit_interval_days"], now_iso),
            )
            for r in e["rooms"]:
                conn.execute(
                    """INSERT INTO rooms (id, elder_id, room_name) VALUES (?, ?, ?)
                       ON CONFLICT (id) DO UPDATE SET elder_id = excluded.elder_id, room_name = excluded.room_name""",
                    (r["id"], e["id"], r["room_name"]),
                )
            for c in e.get("contacts") or []:
                conn.execute(
                    """INSERT INTO contacts (id, elder_id, name, relation, phone, role, call_order)
                       VALUES (?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT (id) DO UPDATE SET elder_id = excluded.elder_id, name = excluded.name,
                         relation = excluded.relation, phone = excluded.phone, role = excluded.role,
                         call_order = excluded.call_order""",
                    (c["id"], e["id"], c["name"].strip(), c.get("relation"), c["phone"].strip(), c["role"], int(c.get("call_order", 1))),
                )
            # Contacts removed from the seed are deleted, unless calls already point at them.
            keep = seed.contact_ids.get(e["id"], [])
            conn.execute(
                f"""DELETE FROM contacts WHERE elder_id = ? AND id NOT IN ({",".join("?" * len(keep)) or "''"})
                    AND id NOT IN (SELECT contact_id FROM calls)""",
                (e["id"], *keep),
            )
            visit = e.get("last_visit")
            has_visit = conn.execute("SELECT 1 FROM visits WHERE elder_id = ? LIMIT 1", (e["id"],)).fetchone()
            if visit and not has_visit:
                conn.execute(
                    "INSERT INTO visits (id, elder_id, date, visitor, type, notes) VALUES (?, ?, ?, ?, ?, ?)",
                    (_next_id(conn, "visits", "v-"), e["id"], visit["date"], visit.get("visitor") or "Unknown",
                     visit.get("type", "care"), visit.get("notes")),
                )
        for d in seed.devices.values():
            conn.execute(
                """INSERT INTO devices (id, kind, elder_id, room_id, secret_hash) VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT (id) DO UPDATE SET kind = excluded.kind, elder_id = excluded.elder_id,
                     room_id = excluded.room_id, secret_hash = excluded.secret_hash""",
                (d.id, d.kind, d.elder_id, d.room_id, hash_secret(d.secret)),
            )
