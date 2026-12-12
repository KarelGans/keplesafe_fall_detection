# Keplesafe — Dashboard (pages and user stories)

**Status:** agreed baseline, Wed 9 Dec 2026

**Related:**
- [REQUIREMENTS.md](REQUIREMENTS.md): DSH, ANA, RPT, VIS
- [API.md](API.md) §4: the dashboard API

The dashboard is a React app. It runs on the server laptop at `http://127.0.0.1:8001`.
- **No login.** Anyone using the laptop can open it, and it is never exposed through the tunnel.
- **All elders.** It shows every elder: about 15 simulated ones and 1 live one.

Priorities: **M** = must for Friday, **S** = should, if time, **L** = later.

---

## 1. Pages

| # | Page | Route | What it is for |
|---|---|---|---|
| P1 | Monitoring (start page) | `/` | A tile for every elder |
| P2 | Elder | `/elders/:id` | One elder: information, rooms, movement chart, statistics, incidents, next visit |
| P3 | Incident | `/incidents/:id` | One incident's live timeline, and resolving it |
| P4 | Analytics | `/analytics` | All incidents, with filters |
| P5 | Reports | `/reports` | A summary to download as a PDF |

How you move between pages:

```
Monitoring (P1) --tile--> Elder (P2) --incident row--> Incident (P3)
      ^                                                    ^
      |                   alert banner (any page) ---------+
Top bar: Monitoring | Analytics (P4) --table row--> Incident (P3)
                    | Reports (P5)
```

## 2. On every page (M)

- **Top bar.** Links to Monitoring, Analytics and Reports, and a "Live" indicator that turns gray when the live connection drops.
- **Alert banner and sound.** These appear when an incident starts, escalates or reaches nobody. Clicking the banner opens the Incident page. The browser only allows sound after the first click on the page, so the top bar shows "Click to enable sound" until then.
- **Live updates.** Pages update themselves through the dashboard stream (SSE). If the stream drops, they poll every 10 s.
- **Simulated labels.** Every simulated elder carries a "Simulated" label on its tile, its page, its charts and its reports.
- **Theme.** The light theme is M; the dark theme is S.

## 3. Status badges

Status colors are reserved for these states, and always appear with an icon and a label, never color alone. Tiles are sorted in the order below, from the most urgent.

| Order | Status | When | Color role | Icon (lucide) | Label |
|---|---|---|---|---|---|
| 1 | Nobody reached | Escalated, and no call connected | critical | `PhoneOff` | Nobody reached |
| 2 | Emergency | Escalated, with calls placed, and not yet resolved | critical | `Siren` | Emergency |
| 3 | Asking | ASKING, GET_UP or MOVE_CHECK | serious | `MessageCircleQuestion` | Asking |
| 4 | Sensor offline | Radar silent for 10 s, or phone silent for 90 s | warning | `WifiOff` | Sensor offline / Phone offline |
| 5 | Inactive (S) | No movement anywhere for N hours (ANA-4) | warning | `Clock` | Inactive |
| 6 | OK | None of the above | good | `CircleCheck` | OK |

## 4. User stories

Each story follows "As staff, I want …, so that …".
- *Done when* is the acceptance check.
- *Form* is the chart type, chosen with the dataviz skill.

### P1 Monitoring

```
+--------------------------------------------------------------------+
| Keplesafe   Monitoring | Analytics | Reports            * Live     |
+--------------------------------------------------------------------+
| ! Emergency: Mei Lin, Bedroom, 14:03. Calling hospital and family. |  <- banner
+--------------------------------------------------------------------+
| +----------------+ +----------------+ +----------------+           |
| | Mei Lin   LIVE | | Chen Wei  SIM. | | Ana Ruiz  SIM. |           |
| | [!] Emergency  | | [?] Asking     | | [ok] OK        |           |
| | Bedroom, 1 min | | Bathroom, now  | | Kitchen, 12 min|           |
| | ._.-^-._.      | | ._.--._.       | | .-^-._.-.      |  sparkline|
| | Falls today: 1 | | Falls today: 1 | | Falls today: 0 |           |
| | Visit: in 2 d  | | Visit: review  | | Visit: 23 Dec  |           |
| +----------------+ +----------------+ +----------------+           |
+--------------------------------------------------------------------+
```

- **US-1.1 M** As staff, I want a tile for every elder, sorted by urgency (§3), so that I see who needs attention first. Each tile shows:
  - the name, and "Simulated" where that applies;
  - the status badge;
  - the room with the latest movement, and how long ago;
  - a sparkline of today's movement;
  - falls detected today;
  - the next visit date with its badge, or "Visit suggested: review" while an agent suggestion waits for staff.
- **US-1.2 M** As staff, I want the tiles to update by themselves, so that I never need to refresh. *Done when:* a replayed fall turns the live elder's tile to "Asking" within 10 s.
- **US-1.3 M** As staff, I want a banner and a sound on every page when an incident starts, escalates or reaches nobody, so that I never miss one. *Done when:* clicking the banner opens the Incident page.
- **US-1.4 M** As staff, I want clicking a tile to open that elder's page.
- **US-1.5 S** As staff, I want a summary row above the tiles (elders, open incidents, sensors offline, visits due this week) and a search box. *Form:* stat tiles.

### P2 Elder

```
+--------------------------------------------------------------------+
| < Monitoring    Mei Lin (78)  [ok] OK              LIVE            |
+-----------------------------+--------------------------------------+
| Info                        | Rooms                                |
| 12 Daxue Rd, Hsinchu        |  Bedroom   radar-01  online  1 min   |
| Daughter  +886 9xx xxx xxx  |                                      |
| Hospital  +886 9xx xxx xxx  | Agent: visit by 12 Dec (review)      |
| Notes: uses a walker        |  - Bedroom movement 5/7 nights       |
|                             |  [Accept] [Change] [Dismiss]         |
+-----------------------------+--------------------------------------+
| Movement   [All rooms v]  [10 Dec 2026 v]                          |
|  60|            _                                                  |
|  30|      _ _  | |_   _ _                                          |
|   0|_ _ _| | |_|   |_| | |_ _ _      (x: hour 0-23, y: minutes)   |
+--------------------------------------------------------------------+
| [Today | 7 days | 30 days]                                         |
| Detections 4 | Confirmed falls 1 | False alarms 3 | Hospital calls 1|
| Family-only 0 | Median answer 6 s | Active 5.2 h/day (avg 6.1)     |
+--------------------------------------------------------------------+
| Recent incidents: 10 Dec 14:03 Bedroom Emergency >                 |
+--------------------------------------------------------------------+
```

- **US-2.1 M** As staff, I want the elder's information (name, age, address, contacts with phone numbers, the hospital line, notes), so that I have what I need in an emergency.
- **US-2.2 M** As staff, I want the rooms where sensors are placed, each with its sensor status and last movement, so that I know what is covered.
- **US-2.3 M** As staff, I want a bar chart of movement for a chosen day, so that I can see the elder's routine.
  - The x-axis is the hour (0–23). The y-axis is the minutes with movement in that hour (0–60).
  - A room selector and a date picker sit above the chart. "All rooms" stacks the rooms in their fixed colors, with a legend.
  - Every bar has a tooltip.
  - *Form:* columns (stacked for "All rooms").
- **US-2.4 M** As staff, I want statistics for a chosen period (today, 7 days, 30 days), so that I can judge how the elder is doing. The statistics are:
  - detections;
  - confirmed falls;
  - false alarms;
  - hospital calls;
  - family-only calls;
  - median answer time;
  - active time per day, against the elder's 14-day average.

  *Form:* stat tiles showing the change from the previous period.
- **US-2.5 M** As staff, I want the elder's recent incidents (time, room, outcome), each opening the Incident page.
- **US-2.6 M** As staff, I want the analyst agent's visit suggestion, with each reason and the numbers behind it, so that I can check it before I act. I can **accept** it, **change the date**, or **dismiss** it with a note. *Done when:*
  - accepting sets the next visit;
  - dismissing keeps the routine date;
  - the card says whether the suggestion came from the agent or from the fallback rules.
- **US-2.7 M** As staff, I want night activity for the last 14 nights, per room, against the elder's average, so that I can verify what the agent saw. It shows bedroom movement in the deep night (00:00–05:00) and bathroom visits at night. *Form:* columns with a gray average line.
- **US-2.8 M** As staff, I want a "Record visit" button (date, visitor, type, notes), and a "Check again" button that asks the agent to re-check this elder now. *Done when:* recording a visit resets the date, and "Check again" shows a new suggestion within 30 s.

### P3 Incident

- **US-3.1 M** As staff, I want the incident's live timeline, so that I can follow what is happening and why. *Done when:* new steps appear without refreshing. The timeline shows:
  - the detection: time, room, speed and severity;
  - every question the phone asked;
  - the elder's answer text;
  - every decision with its reason;
  - every call with its result.
- **US-3.2 M** As staff, I want the current state and a countdown to the next step, so that I know when the calls will go out.
- **US-3.3 M** As staff, I want an incident that reached nobody to show in red, with the contacts' phone numbers, so that I can call them myself.
- **US-3.4 M** As staff, I want to resolve the incident with an outcome (real fall, not a fall, unknown) and a note, so that the record is complete and the label can improve the detector. *(11 Dec)* Also while the phone is still asking (it stops asking), and as a label on an incident the system closed by itself. "Not a fall" deletes its recordings.
- **US-3.6 M** *(11 Dec)* As staff, I want to play every recorded answer, in order, with what the agent heard, so that I can judge for myself. *Done when:* a "Recordings" card lists a player per answer, and each "Elder said" step in the timeline has its player.
- **US-3.7 M** *(11 Dec)* As staff, I want to call for help myself after listening, so that I don't depend on the agent's judgment. *Done when:* "Call for help now" (name, optional reason, a confirmation) escalates an incident that is still asking, or opens again one the system closed; the phone tells the elder and both numbers are called.
- **US-3.5 S** As staff, I want to see what the conversation agent learned (pain, whether they can get up).

### P4 Analytics

- **US-4.1 M** As staff, I want to filter all incidents, so that I can answer questions like "how many false alarms happened in bathrooms this month?".
  - The filters are date range, elder, room, outcome (hospital called, family only, not a fall, open) and source (live or simulated).
  - The filters sit in one row above the charts.
  - *Done when:* every tile, chart and the table follow the filters, and the filters are kept in the URL so a view can be bookmarked.
- **US-4.2 M** As staff, I want key numbers for the filtered incidents, so that I can report how the system performs. The numbers are:
  - total incidents;
  - confirmed falls;
  - false alarms and the false-alarm rate;
  - median time from fall to question;
  - median time from escalation to call.

  *Form:* stat tiles.
- **US-4.3 M** As staff, I want incidents per day, split by outcome, so that I can see trends. *Form:* stacked columns, with one fixed color per outcome.
- **US-4.4 M** As staff, I want incidents by hour of day, so that I can see when falls and false alarms happen. *Form:* columns, in one hue.
- **US-4.5 M** As staff, I want incidents by room, ranked, so that I can see which rooms raise the most alarms. *Form:* ranked horizontal bars, in one hue.
- **US-4.6 M** As staff, I want a sortable table of the filtered incidents, where each row opens the Incident page. CSV export is S.

### P5 Reports

- **US-5.1 M** As staff, I want to pick one elder or all elders, and a period (day, week or month), and generate a summary.
- **US-5.2 M** As staff, I want the summary to contain:
  - key numbers;
  - the movement chart;
  - incidents and false alarms;
  - the next visit;
  - a short written summary.

  *Done when:* the analyst agent writes the summary, a template takes over when the agent is unavailable, and the report says which one wrote it.
- **US-5.3 M** As staff, I want to download the summary as a PDF, so that I can send or print it. *Done when:* "Download PDF" gives an A4 page with sharp charts.
- **US-5.4 S** As staff, I want a list of every false alarm (time, room, speed, answer), and a comparison with the previous period.

## 5. Charts

| Chart | Page | Form | Data | Color |
|---|---|---|---|---|
| Today's movement | P1 tile | Sparkline | Minutes with movement per hour, today | One hue |
| Movement per hour | P2 | Columns, stacked by room for "All rooms" | `GET /elders/{id}/movement` | Fixed room colors |
| Elder statistics | P2 | Stat tiles with the change from the previous period | `GET /elders/{id}/stats` | Text inks only |
| Night activity per room | P2 | Columns with a gray average line | `GET /elders/{id}/nights` | Fixed room colors + gray |
| Key numbers | P4 | Stat tiles | `GET /analytics` | Text inks only |
| Incidents per day | P4 | Stacked columns | `GET /analytics` (`per_day`) | Fixed outcome colors |
| Incidents by hour | P4 | Columns | `GET /analytics` (`by_hour`) | One hue |
| Incidents by room | P4 | Ranked horizontal bars | `GET /analytics` (`by_room`) | One hue |
| Report charts | P5 | Same forms as P2 | `POST /reports` | Same as P2 |

**Fixed colors.** These are assigned in this order and never cycled:
- **Rooms:** bedroom, bathroom, kitchen, living room.
- **Outcomes:** hospital called, family only, not a fall, open.

Check both sets with the dataviz skill's validator, and keep them distinct from the status colors.

## 6. Design rules

These come from the dataviz skill and shadcn/ui. Load the skill and its references before building any chart.

**Charts**
- Each chart's form follows its job, as in §5. No pies, no donuts, no dual axes.
- Use thin marks, 2 px lines, and rounded bar ends on the baseline.
- Every chart has a tooltip. Charts with two or more series also have a legend. Every chart has a "View as table" option.
- Values and labels use the text colors, never the series colors.

**Color**
- Status colors are reserved for the states in §3 and always come with an icon and a label.
- Check the palette with `validate_palette.js`, for the light theme (M) and the dark theme (S).

**Simulated data**
- Charts and reports for simulated elders say "Simulated data" inside the chart card or on the page itself, not just in a tooltip.

**Look**
- shadcn/ui cards, tables, tabs, badges and dialogs, with lucide icons, give one consistent look.

**Before a page counts as done**
- Screenshot it and check for overlapping labels and overflow. The `run` skill can start the app and take the screenshots.

**PDF**
- The Reports page has a print stylesheet: A4, no top bar, charts as SVG.
- "Download PDF" uses `react-to-print`, then the browser's "Save as PDF".

## 7. Dashboard API

The full request and response shapes are in [API.md](API.md) §4.

| Area | Endpoints |
|---|---|
| Monitoring | `GET /api/v1/elders` |
| Elder | `GET /api/v1/elders/{id}`, `/movement?date=&room=`, `/stats?period=`, `/nights?days=14`, `/incidents`, `GET` and `POST /api/v1/elders/{id}/visits` |
| Visit suggestions | `POST /api/v1/elders/{id}/visit-suggestion/check`, `POST /api/v1/visit-suggestions/{id}/review` |
| Incident | `GET /api/v1/incidents/{id}`, `POST /api/v1/incidents/{id}/resolve`, `POST /api/v1/incidents/{id}/escalate`, `GET /api/v1/recordings/{id}` |
| Alert banner | `GET /api/v1/incidents/open` |
| Analytics | `GET /api/v1/analytics?from=&to=&elder=&room=&outcome=&source=`, `GET /api/v1/incidents?<same filters>` |
| Reports | `POST /api/v1/reports` |
| Live updates | `GET /api/v1/stream/dashboard` (SSE) |

## 8. Not in this version (L)

- Login and roles
- A settings page (on Friday, a seed file holds the configuration)
- A devices page
- A visits page for all elders
- Several companies
