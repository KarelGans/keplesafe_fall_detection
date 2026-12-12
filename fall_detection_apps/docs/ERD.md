# Keplesafe — Database (ERD)

**Status:** agreed baseline, Wed 9 Dec 2026

**Related:**
- [REQUIREMENTS.md](REQUIREMENTS.md): §5 incident flow, §6 requirements, §8 definitions, §9 data model
- [API.md](API.md): the endpoints that read and write these tables

This document is the database contract.
- **Backend:** builds the schema from it.
- **Frontend:** uses it to understand where the dashboard's data comes from.
- **Simulator:** writes the same tables as the live system.

**To change the schema:** update this file first, then tell the team.

---

## 1. Conventions

| Topic | Rule |
|---|---|
| Engine | SQLite, in WAL mode, so the dashboard can read while the API writes. `PRAGMA foreign_keys = ON` on every connection. |
| IDs | TEXT with a readable prefix: `e-01` (elder), `r-01` (room), `radar-01` / `phone-01` (devices), `c-01` (contact), `inc-0042` (incident), `vs-0031` (visit suggestion), `v-0007` (visit), `rep-0007` (report). Two exceptions: the log tables `incident_events` and `calls` use an INTEGER id. |
| Timestamps | ISO 8601 TEXT with the offset, e.g. `2026-12-10T14:03:10.470+08:00` |
| Dates | `YYYY-MM-DD` TEXT |
| Booleans | INTEGER 0 or 1, with `CHECK (x IN (0, 1))` |
| JSON | TEXT holding valid JSON |
| Enums | Lowercase `snake_case` TEXT with a `CHECK` constraint. One exception: `calls.status` keeps Twilio's own strings, which contain hyphens (`no-answer`, `in-progress`). |
| Deleting | Deleting an elder cascades to the rows that belong only to them. Incidents and their logs are never deleted in normal use. |

## 2. Diagram

```mermaid
erDiagram
    elders ||--o{ rooms : "has"
    elders ||--o{ devices : "owns"
    rooms |o--o{ devices : "hosts radar"
    elders ||--o{ contacts : "has"
    elders ||--o{ incidents : "has"
    rooms ||--o{ incidents : "happens in"
    devices ||--o{ fall_events : "sends"
    incidents ||--o{ fall_events : "opened or joined by"
    incidents ||--o{ incident_events : "logs"
    incidents ||--o{ calls : "places"
    contacts ||--o{ calls : "receives"
    devices ||--o{ activity_samples : "reports"
    rooms ||--o{ activity_minutes : "summarized in"
    elders ||--o{ activity_minutes : "has"
    elders ||--o{ daily_signals : "has"
    elders ||--o{ visit_suggestions : "gets"
    elders ||--o{ visits : "gets"
    visit_suggestions |o--o| visits : "answered by"
    elders |o--o{ reports : "about"

    elders {
        text id PK
        text name
        integer age
        integer visit_interval_days
    }
    rooms {
        text id PK
        text elder_id FK
        text room_name
    }
    devices {
        text id PK
        text kind
        text elder_id FK
        text room_id FK
        text last_seen_at
    }
    contacts {
        text id PK
        text elder_id FK
        text phone
        text role
    }
    fall_events {
        text event_id PK
        text device_id FK
        text incident_id FK
        text at
    }
    incidents {
        text id PK
        text elder_id FK
        text room_id FK
        text state
        text outcome
        text resolution
    }
    incident_events {
        integer id PK
        text incident_id FK
        text at
        text kind
    }
    calls {
        integer id PK
        text incident_id FK
        text contact_id FK
        text purpose
        text status
    }
    activity_samples {
        text device_id PK, FK
        text at PK
        integer moving
    }
    activity_minutes {
        text room_id PK, FK
        text minute_start PK
        text elder_id FK
        integer moving
    }
    daily_signals {
        text elder_id PK, FK
        text date PK
        text signal PK
        real value
    }
    visit_suggestions {
        text id PK
        text elder_id FK
        text source
        text status
        text visit_by
    }
    visits {
        text id PK
        text elder_id FK
        text suggestion_id FK
        text date
    }
    reports {
        text id PK
        text elder_id FK
        text period
        text written_by
    }
```

The diagram shows only the keys and the most important columns. Every column is listed in §3.

## 3. Tables

### 3.1 `elders`

One row per elder, whether live or simulated.

| Column | Type | Null | Key / constraint | Meaning |
|---|---|---|---|---|
| `id` | TEXT | no | PK | e.g. `e-01` |
| `name` | TEXT | no | | Display name. Simulated elders get fictional names. |
| `age` | INTEGER | yes | `CHECK (age BETWEEN 0 AND 130)` | |
| `address` | TEXT | yes | | Read out in the escalation call (§5.4) |
| `notes` | TEXT | yes | | Care notes, e.g. "Uses a walker". No medical history, for privacy. |
| `visit_interval_days` | INTEGER | no | default 30, `CHECK (> 0)` | Base interval for the routine visit date (VIS-5) |
| `created_at` | TEXT | no | | |

Indexes: the primary key only.

### 3.2 `rooms`

The rooms where a radar is placed.

| Column | Type | Null | Key / constraint | Meaning |
|---|---|---|---|---|
| `id` | TEXT | no | PK | e.g. `r-01` |
| `elder_id` | TEXT | no | FK → `elders.id`, on delete cascade | |
| `room_name` | TEXT | no | `CHECK (room_name IN ('bedroom','bathroom','kitchen','living_room'))`, `UNIQUE (elder_id, room_name)` | Sets the room's fixed chart color; the night and bathroom signals also use it. The dashboard shows it as "Bedroom", "Living room" and so on. |

Index: `(elder_id)`.

### 3.3 `devices`

Radar PCs and phones.

| Column | Type | Null | Key / constraint | Meaning |
|---|---|---|---|---|
| `id` | TEXT | no | PK | The `device_id` in API.md, e.g. `radar-01`, `phone-01` |
| `kind` | TEXT | no | `CHECK (kind IN ('radar','phone'))` | |
| `elder_id` | TEXT | no | FK → `elders.id`, on delete cascade | |
| `room_id` | TEXT | yes | FK → `rooms.id`. `CHECK` that a radar has a room and a phone has none. | Radars only |
| `secret_hash` | TEXT | no | | SHA-256 hex of the device key (radar) or phone token. These are long random strings, so a plain hash is enough. The plain value lives only in the seed file and the radar PC's config. |
| `last_seen_at` | TEXT | yes | | The last activity POST (radar) or heartbeat (phone). Simulated elders' devices have none and count as online, except a planted silent one, whose `last_seen_at` is old. |
| `push_token` | TEXT | yes | | Phones only. Expo push token (S, APP-5). |

**Online is not stored.** It is computed from `last_seen_at`: a radar is online if it was seen in the last 10 s (HUB-1), and a phone if it was seen in the last 90 s (APP-2).

Indexes: `(elder_id)`, `(room_id)`.

### 3.4 `contacts`

The people and the hospital line to call.

| Column | Type | Null | Key / constraint | Meaning |
|---|---|---|---|---|
| `id` | TEXT | no | PK | e.g. `c-01` |
| `elder_id` | TEXT | no | FK → `elders.id`, on delete cascade | |
| `name` | TEXT | no | | e.g. "Lin Hui", "Hospital line" |
| `relation` | TEXT | yes | | e.g. "Daughter", "Hospital" |
| `phone` | TEXT | no | `CHECK` that the number is not 119 | E.164, e.g. `+886900000001`. The check is a guard for ESC-5: 119 is never called automatically. |
| `role` | TEXT | no | `CHECK (role IN ('family','hospital'))` | |
| `call_order` | INTEGER | no | default 1 | Order within a role. For now everyone is called at the same time (ESC-1); an ordered call list is L (ESC-9). |

Index: `(elder_id, role)`.

The rule "every elder has at least one hospital contact" is checked in the app, not in SQL.

### 3.5 `fall_events`

Every fall event the radar PC sends (API.md §2.1).

| Column | Type | Null | Key / constraint | Meaning |
|---|---|---|---|---|
| `event_id` | TEXT | no | PK | From the radar PC, e.g. `radar-01-000123`. The server inserts with `INSERT OR IGNORE`, so a retried POST is ignored (`"duplicate": true`). |
| `device_id` | TEXT | no | FK → `devices.id` | |
| `incident_id` | TEXT | no | FK → `incidents.id` | The incident this event opened or joined (HUB-3) |
| `at` | TEXT | no | | When the fall happened, by the radar PC's clock |

Indexes: `(incident_id)`, `(device_id, at)`.

### 3.6 `incidents`

One row per incident: everything that follows one detection (§5.1).

| Column | Type | Null | Key / constraint | Meaning |
|---|---|---|---|---|
| `id` | TEXT | no | PK | e.g. `inc-0042` |
| `elder_id` | TEXT | no | FK → `elders.id` | |
| `room_id` | TEXT | no | FK → `rooms.id` | The room of the first fall event |
| `state` | TEXT | no | `CHECK (state IN ('asking','get_up','move_check','escalated','closed','resolved'))` | Current state of the §5.1 state machine |
| `outcome` | TEXT | no | `CHECK (outcome IN ('escalated','family_only','closed_ok','open'))`, default `open` | **What the system did** |
| `resolution` | TEXT | yes | `CHECK (resolution IN ('real_fall','not_a_fall','unknown'))` | **What staff concluded.** Null until resolved. |
| `resolution_note` | TEXT | yes | | |
| `resolved_by` | TEXT | yes | | Name typed by staff (there is no login, D9) |
| `opened_at` | TEXT | no | | |
| `closed_at` | TEXT | yes | | Set when the state becomes `closed` or `resolved` |
| `deadline_at` | TEXT | yes | | When the current state times out. It drives the countdown (API.md §4.7). Null in `escalated`, `closed` and `resolved`. |
| `current_prompt_id` | TEXT | yes | | The question the phone is answering. An answer with another `prompt_id` gets 409 (API.md §3.2). |
| `flags` | TEXT | no | JSON array, default `'[]'` | `ok_without_movement` after two failed movement checks; `nobody_reached` when every call ended without an answer (ESC-4) |
| `move_check_failures` | INTEGER | no | default 0, `CHECK (move_check_failures BETWEEN 0 AND 2)` | D4: the second failure triggers the family-only call |
| `hub_json` | TEXT | no | JSON object, default `'{}'` | **Internal, never sent by the API.** The hub's working state: pending timers with their times, the current question, whether the radar saw movement since the fall, and which answers led here. It lets an incident resume after a server restart (HUB-4). |

Allowed `state` → `outcome` pairs:

| `state` | `outcome` |
|---|---|
| `asking`, `get_up`, `move_check` | `open` |
| `escalated` | `escalated` |
| `closed` | `closed_ok` or `family_only` |
| `resolved` | `escalated`, or `open` if staff resolved it before it escalated |

Indexes:
- `(elder_id, opened_at)`;
- `(opened_at)`, for Analytics;
- `(room_id)`;
- a partial index on `(state)` where the state is open (`asking`, `get_up`, `move_check` or `escalated`). It makes "open incidents" queries fast.

### 3.7 `incident_events`

The incident timeline (P3), in order.

| Column | Type | Null | Key / constraint | Meaning |
|---|---|---|---|---|
| `id` | INTEGER | no | PK | |
| `incident_id` | TEXT | no | FK → `incidents.id`, on delete cascade | |
| `at` | TEXT | no | | |
| `kind` | TEXT | no | `CHECK (kind IN ('detection','question','say','answer','decision','call','agent','state','resolve'))` | `say`: something the phone said that isn't a question |
| `text` | TEXT | no | | The sentence shown on the timeline |
| `data_json` | TEXT | yes | JSON | Details by kind (below) |

What `data_json` holds for each kind:

| Kind | `data_json` fields |
|---|---|
| `detection` | `event_id`, `device_id`, `at` |
| `question` | `prompt_id`, `say`, `listen_s` |
| `say` | none |
| `answer` | `prompt_id`, `text`, `class`, `confidence`, `source` (`app`, `web` or `simulator`), `alternatives` |
| `decision` | `from`, `to`, `reason` |
| `call` | `call_id`, `role`, `status`, `purpose`; the first attempt also has `message`, the words the call reads out |
| `agent` | `intent`, `pain`, `can_get_up`, `latency_ms` |
| `state` | `from`, `to` |
| `resolve` | `resolution`, `note` |

Index: `(incident_id, at)`.

### 3.8 `calls`

One row per call attempt (ESC-1 to ESC-4, ESC-7).

| Column | Type | Null | Key / constraint | Meaning |
|---|---|---|---|---|
| `id` | INTEGER | no | PK | |
| `incident_id` | TEXT | no | FK → `incidents.id` | |
| `contact_id` | TEXT | no | FK → `contacts.id` | |
| `purpose` | TEXT | no | `CHECK (purpose IN ('escalation','family_only'))` | |
| `attempt` | INTEGER | no | `CHECK (attempt BETWEEN 1 AND 3)`, `UNIQUE (incident_id, contact_id, purpose, attempt)` | |
| `twilio_sid` | TEXT | yes | | Null if Twilio never accepted the request |
| `status` | TEXT | no | `CHECK (status IN ('queued','ringing','in-progress','completed','busy','no-answer','failed','canceled'))` | Twilio's own strings, with hyphens |
| `started_at` | TEXT | no | | When the call request was sent |
| `answered_at` | TEXT | yes | | When polling first saw `in-progress`. Call time (§8) is measured to the first `answered_at`. |
| `ended_at` | TEXT | yes | | |

"Nobody reached" (ESC-4) means: the incident is escalated, every attempt has finished, and no call has an `answered_at`.

Indexes: `(incident_id)`, `(contact_id)`.

### 3.9 `activity_samples`

The raw 2 s activity samples from each radar (API.md §2.2).

| Column | Type | Null | Key / constraint | Meaning |
|---|---|---|---|---|
| `device_id` | TEXT | no | PK part, FK → `devices.id` | |
| `at` | TEXT | no | PK part | |
| `moving` | INTEGER | no | 0/1 | |

Primary key: `(device_id, at)`. It can be a `WITHOUT ROWID` table. Rows are **kept for 7 days**, and a nightly job deletes older ones.

### 3.10 `activity_minutes`

Per-minute movement per room. This is what every movement chart and signal reads (ANA-1, ANA-2, ANA-5).

| Column | Type | Null | Key / constraint | Meaning |
|---|---|---|---|---|
| `room_id` | TEXT | no | PK part, FK → `rooms.id` | |
| `minute_start` | TEXT | no | PK part | e.g. `2026-12-10T14:03:00+08:00` |
| `elder_id` | TEXT | no | FK → `elders.id` | Copied from the room, for fast per-elder queries |
| `moving` | INTEGER | no | 0/1 | 1 if any of the minute's 2 s samples had `moving = 1` |

**How the numbers are derived (REQUIREMENTS.md §8):**
- **A minute has movement** when `moving = 1`.
- **Minutes with movement in an hour:** count the rows for that room and hour that have movement (0–60). This is the y-axis of the movement chart.
- **Active time in a day:** add up the minutes with movement over all rooms. If two rooms both see movement in the same minute (radar through a wall), that minute counts twice. This is accepted for now.
- **Deep-night bedroom minutes:** minutes with movement in a `bedroom` room between 00:00 and 05:00.
- **A night bathroom visit:** a run of `bathroom` minutes with movement between 22:00 and 06:00. A gap of at least 10 minutes without movement starts a new visit. The 10 minutes are a first guess, kept in config.

**When rows exist:** live aggregation writes one row per minute per room that received any sample, even with `moving = 0`. The simulator may write only minutes with movement. Queries treat a missing row as 0.

Index: `(elder_id, minute_start)`.

### 3.11 `daily_signals`

The VIS-1 signals, computed every morning for every elder. The analyst agent reads them. The evidence check compares the agent's numbers against them (VIS-3).

| Column | Type | Null | Key / constraint | Meaning |
|---|---|---|---|---|
| `elder_id` | TEXT | no | PK part, FK → `elders.id`, on delete cascade | |
| `date` | TEXT | no | PK part | The day of the run. The 07:00 run covers up to the night before. |
| `signal` | TEXT | no | PK part, `CHECK` against the names below | |
| `value` | REAL | no | | |
| `baseline` | REAL | yes | | The elder's usual value, e.g. 1 night in 7 |
| `window_days` | INTEGER | no | | |

**The signals.** Thresholds are first values kept in config. "Fires when" marks the point at which the fallback rules (VIS-6) suggest a visit.

| `signal` | Value | Fires when | Fallback: visit within |
|---|---|---|---|
| `low_activity_days` | Days in the last 5 with active time below 70% of the 14-day average | ≥ 3 | 3 days |
| `deep_night_bedroom_nights` | Nights in the last 7 with bedroom movement between 00:00 and 05:00 | ≥ 3, when the baseline is ≤ 1 | 7 days |
| `night_bathroom_high_nights` | Nights in the last 7 with at least twice the average number of night bathroom visits | ≥ 3 | 7 days |
| `false_alarms_7d` | False alarms in the last 7 days | ≥ 3 | 7 days |
| `escalations_since_visit` | Escalated incidents since the last visit | ≥ 1 | 2 days |
| `inactivity_alerts_since_visit` | Inactivity alerts (ANA-4) since the last visit | ≥ 1 | 2 days |
| `device_offline_hours` | Longest offline stretch of any radar or phone since the last visit, in hours | > 24 | 1 day (device visit) |
| (S) `kitchen_missed_meal_days` | Days in the last 3 with no kitchen movement in at least one meal window | ≥ 2 | 3 days |
| (S) `late_wake_days` | Days in the last 5 whose first movement came at least 2 h later than usual | ≥ 3 | 7 days |

The meal windows are 06:00–09:00, 11:00–14:00 and 17:00–20:00. These are first guesses, kept in config.

**Evidence check:** every `evidence.signal` in a suggestion must be one of these names. Its `value` must equal the stored value for that elder and date, or the reason is dropped.

Index: the primary key `(elder_id, date, signal)`.

### 3.12 `visit_suggestions`

The analyst agent's conclusions, or the fallback rules' conclusions, and the staff review of each (VIS-2 to VIS-6).

| Column | Type | Null | Key / constraint | Meaning |
|---|---|---|---|---|
| `id` | TEXT | no | PK | e.g. `vs-0031` |
| `elder_id` | TEXT | no | FK → `elders.id`, on delete cascade | |
| `created_at` | TEXT | no | | |
| `source` | TEXT | no | `CHECK (source IN ('analyst_agent','rules'))` | |
| `model` | TEXT | yes | | The pinned model ID. Null for `rules`. |
| `visit_needed` | INTEGER | no | 0/1 | |
| `visit_by` | TEXT | yes | | `YYYY-MM-DD`. Null when no visit is needed. |
| `urgency` | TEXT | yes | `CHECK (urgency IN ('low','medium','high'))` | |
| `reasons_json` | TEXT | no | JSON array, default `'[]'` | `[{finding, evidence: {signal, value, baseline, window_days}}]`, after the evidence check |
| `confidence` | REAL | yes | `CHECK (confidence BETWEEN 0 AND 1)` | From the agent |
| `status` | TEXT | no | `CHECK (status IN ('pending','accepted','changed','dismissed','not_needed'))`, default `pending` | A result with `visit_needed = 0` is stored as `not_needed`, so it never asks staff for a review |
| `reviewer` | TEXT | yes | | Name typed by staff |
| `reviewed_at` | TEXT | yes | | |
| `review_note` | TEXT | yes | | Required when the suggestion is dismissed (API.md §4.6b) |
| `final_date` | TEXT | yes | | The date staff accepted or changed to |

Indexes:
- `(elder_id, created_at)`;
- a **unique** partial index on `(elder_id)` where `status = 'pending'`, so an elder has at most one suggestion waiting for review.

### 3.13 `visits`

Visits that staff recorded (VIS-7).

| Column | Type | Null | Key / constraint | Meaning |
|---|---|---|---|---|
| `id` | TEXT | no | PK | e.g. `v-0007` |
| `elder_id` | TEXT | no | FK → `elders.id`, on delete cascade | |
| `date` | TEXT | no | | `YYYY-MM-DD` |
| `visitor` | TEXT | no | | |
| `type` | TEXT | no | `CHECK (type IN ('care','device'))` | |
| `notes` | TEXT | yes | | |
| `suggestion_id` | TEXT | yes | FK → `visit_suggestions.id` | The suggestion this visit answered, if any |

- **Last visit:** `MAX(date)` per elder.
- **Routine date (VIS-5):** last visit + `elders.visit_interval_days`.
- **Next visit:** the earlier of the routine date and the `final_date` of the latest accepted or changed suggestion.

Index: `(elder_id, date)`.

### 3.14 `reports`

Reports generated on the Reports page (RPT).

| Column | Type | Null | Key / constraint | Meaning |
|---|---|---|---|---|
| `id` | TEXT | no | PK | e.g. `rep-0007` |
| `created_at` | TEXT | no | | |
| `elder_id` | TEXT | yes | FK → `elders.id` | Null means all elders |
| `period` | TEXT | no | `CHECK (period IN ('day','week','month'))` | |
| `date` | TEXT | no | | `YYYY-MM-DD`, the last day of the period |
| `payload_json` | TEXT | no | JSON | The full report, as returned by `POST /reports` (API.md §4.10) |
| `written_by` | TEXT | no | `CHECK (written_by IN ('analyst_agent','template'))` | |
| `model` | TEXT | yes | | |

Index: `(elder_id, created_at)`.

## 4. How the API maps to tables

| API (API.md) | Reads | Writes |
|---|---|---|
| §2.1 `POST /fall-events` | `devices`, open `incidents` of the elder | `fall_events`, `incidents`, `incident_events` |
| §2.2–2.3 `POST /activity`, `/activity/batch` | `devices` | `activity_samples`, `activity_minutes`, `devices.last_seen_at` |
| §3.1 `GET /phone/stream` | `incidents`, `incident_events` | — |
| §3.2 `POST /incidents/{id}/answer` | `incidents.current_prompt_id` | `incident_events`, `incidents`, and `calls` when it escalates |
| §3.3 `POST /phone/heartbeat` | — | `devices.last_seen_at` |
| §3.4 `POST /phone/push-token` | — | `devices.push_token` |
| §4.1 `GET /elders` | `elders`, `rooms`, `incidents`, `activity_minutes`, `visits`, `visit_suggestions`, `devices` | — |
| §4.2 `GET /elders/{id}` | `elders`, `contacts`, `rooms`, `devices`, `visits`, `visit_suggestions` | — |
| §4.3 `/movement`, §4.4b `/nights` | `activity_minutes`, `rooms` | — |
| §4.4 `/stats` | `incidents`, `incident_events` (answer times), `calls`, `activity_minutes` | — |
| §4.5 `/elders/{id}/incidents` | `incidents` | — |
| §4.6 `/visits` | `visits`, `visit_suggestions` | `visits`, `visit_suggestions` (a pending one is closed) |
| §4.6b `/visit-suggestion/check`, `/visit-suggestions/{id}/review` | `daily_signals`, `activity_minutes`, `incidents`, `visits` | `visit_suggestions` |
| §4.7 `GET /incidents/{id}` | `incidents`, `incident_events`, `calls`, `contacts`, `fall_events` | — |
| §4.7b `GET /incidents/open` | `incidents` (open states), `calls`, `elders`, `rooms` | — |
| §4.8 `POST /incidents/{id}/resolve` | `incidents` | `incidents`, `incident_events` |
| §4.9 `/analytics`, `/incidents` | `incidents`, `calls`, `incident_events`, `rooms`, `elders` | — |
| §4.10 `POST /reports` | most tables | `reports` |
| Daily 07:00 job (AGT-8) | `activity_minutes`, `incidents`, `visits`, `devices` | `daily_signals`, `visit_suggestions` |
| Nightly retention job | — | Deletes `activity_samples` older than 7 days |

## 5. Retention, size and the simulator

**Retention**
- `activity_samples` are kept for 7 days. At one row per 2 s, that is about **43,200 rows a day per radar**, roughly 300,000 rows per radar at any time.
- Everything else is kept.
- `activity_minutes` holds at most 1,440 rows a day per room. For 16 elders × 4 rooms × 21 days, that is under 2 million rows, which is comfortable for SQLite with the indexes above.

**What the simulator (SIM-1) writes**
- `elders`, plus their `rooms`, `devices` and `contacts`. Contacts get placeholder numbers only.
- 21 days of `activity_minutes`.
- `incidents`, each with one `fall_events` row, `incident_events` and `calls`. The calls have a final `status` but no `twilio_sid`.
- `daily_signals`, `visit_suggestions` and `visits` (the last-visit dates).
- It does **not** write `activity_samples` (those come from the live radar only) or `reports` (those are generated on demand).

## 6. Open questions

1. ~~**Who resolved an incident?**~~ **Resolved:** API.md §4.8 now takes a required `"resolved_by"`, and the dashboard sends it.
2. ~~**"No visit needed" results.**~~ **Resolved:** these are stored with the status `not_needed` (§3.12, API.md §4.2), so the tile never asks for a review.
3. **A new suggestion while one is pending.** When the daily run produces a new suggestion and an older one is still waiting, what happens? Proposal: mark the old one `dismissed`, with reviewer `system` and the note "Superseded by vs-…". The dashboard mock already replaces a pending suggestion this way. It also keeps an accepted or changed plan unless the new result adds a finding or needs an earlier date (API.md §4.6b).
4. **Drill incidents.** Should incidents created in drill mode (ESC-8) get a flag, so Analytics can leave them out? Proposal: add a `drill` flag to `incidents.flags`, and leave flagged incidents out of Analytics.
5. **First-guess parameters.** The 10-minute gap between bathroom visits and the meal windows need confirming.
6. **Simulator history.** SIM-1 writes 21 days, but the 30-day statistics compare with the 30 days before them, and a month report also needs a 14-day baseline. Proposal: write 60 days, as the dashboard's dummy data does. At 60 days, `activity_minutes` holds at most about 5.5 million rows.
