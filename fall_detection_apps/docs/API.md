# Keplesafe — API contracts

**Status:** agreed baseline, Wed 9 Dec 2026

**Related:**
- [REQUIREMENTS.md](REQUIREMENTS.md)
- [DASHBOARD.md](DASHBOARD.md)

This document is the contract between the parts built in parallel:
- the radar PC (person A);
- the hub and the phone (persons A and B);
- the dashboard API and the dashboard (persons C and D).

**To change a contract:** update this file first, then tell the team.

---

## 1. Ports and conventions

| Port | Address | Who uses it | Auth |
|---|---|---|---|
| Public | `http://127.0.0.1:8000`, reachable as `https://<tunnel-host>` through Cloudflare Tunnel | Radar PC, phone app, phone web page | Device key or phone token |
| Local | `http://127.0.0.1:8001`, **never tunneled** | Dashboard (React) | None (localhost only) |

The tunnel forwards **only the public port**. The dashboard routes exist only on the local port, so they can't be reached from the internet.

**Conventions**
- Bodies are JSON (UTF-8).
- Timestamps are ISO 8601 with an offset, e.g. `2026-12-10T14:03:10.470+08:00`.
- IDs are strings: elders `e-01`, rooms `r-01`, devices `radar-01` and `phone-01`, incidents `inc-0042`.
- Errors return `{"error": {"code": "invalid_body", "message": "..."}}` with status 400, 401, 404 or 422.
- Every enum value is lowercase `snake_case`.

## 2. Radar PC → server (public port)

The radar PC sends the header `X-Device-Key: <device key>`. The server checks the key against `devices.secret_hash` and returns 401 if it doesn't match.

### 2.1 `POST /api/v1/fall-events`

Sent within 1 s of each detected fall. The radar PC sends only two things: a fall when one happens, and whether there is movement (§2.2).

```json
{"device_id": "radar-01", "event_id": "radar-01-000123", "at": "2026-12-10T14:03:10.470+08:00"}
```

| Field | Meaning |
|---|---|
| `event_id` | Unique per device. The radar PC can build it as `device_id` + a counter. The server ignores an `event_id` it has already seen, so retries are safe. |
| `at` | When the fall happened, by the radar PC's clock. Keep the clock synced with Windows time sync. |

**Response:** `202 {"accepted": true, "duplicate": false, "incident_id": "inc-0042"}`. `incident_id` is the incident the event opened or joined; a duplicate returns the incident it joined the first time.

If an incident is already open for this elder, the server adds the event to it instead of opening a new one (HUB-3). If that incident is waiting for movement after "I'm OK", the new fall makes the phone ask again.

### 2.2 `POST /api/v1/activity`

Sent every 2 s, one sample per request. It also serves as the radar's heartbeat: after 10 s without one, the radar shows as offline.

```json
{"device_id": "radar-01", "at": "2026-12-10T14:03:14.000+08:00", "moving": false}
```

**Response:** `202 {"accepted": true}`.

### 2.3 `POST /api/v1/activity/batch`

Used to catch up after an outage: up to 500 samples, oldest first.

```json
{"device_id": "radar-01", "samples": [{"at": "2026-12-10T14:03:14.000+08:00", "moving": true}]}
```

**Response:** `202 {"accepted": 500}`.

**Retry rules for the radar PC (DET-4):**
- Retry with exponential backoff: 1 s, 2 s, 4 s, then at most every 30 s.
- Fall events go before activity.
- Keep up to 1 hour of activity samples in memory, and drop the oldest first.

### 2.4 `GET /api/v1/health`

No key needed. Returns `200 {"ok": true, "server_time": "...", "version": "0.1.0"}`. Use it to check that the radar PC or the phone can reach the server, for example through the tunnel.

## 3. Phone ↔ server (public port)

The phone authenticates with a token in one of two ways:
- the app sends `Authorization: Bearer <phone token>`;
- the web page, whose `EventSource` can't set headers, uses `?token=<phone token>`.

The token belongs to one phone device, and that device belongs to one elder.

### 3.1 `GET /api/v1/phone/stream` (Server-Sent Events)

**On connect or reconnect:** if an incident is open, the server first resends the current state and the latest prompt, so a reconnecting phone catches up.

**Events:**

| Event | Data | What the phone does |
|---|---|---|
| `prompt` | `{"incident_id": "inc-0042", "prompt_id": "p-7", "state": "asking", "say": "Possible fall detected. Are you OK? Say 'I'm OK', or say 'Help'.", "listen_s": 12, "deadline_at": "..."}` | Speak `say`, then listen for up to `listen_s` seconds and post the answer with this `prompt_id` |
| `say` | `{"incident_id": "inc-0042", "say": "I am calling the hospital and your family now. Please stay still."}` | Speak it, without listening afterwards |
| `state` | `{"incident_id": "inc-0042", "state": "escalated", "label": "Calling your family and the hospital"}` | Show the label on screen |
| `alarm` | `{"incident_id": "inc-0042", "reason": "nobody_reached"}` | Play the loud alarm sound and speak the "nobody reached" sentence |
| `clear` | `{"incident_id": "inc-0042"}` | Go back to the idle screen |
| `talk` | `{"incident_id": "inc-0042", "state": "talking", "with": "Lin Hui (daughter)", "say": "Your daughter, Lin Hui, is on the line now. You can talk to each other through this phone.", "simulated": true}`, later `{"state": "ended", ...}` | The family has been put through to this phone (§5.1b): say `say`, then show "On the line: …" until `ended`. Stop listening or recording. |
| `ping` | `{}`, every 15 s | Nothing. If no event arrives for 45 s, reconnect. |

The `state` values are `asking`, `get_up`, `move_check`, `escalated`, `closed` and `resolved`.

The phone says its sentences one after another, in the order they arrive; a new sentence never cuts off the one being said. A new event does end listening or recording for the previous question. Only `clear` and `alarm` stop the phone mid-sentence.

**After help is called, the agent stays with the elder** (conversation agent on, decided 11 Dec). The incident stays `escalated`, or `closed` with the family-only outcome, and the agent keeps sending `say` and `prompt` events: its check-ins. A check-in `prompt` has the incident's state (`escalated` or `closed`) in `state`, and `"answer_with": "audio"`, and is answered like any other (§3.2b). There are no check-ins while the family is on the line (`talk`). They end when staff resolve the incident, when the agent says goodbye (family-only outcome, after the family has talked with the elder), when nobody could be reached (the `alarm` takes over), or after `CONVERSATION_COMPANION_MAX_TURNS` check-ins.

### 3.2 `POST /api/v1/incidents/{incident_id}/answer`

```json
{"prompt_id": "p-7", "text": "I'm OK", "confidence": 0.92, "alternatives": ["I am okay"], "source": "app"}
```

- `source` is `app`, `web`, or `simulator` (the API call simulator, §7).
- If nothing was recognized before `listen_s` ran out, the phone posts `{"prompt_id": "p-7", "text": "", "confidence": 0, "source": "app"}`. The hub's timers still run either way.
- `confidence` 0 (or less) means the phone did not report one. A transcript with a confidence above 0 but below 0.35 can still raise help, but an OK, "I fell but I'm OK" or "yes" in it counts as `unclear` (§5.5 of the requirements: a low-confidence transcript is UNCLEAR).

**Response:** `200 {"class": "ok", "next_state": "move_check"}`.
- `class` is `ok`, `fell_ok`, `help`, `yes`, `no` or `unclear`.
- An answer whose `prompt_id` is no longer current gets `409`.

### 3.2b `POST /api/v1/incidents/{incident_id}/audio`

When the conversation agent is on, each `prompt` carries `"answer_with": "audio"`, `"listen_s": 15`, `"talk_s": 15` and `"end_silence_s": 2`. The phone then records the answer instead of recognizing it (decided 11 Dec: an elder may need time to answer):
- it **waits up to `listen_s` seconds for a human voice**: sound clearly above the room's noise, with the pitch of speech, for at least 0.2 s. A bang, a click or a fan doesn't count;
- once it hears one, it **records until the elder has been quiet for `end_silence_s`**, or has talked for `talk_s`;
- it keeps 1 s before the voice started, so the first word isn't cut. If nobody spoke, it sends the whole wait.

It sends the recording as a WAV file (16-bit mono PCM, base64):

```json
{"prompt_id": "p-0013-1", "wav_base64": "UklGR...", "seconds": 6.4, "source": "app", "speech": true, "waited_s": 2.1}
```

`speech` is false when nobody spoke while it waited; `waited_s` is how long it waited for the voice. Both are optional.

**Every recording is kept** on the server laptop (decided 11 Dec), in `server/data/recordings/<incident>/`, for the dashboard to play (§4.7). The files never go through the tunnel: only the local port serves them.

**Response:** `202 {"received": true, "next_state": "asking", "judged": true}`. The agent judges the recording in the background (5–30 s). Meanwhile the phone hears "One moment, please." (a `say` event), and the agent's decision arrives as the usual events: a new `prompt` with its next question, or `say` and `state`. If no recording arrives within 65 s of the question (8 s to say it, 15 s of waiting, 15 s of talking, 2 s of quiet, 25 s for the upload), the agent is told nobody answered.
- A recording for a question that has moved on (something newer cut the answer short: help was called, the family came on the line, staff escalated) is still kept: `202` with `"judged": false`, and the agent doesn't hear it.
- A recording for a question that never asked for one, or for an incident resolved as not a fall, gets `409`; a body that isn't a WAV file gets `422`.

Text answers (§3.2) still work when the agent is on, for typed answers and the simulator; the agent reads the text. Both also answer the agent's check-in questions after help was called (§3.1).

### 3.3 `POST /api/v1/phone/heartbeat`

Sent every 30 s with an empty body. It updates the phone's last-seen time, and after 90 s without one the phone shows as offline.

**Response:** `204`.

### 3.4 `POST /api/v1/phone/push-token` (S)

```json
{"expo_push_token": "ExponentPushToken[xxxxxxxx]"}
```

**Response:** `204`. When an incident starts, the server sends a high-priority push notification with sound to this token (APP-5).

### 3.5 Web fallback page

`GET /phone/?token=<phone token>` serves the phone app itself, built for the browser (`npm run export:web` in `phone-app/`), from the public port. It pairs from the token alone, because the server is the page's own address, and uses the same stream and answer endpoints. This replaces the plan to adapt FallGuard's web app: one code base for both.

Browsers allow the microphone only on `https://` addresses and on `localhost`. On a phone, open the page through the tunnel (`https://<tunnel-host>/phone/?token=...`).

### 3.6 `GET /api/v1/phone/speech?text=...&token=...`

The sentence the phone should say, spoken by the server's voice: Kokoro, a small open text-to-speech model running on the server laptop (no text leaves it). Returns `audio/wav`. **One voice for everything** (decided 11 Dec): the fixed sentences and the agent's are all said in this female voice (`af_heart`).
- The server prepares each sentence as it sends it to the phone, and the fixed sentences at start, so most requests answer at once. One worker makes them, most urgent first: a sentence the phone is waiting for never queues behind the ones prepared at start. A new sentence takes 0.7–2.5 s on the server laptop (the CPU slows a busy background process down after a few seconds).
- The phone waits up to 15 s for a sentence. Only a sentence it can't get (`503 no_voice` when the server has no voice model, a network error, or that wait) is said by the phone's own voice, and then by its most natural female English voice. The next sentence asks the server again.

## 4. Dashboard ↔ server (local port, no auth)

All routes are under `http://127.0.0.1:8001/api/v1`. The React app is served from `http://127.0.0.1:8001/`. TypeScript types are generated from `http://127.0.0.1:8001/openapi.json` by `openapi-typescript`.

**Enums used below:**

| Enum | Values |
|---|---|
| `status` | `nobody_reached`, `emergency`, `asking`, `sensor_offline`, `inactive`, `ok` |
| `outcome` | `escalated` (the hospital was called), `family_only`, `closed_ok` (not a fall), `open` |
| `resolution` | `real_fall`, `not_a_fall`, `unknown`, `null` |
| `source` | `live`, `simulated` |
| `state` (of an incident) | `asking`, `get_up`, `move_check`, `escalated`, `closed`, `resolved` |
| `room_name` | `bedroom`, `bathroom`, `kitchen`, `living_room` |
| `visit_badge` | `overdue`, `due_2_days`, `this_week`, `scheduled` |
| suggestion `status` | `pending`, `accepted`, `changed`, `dismissed`, `not_needed` |

A number that can't be measured yet, such as a median with no answers, is `null`, not `0`.

`simulated` and `source` are not stored in the database. An elder in the seed file is live and any other elder is simulated, and an incident takes its source from its elder.

### 4.1 `GET /elders`: the Monitoring tiles

This endpoint returns the tiles already sorted by urgency.

```json
[{
  "id": "e-01", "name": "Mei Lin", "age": 78, "simulated": false,
  "status": "asking", "status_since": "2026-12-10T14:03:12+08:00",
  "open_incident_id": "inc-0042",
  "last_movement": {"room_name": "bedroom", "at": "2026-12-10T14:03:10+08:00"},
  "movement_today": [0, 0, 0, 0, 0, 0, 4, 22, 31, 18, 25, 30, 12, 9, 3, null, null, null, null, null, null, null, null, null],
  "detections_today": 1,
  "next_visit": {"date": "2026-12-12", "badge": "due_2_days"},
  "visit_suggestion_pending": true
}]
```

- `movement_today` holds the minutes with movement for each hour of the day (24 values). Hours that haven't happened yet are `null`.
- `visit_suggestion_pending` is true when the elder has a suggestion with status `pending`.

### 4.2 `GET /elders/{id}`: the Elder page header

```json
{
  "id": "e-01", "name": "Mei Lin", "age": 78, "simulated": false,
  "address": "12 Daxue Rd, East Dist., Hsinchu", "notes": "Uses a walker.",
  "status": "ok", "open_incident_id": null,
  "contacts": [
    {"name": "Lin Hui", "relation": "Daughter", "phone": "+886900000001", "role": "family"},
    {"name": "Hospital line", "relation": "Hospital", "phone": "+886900000002", "role": "hospital"}
  ],
  "rooms": [{"id": "r-01", "room_name": "bedroom", "device_id": "radar-01", "online": true, "last_movement_at": "..."}],
  "phone": {"device_id": "phone-01", "online": true},
  "next_visit": {"date": "2026-12-12", "badge": "due_2_days", "based_on": "accepted_suggestion", "last_visit": "2026-11-20"},
  "visit_suggestion": {
    "id": "vs-0031", "source": "analyst_agent", "status": "pending", "model": "nvidia/<pinned-model-id>",
    "created_at": "2026-12-10T07:00:12+08:00", "visit_needed": true, "visit_by": "2026-12-12", "urgency": "medium",
    "reasons": [
      {"finding": "Bedroom movement at night on 5 of the last 7 nights; usually 1 night in 7",
       "evidence": {"signal": "deep_night_bedroom_nights", "value": 5, "baseline": 1, "window_days": 7}},
      {"finding": "Active time down 35% against the 14-day average on 3 of the last 5 days",
       "evidence": {"signal": "low_activity_days", "value": 3, "baseline": 0, "window_days": 5}}
    ],
    "reviewer": null, "reviewed_at": null, "review_note": null, "final_date": null
  }
}
```

**Field notes:**
- `next_visit.based_on` is `routine`, `accepted_suggestion` or `changed_by_staff`.
- `visit_suggestion` is `null` when there is none.
  - Its `source` is `analyst_agent` or `rules` (the fallback).
  - Its `status` is `pending`, `accepted`, `changed`, `dismissed` or `not_needed`. A result with `"visit_needed": false` is stored as `not_needed`, so it never asks staff for a review.
  - `final_date` is the date staff agreed to: `visit_by` on accept, the chosen date on change, otherwise `null`.

### 4.3 `GET /elders/{id}/movement?date=2026-12-10&room=all`

`room` is `all` or a room **ID** (e.g. `r-01`). Analytics (§4.9) filters by `room_name` instead, because it compares rooms across elders.

```json
{
  "date": "2026-12-10",
  "rooms": [{"id": "r-01", "room_name": "bedroom"}],
  "hours": [{"hour": 0, "minutes": {"r-01": 0}}, {"hour": 7, "minutes": {"r-01": 22}}]
}
```

`minutes` is the minutes with movement in that hour, per room (0–60), as defined in [REQUIREMENTS.md](REQUIREMENTS.md) §8. For today, hours that haven't happened yet are `null`.

### 4.4 `GET /elders/{id}/stats?period=7d`

`period` is `today`, `7d` or `30d`. Each `previous` value covers the period of the same length just before.

```json
{
  "period": "7d",
  "detections": {"value": 4, "previous": 2},
  "confirmed_falls": {"value": 1, "previous": 0},
  "false_alarms": {"value": 3, "previous": 2},
  "hospital_calls": {"value": 1, "previous": 0},
  "family_only_calls": {"value": 0, "previous": 0},
  "median_answer_s": {"value": 6.0, "previous": 7.5},
  "active_min_per_day": {"value": 312, "baseline_14d": 366}
}
```

### 4.4b `GET /elders/{id}/nights?days=14`

Night activity per room, for the night chart (ANA-5).
- `deep_night_min` counts the minutes with movement between 00:00 and 05:00.
- `date` is the evening on which the night starts.

```json
{
  "days": 14,
  "rooms": [{"id": "r-01", "room_name": "bedroom"}, {"id": "r-02", "room_name": "bathroom"}],
  "nights": [{"date": "2026-12-09", "deep_night_min": {"r-01": 6, "r-02": 0}, "night_active_min": 14, "bathroom_visits": 2}],
  "average": {"deep_night_min": {"r-01": 1.2, "r-02": 0.4}, "night_active_min": 9.5, "bathroom_visits": 0.8}
}
```

### 4.5 `GET /elders/{id}/incidents?limit=10`

Returns a list of incident rows, the same shape as in §4.9.

### 4.6 `GET /elders/{id}/visits` and `POST /elders/{id}/visits`

`GET` returns `{"next_visit": {...}, "history": [{"date": "2026-11-20", "visitor": "Amy", "type": "care", "notes": "..."}]}`. The `next_visit` object has the same shape as in §4.2.

`POST` takes `{"date": "2026-12-10", "visitor": "Amy", "type": "care", "notes": "..."}`.
- `type` is `care` or `device`.
- **Response:** `201` with the updated elder (§4.2), which carries the new `next_visit`.
- Signals from before the visit stop counting (VIS-7): a `pending` suggestion becomes `dismissed` with the note "Visited on …", and the `final_date` of an accepted or changed one is cleared.

### 4.6b Visit suggestions (the analyst agent concludes, staff review)

**`POST /elders/{id}/visit-suggestion/check`** runs the analyst agent for this elder now. This is the "Check again" button.
- It waits up to 60 s: the free model answers in 15–45 s.
- **Response:** `200` with the new `visit_suggestion` (§4.2), which may have `"visit_needed": false`.
- If the agent fails, the fallback rules answer instead, with `"source": "rules"`.
- A new result replaces a `pending` one. If staff already accepted or changed a date that hasn't passed, that plan stays unless the new result adds a finding or needs an earlier date.

**`POST /visit-suggestions/{id}/review`** records the staff decision:

```json
{"action": "accept", "date": null, "note": "Agreed: restless nights all week.", "reviewer": "Amy"}
```

- `action` is one of:
  - `accept`;
  - `change`, which requires `date`;
  - `dismiss`, which requires a `note`.
- **Response:** `200` with the updated elder (§4.2), which carries the new `next_visit` and `visit_suggestion`.
- A suggestion that was already reviewed gets `409`.

### 4.7 `GET /incidents/{id}`: the Incident page

```json
{
  "id": "inc-0042", "elder_id": "e-01", "elder_name": "Mei Lin", "room_name": "bedroom", "source": "live",
  "state": "escalated", "outcome": "escalated", "resolution": null, "resolution_note": null, "resolved_by": null, "flags": [],
  "fall_at": "2026-12-10T14:03:10.470+08:00", "opened_at": "2026-12-10T14:03:12+08:00", "deadline_at": null,
  "timeline": [
    {"at": "...", "kind": "detection", "text": "Fall detected in the bedroom"},
    {"at": "...", "kind": "question", "text": "Possible fall detected. Are you OK? Say 'I'm OK', or say 'Help'."},
    {"at": "...", "kind": "answer", "text": "help me", "data": {"class": "help", "confidence": 0.88}},
    {"at": "...", "kind": "decision", "text": "Escalated: they asked for help"},
    {"at": "...", "kind": "call", "text": "Hospital line: connected (attempt 1)", "data": {"role": "hospital", "status": "completed"}},
    {"at": "...", "kind": "call", "text": "Daughter: no answer (attempt 3)", "data": {"role": "family", "status": "no-answer"}}
  ],
  "calls": [
    {"role": "hospital", "name": "Hospital line", "phone": "+886900000002", "purpose": "escalation", "attempts": 1, "status": "completed"},
    {"role": "family", "name": "Lin Hui", "phone": "+886900000001", "purpose": "escalation", "attempts": 3, "status": "no-answer"}
  ],
  "agent": {"pain": "yes", "can_get_up": "no", "severity": "high", "notes": ["pain in the lower back"]},
  "recordings": [
    {"id": 12, "at": "...", "prompt_id": "p-0042-1", "seconds": 6.4, "speech": true, "url": "/api/v1/recordings/12"}
  ]
}
```

**Field notes:**
- **`fall_at`** is when the incident's first fall happened; **`opened_at`** is when the server opened the incident.
- **`kind`** is `detection`, `question`, `say`, `answer`, `decision`, `call`, `agent`, `state` or `resolve`. `say` is something the phone said that isn't a question, such as "I am calling the hospital and your family now". `detection` also covers what the radar reports during the incident ("The radar saw movement in the bedroom", "The radar in the bedroom stopped sending").
- **`closed_at`** is set when the incident becomes `closed` or `resolved`.
- **`deadline_at`** is when the current state times out. The page uses it for the countdown.
- **`flags`** can contain:
  - `ok_without_movement`, set when the family-only call came from two failed movement checks;
  - `nobody_reached`, set when every call ended without an answer (ESC-4).
- **`calls[].purpose`** is `escalation` (hospital and family) or `family_only` (D3, D4).
- **`agent`** (S) is `null` when the conversation agent is off.
- **`recordings`**: every answer the phone recorded, oldest first (decided 11 Dec). `GET` the `url` on the local port for the WAV file (`404` once deleted); the page plays them so staff can decide whether to escalate. An `answer` step that came from a recording has `data.recording_id`. Deleted when the incident is resolved as not a fall.

### 4.7b `GET /incidents/open`: the alert banner

This endpoint returns every incident still in progress, that is in state `asking`, `get_up`, `move_check` or `escalated`.
- The order is most urgent first: nobody reached, then escalated, then the rest. Within each group, the newest comes first.
- Each item is a §4.9 row plus `"nobody_reached": true` or `false`.
- The dashboard loads it on start and again after each `incident` event (§4.11), so the banner survives a page reload.
- In FastAPI, declare this route before `/incidents/{id}`; otherwise `open` is read as an incident ID.

### 4.8 `POST /incidents/{id}/resolve`

```json
{"resolution": "real_fall", "note": "Daughter found her on the floor, no injury.", "resolved_by": "Amy"}
```

- `resolved_by` is required. There is no login (D9), so staff type their name, as with `reviewer` in §4.6b.
- **Response:** `200` with the updated incident (§4.7).
- Escalated incidents, and open ones (`asking`, `get_up`, `move_check`: the phone stops asking), become `resolved`.
- *(11 Dec)* An incident the system **closed by itself** (OK, or family only) can be **labeled**: it stays `closed`, with the resolution, note and name. The agent stops keeping the elder company.
- *(11 Dec)* `not_a_fall` **deletes the incident's recordings**; `real_fall` and `unknown` keep them. The timeline says "2 recordings deleted: not a fall".
- A resolved incident gets `409`.

### 4.8b `POST /incidents/{id}/escalate` (decided 11 Dec)

Staff listened to the recordings and call for help themselves.

```json
{"escalated_by": "Amy", "note": "She sounds confused"}
```

- Works while the phone is still asking (`asking`, `get_up`, `move_check`), and on an incident the system **closed by itself**, which **opens again**.
- The phone says "The care team is calling the hospital and your family now. Please stay still.", the hospital and the family are called, and the call gives the reason: "The care team (Amy) called for help: She sounds confused." With the conversation agent on, the family is put through to the room phone and the agent stays with the elder (§3.1).
- **Response:** `200` with the updated incident (§4.7). `409` if it has already escalated or been resolved, if it is a simulated elder's, or if another incident is open for the same elder; `404` if there is no such incident.

### 4.8c `GET /recordings/{id}`

The WAV file of a recorded answer (§3.2b), for the Incident page's players. Local port only; `404` once deleted.

### 4.9 `GET /analytics` and `GET /incidents`: the Analytics page

Both endpoints take the same filters:

| Filter | Value |
|---|---|
| `from`, `to` | Dates |
| `elder` | An elder ID, or `all` |
| `room` | A `room_name`, or `all`. Unlike §4.3, this is not a room ID, so that rooms can be compared across elders. |
| `outcome` | `escalated`, `family_only`, `closed_ok`, `open` or `all` |
| `source` | `live`, `simulated` or `all` |

`GET /analytics` response:

```json
{
  "kpis": {"total": 57, "confirmed_falls": 9, "false_alarms": 41, "false_alarm_rate": 0.72,
           "median_fall_to_question_s": 2.3, "median_escalation_to_call_s": 6.8},
  "per_day": [{"date": "2026-12-01", "escalated": 1, "family_only": 0, "closed_ok": 3, "open": 0}],
  "by_hour": [{"hour": 0, "count": 1}],
  "by_room": [{"room_name": "bathroom", "count": 21}]
}
```

`GET /incidents` also takes:
- `sort`: `opened_at`, `elder_name`, `room_name` or `outcome`. A leading `-` sorts in descending order, e.g. `-opened_at`.
- `limit` (default 50) and `offset`.

Response:

```json
{"total": 57, "rows": [{"id": "inc-0042", "opened_at": "...", "elder_id": "e-01", "elder_name": "Mei Lin",
  "room_name": "bedroom", "source": "live", "state": "escalated", "outcome": "escalated",
  "resolution": null, "answer": "help me", "calls": "Hospital: connected; Daughter: no answer"}]}
```

### 4.10 `POST /reports`

Request:

```json
{"elder_id": "e-01", "period": "week", "date": "2026-12-10"}
```

- `elder_id: null` means all elders.
- `period` is `day`, `week` (7 days) or `month` (30 days), ending on `date`.

The response has one section per elder, so a report on all elders has the same shape with more sections:

```json
{
  "id": "rep-0007", "generated_at": "...", "elder_id": "e-01", "period": "week",
  "from": "2026-12-04", "to": "2026-12-10", "simulated": false,
  "fleet": null,
  "sections": [{
    "elder": {"id": "e-01", "name": "Mei Lin", "age": 78, "simulated": false},
    "numbers": {"detections": 4, "confirmed_falls": 1, "false_alarms": 3, "hospital_calls": 1,
                "family_only_calls": 0, "median_answer_s": 6.0, "active_min_per_day": 312, "baseline_14d": 366},
    "daily_active": [{"date": "2026-12-04", "minutes": 340}],
    "movement": null,
    "incidents": [ "...§4.9 rows, newest first..." ],
    "false_alarms": [ "...§4.9 rows (S)..." ],
    "next_visit": { "...": "as in §4.2" },
    "visit_suggestion": { "...": "as in §4.2, or null" },
    "summary": {"text": "Mei Lin was active about 5.2 hours a day this week, ...",
                "written_by": "analyst_agent", "model": "nvidia/<pinned-model-id>"}
  }]
}
```

**Field notes:**
- **`fleet`** is `null` for a report on one elder. For all elders it holds the totals, e.g. `{"elders": 16, "detections": 57, "confirmed_falls": 9, "false_alarms": 41, "hospital_calls": 7, "visits_suggested": 3}`. `visits_suggested` counts the suggestions waiting for review.
- Week and month reports fill **`daily_active`** with one value per day, and `movement` is `null`. Day reports fill **`movement`** with the §4.3 hourly chart, and `daily_active` is empty.
- **`simulated`** is true when any section is about a simulated elder, so the PDF can say so.
- **`written_by`** is `analyst_agent` or `template`, for each section. A report on all elders uses the template for every section; one agent call per elder would take minutes on a free model.

### 4.11 `GET /stream/dashboard` (Server-Sent Events)

| Event | Data |
|---|---|
| `incident` | `{"id": "inc-0042", "elder_id": "e-01", "state": "escalated", "change": "started"}` |
| `elder` | `{"id": "e-01", "status": "asking", "last_movement": {"room_name": "bedroom", "at": "..."}}` |
| `device` | `{"device_id": "radar-01", "online": false}` |
| `visit_suggestion` | `{"elder_id": "e-01", "id": "vs-0031", "urgency": "medium"}` |
| `ping` | `{}`, every 15 s |

The `incident` event's `change` is `started`, `updated`, `escalated`, `nobody_reached` or `resolved`.

**What the dashboard does with these events:**
- On each event, it invalidates the matching TanStack Query caches.
- The banner appears on `started`, `escalated` and `nobody_reached`.

## 5. Outbound calls the server makes

### 5.1 Twilio (calls)

The server sends:

```
POST https://api.twilio.com/2010-04-01/Accounts/{AccountSid}/Calls.json
```

- **Body:** `To`, `From`, and `Twiml`, which is inline `<Response><Say>...</Say><Pause length="1"/><Say>...</Say></Response>` with the message read twice.
- **Auth:** HTTP Basic with the Account SID and the Auth Token.
- **Status:** the server polls `GET .../Calls/{CallSid}.json` until the `status` is one of `completed`, `busy`, `no-answer`, `failed` or `canceled`. No public webhook is needed.
- **Retries:** up to 3 attempts per number, with backoff starting at 2 s and a 10 s timeout per request.
- **Trial accounts:** they can only call verified numbers, and they play a short notice before each call.

### 5.1b Putting the family through to the room phone (decided 11 Dec)

When the conversation agent calls the family (for help, or family only), the family's call is a **bridged call**: a short introduction, then the family talks with the elder through the phone in the room, while the agent keeps quiet. The hospital line keeps the message call of §5.1.
- **Today (pretend calls):** the call rings (`pretend_call_s`), is answered (`in-progress`), "talks" for `pretend_talk_s` (40 s, 12 s with fast timers), then ends (`completed`). The phone gets the `talk` events of §3.1, the timeline shows "… is put through to the room phone and talks with …" and "… hung up after talking for 40 seconds". Nobody really speaks; the phone says so.
- **With Twilio (not built yet):**
  - the family's call plays the introduction in the phone's voice (`<Play>` of the §3.6 WAV, through the tunnel), then joins a Twilio conference named after the incident;
  - the room phone joins the same conference through the Twilio Voice SDK (JavaScript in the web page, the React Native SDK in the app), so its speaker and microphone carry the call;
  - Twilio's real-time transcription of the conference goes into the timeline, so the agent and the staff know what was said;
  - this needs a Twilio API key and a TwiML app, and a public URL for Twilio's status callbacks.

### 5.2 OpenRouter (agents)

The server calls `https://openrouter.ai/api/v1` through the `openai` package (chat completions).
- **Models:** pinned in `.env`, both NVIDIA Nemotron, and only free (`:free`) models, as decided on 11 Dec. Free models may keep what they receive, which is acceptable because only aggregated numbers and a given name are sent. The analyst now runs on `nvidia/nemotron-3.5-super-vl:free`, the only free Nemotron that enforces JSON output:
  - `OPENROUTER_MODEL_CONVERSATION`: `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free`, the only free Nemotron that hears audio; 45 s timeout. OpenRouter accepts audio only on a key whose spending limit is at least $0.50, even for free models;
  - `OPENROUTER_MODEL_ANALYST`: larger, 60 s timeout.
- **Output:** JSON. If a reply doesn't parse, it counts as a failure, and the keyword parser (conversation) or the template (analyst) takes over.
- **What is sent:**
  - conversation agent: the recordings or transcript, whether the radar saw movement, and, after help was called, how each call stands, named by role only ("their daughter: talked with the elder for 40 seconds and has hung up");
  - analyst agent: aggregated numbers and the elder's first name.

  Never an address, phone numbers or notes.
- **Analyst agent, visit suggestions:**
  - **Input:** the elder's first name; the signals from REQUIREMENTS.md VIS-1 with their values and baselines; daily active time for 21 days; the night summary for 14 nights.
  - **Output:** the JSON described in AGT-7.
  - **Check:** the server compares every `evidence.signal` and `value` with what it sent. Reasons that don't match are dropped and logged.
  - **When it runs:** every day at `ANALYST_DAILY_RUN_AT` (07:00), after an incident is resolved, and on "Check again".

## 6. Configuration

**`.env`** (git-ignored):

| Key | Purpose |
|---|---|
| `PUBLIC_PORT` | Public port, 8000 by default |
| `LOCAL_PORT` | Local port, 8001 by default |
| `DB_PATH` | Path to the SQLite database |
| `SEED_PATH` | Path to the seed file |
| `TWILIO_ACCOUNT_SID` | Twilio account |
| `TWILIO_AUTH_TOKEN` | Twilio auth token |
| `TWILIO_FROM` | Number the calls come from |
| `OPENROUTER_API_KEY` | OpenRouter key |
| `OPENROUTER_MODEL_CONVERSATION` | Pinned model for the conversation agent |
| `OPENROUTER_MODEL_ANALYST` | Pinned model for the analyst agent |
| `ANALYST_DAILY_RUN_AT` | Time of the analyst agent's daily review, 07:00 by default |
| `DRILL_MODE` | `true` makes every call start with "This is a test." |
| `CONVERSATION_AGENT_ENABLED` | Turns the conversation agent on or off |
| `CONVERSATION_LISTEN_S`, `CONVERSATION_TALK_S`, `CONVERSATION_END_SILENCE_S` | How the phone records each answer (§3.2b): wait up to 15 s for a voice, record until 2 s of quiet, at most 15 s of talking |
| `RECORDINGS_DIR` | Where the recordings are kept. Default `server/data/recordings`, next to the database. |
| `CONVERSATION_COMPANION_MAX_TURNS` | After help was called, how many times the agent checks in before the phone goes quiet. Default 12 (every 40 s: about 8 minutes). |
| `PUBLIC_URL` | The tunnel URL. The simulator shows it and can send its calls through it. |
| `MIN_ANSWER_CONFIDENCE` | Below this, a transcript can't lower the alarm (§3.2). Default 0.35. |
| `TZ_OFFSET` | The offset every stored time uses. Default `+08:00`. |

`.env.example` at the repository root lists them all.

**`config/seed.json`** (git-ignored, because it holds phone numbers): the live elders, their rooms, devices (device ID, kind, elder, room, key or token), contacts and timers. Every elder in this file is live, and the elders the simulator writes are simulated. Commit a `config/seed.example.json` with placeholder values instead.
- On its first start the server copies the example to `config/seed.json` and puts new random keys in it (`xxxx-xxxx-xxxx-xxxx`, easy to type on a phone).
- The server refuses to start, with a plain message, if the file still says `CHANGE-ME`, names an unknown room, lacks a hospital contact, or contains the number 119.

**`edge/config.json`** on the radar PC: `server_url` (the tunnel URL), `device_id`, `device_key`, `operating_point` (the detector's sensitivity: `standard`, `sensitive` or `custom`; it stays on the radar PC), `source` (`live` or `replay`, plus a clip path for replay).

## 7. Simulator and "try it" pages (local port, for testing)

These exist only on the local port, so they can't be reached through the tunnel. How to use them is in [server/README.md](../server/README.md).

| Route | What it is |
|---|---|
| `GET /sim/` | The API call simulator page: a pretend radar PC and a pretend phone that send every call in §2 and §3 over real HTTP, the dashboard calls in §4, and logs of every call and answer |
| `/sim/api/...` | What the page calls. Each radar, phone or dashboard action returns the call it made: method, path, headers (keys shortened), request, status, answer and time. |
| `GET /docs` | "Try it" for the local port's endpoints (FastAPI's generated page) |
| `GET /docs/public` | "Try it" for the public port's endpoints. Click **Authorize** and enter the device key or phone token. |
| `GET /openapi.json` | The local port's OpenAPI description. The dashboard's TypeScript types are generated from it. |
