# Keplesafe — Checkpoints to Friday

**Status:** agreed baseline, Wed 9 Dec 2026 · **Demo:** Fri 11 Dec 2026 (time to be confirmed)

**Related:**
- [REQUIREMENTS.md](REQUIREMENTS.md)
- [DASHBOARD.md](DASHBOARD.md)
- [API.md](API.md)

**How to use this file:**
- Write a name in each **Owner** field.
- Tick each box when its line is done.
- A checkpoint is done only when **all of its exit criteria** are ticked.

Priorities: **M** = must for Friday, **S** = should, if time.

---

## Team

| Role | Owner | Checkpoints |
|---|---|---|
| A: radar PC and phone app | | CP1, then CP2b |
| B: hub and voice | | CP2, CP3b |
| C: calls and data | | CP3, CP4, then helps D |
| D: dashboard and reports | | CP5a, CP5b, CP5c, CP6 |
| Everyone | | CP0, CP7 |

The **critical path** is CP1 → CP2 → CP3, because the safety demo depends on it. Thursday is the crunch, because the Expo app and the React dashboard are both new code.

```
Wed 9 Dec   CP0  CP1  CP2  (CP3 starts)    first Expo development build at night
Thu 10 Dec  CP3  CP3b  CP4  CP5a  CP5b  CP6  CP2b
Fri 11 Dec  10:00 app go/no-go   CP5c (S)   CP7 staged test + rehearsal   DEMO
```

## Start today (risks)

| | Risk | Owner | Steps |
|---|---|---|---|
| [ ] | **R1 Phone web test** (30 min) | | Open the tunnel URL in Chrome on the Android phone. Check the English voice, speech recognition and the screen wake lock. |
| [ ] | **R2 Twilio** | | 1. Create a trial account with **Taiwan as the sign-up country**, because trial calls only go to that country.<br>2. Verify both demo numbers (hospital and family); a trial allows up to 5.<br>3. Place one test call with our own spoken message (`<Say>`), because trials restrict some TwiML. If it's blocked, upgrade with a small top-up.<br>4. Budget: the trial gives 75 call minutes for 30 days, and each escalation uses about 2 minutes. |
| [ ] | **R3 Radar PC** | | Install the X7 SDK with Python 3.10, and check that `x7_probe.py` captures. Then make the detector service POST to the tunnel URL. |
| [x] | **R4 OpenRouter + Nemotron** | | Done 11 Dec, with **free models only**, as decided (only numbers and a given name are sent). The analyst uses `nvidia/nemotron-3.5-super-vl:free`: valid JSON every time, 15–45 s a request.<br>1. Create the API key, set a spending limit, and exclude providers that train on prompts.<br>2. Pin two Nemotron model IDs.<br>3. Confirm reasoning can be turned off and that the JSON replies parse.<br>4. Time the replies. |
| [ ] | **R5 Cloudflare** | | Install `cloudflared` and forward the public port only, using a named tunnel for a stable URL. |
| [ ] | **R6 Commit the classifier repo** | | Its `fallguard/` package, docs and models are uncommitted. |
| [ ] | **R7 Dashboard setup** | | Install Node.js LTS, then scaffold Vite + React + TypeScript + Tailwind + shadcn/ui in `dashboard/`. |
| [ ] | **R8 Phone app setup** | | 1. Check the phone runs Android 12 or later, and install its offline English speech pack.<br>2. Install Android Studio (SDK, JDK 17), or create an Expo account for EAS.<br>3. Make the first development build tonight; it can take 30–60 min.<br>4. Push (S) also needs FCM credentials. |

## Checkpoints

### CP0: Requirements frozen (Wed AM, everyone)
- [ ] Everyone has read REQUIREMENTS.md, DASHBOARD.md and API.md
- [ ] Owners are filled in above
- [ ] Every risk from R1 to R8 has been started

### CP1: Detector service, server skeleton and tunnel (Wed, A) · M
**Deliverables**
- [ ] `edge/detector_service.py`: live and replay sources. It adds device IDs and wall-clock times, and POSTs fall events and activity. Retries follow API.md §2. Until it exists, `edge/fake_radar.py` sends the same calls with the same retries.
- [x] `server/` skeleton: FastAPI running two Uvicorn servers (public port and local port), the seed file loader, SQLite with WAL, and the device map (see `server/README.md`)
- [x] Public endpoints: `/api/v1/fall-events`, `/api/v1/activity` and `/api/v1/activity/batch`
- [ ] Cloudflare tunnel forwarding the public port only

**Exit criteria**
- [ ] A replayed fall clip on the radar PC reaches the database ≤ 3 s after its movement peak
- [ ] Activity arrives every 2 s. It does from the pretend radar; not yet from the radar PC.
- [ ] Unplugging the radar or stopping the service shows the radar as offline within 10 s. It does when the pretend radar stops; not yet with the radar PC.
- [ ] The dashboard port **cannot** be reached through the tunnel URL. The local port listens on 127.0.0.1 only; check it once the tunnel runs.

### CP2: Hub and English voice confirmation, through the web app first (Wed, B) · M
**Deliverables**
- [x] The hub in `server/keplesafe/hub.py`, with the states, timers and sentences from REQUIREMENTS.md §5. It follows FallGuard's rules and reuses its English answer parser.
- [x] The answer parser in English, following the rules in §5.5
- [x] Phone endpoints: stream, answer and heartbeat (API.md §3)
- [x] The web fallback page at `/phone/`: the phone app's own web build, served by the server

**Exit criteria**: each of these works on the real phone. The first five pass with the simulator and with the `/phone/` page in Chrome (`server/README.md`); none is checked on the real phone yet.
- [ ] "I'm OK", then movement → CLOSED
- [ ] "Help" → ESCALATED at once
- [ ] Silence → asked again at 30 s → ESCALATED at 60 s
- [ ] "I fell but I'm OK" → "Can you get up?" → "Yes" and movement → family-only call
- [ ] "I'm OK" while lying still → asked again → after the second failed check, family-only call and a flag
- [x] Parser tests pass, including "I'm not OK" → help, "I didn't fall" → ok, and "I'm OK but my hip hurts" → help
- [x] Restarting the server mid-incident resumes the incident

### CP2b: Expo phone app (Thu – Fri AM, A) · M with a fallback
**Deliverables** (`phone-app/`, tested with its test server and with the real server; see `phone-app/README.md`)
- [x] APP-1 pairing with the server URL and token (no QR code)
- [x] APP-2 stream with automatic reconnect, plus a heartbeat every 30 s
- [x] APP-3 speak, then listen, never both at once
- [x] APP-4 one large, simple screen that stays awake
- [ ] APP-5 push wake-up (S): needs Firebase credentials

**Exit criteria**
- [ ] The app passes every CP2 scenario on the demo phone. It passes them in Chrome, against the test server and against the real server's `/phone/` page; the phone needs the APK from `npm run build:apk`.
- [ ] It reconnects by itself after a Wi-Fi drop. It does in Chrome ("Drop every phone connection" on the simulator); not yet checked on the phone.
- [ ] **Go/no-go at Fri 10:00.** If any box above is still open, the web app runs the demo.

### CP3: Automatic calls (Wed – Thu, C) · M
**Deliverables**
Until Twilio is in, every call is a **pretend call**: it rings for a few seconds, then is answered or not, as set on the simulator. The hub already does 3 attempts per number with backoff, nobody-reached, family-only calls and the §5.4 messages with them. Only the real dialing is missing.
- [ ] Twilio calls through `twilio_call`, with the messages from REQUIREMENTS.md §5.4 read twice
- [ ] Up to 3 attempts per number, with each call's status polled and shown on the incident
- [ ] Nobody-reached handling, family-only calls, and drill mode

**Exit criteria**
- [ ] Silence makes **both** demo phones ring within about 80 s of the fall
- [ ] "I fell but I'm OK" + "Yes" + movement → **only** the family phone rings
- [ ] With Twilio disabled, the incident shows "Nobody reached" and the phone sounds its alarm
- [x] 119 appears nowhere in the config. The server refuses a seed file with 119, and the database refuses it too.

### CP3b: Conversation agent (Thu, B) · **M since 11 Dec**
Decided 11 Dec: the agent talks with the elder, hears the recordings, and decides alone who is called (REQUIREMENTS.md D5, AGT-1 to AGT-5).
- [x] The agent hears the recorded answer (free `nemotron-3-nano-omni` through OpenRouter) and returns its JSON decision
- [x] It decides: closed, family only, or hospital and family; silence twice → hospital and family
- [x] When OpenRouter fails, the fixed rules take over; tested with a failing stand-in
- [x] End to end in Chrome with recorded answers: "help" → hospital and family, "I'm OK" → closed, "I fell but I'm fine" → family only, silence → asked again, then hospital and family. About 22 s from the fall to the decision (39 s for silence).
- [x] Certainty (AGT-2b): "Hello, can you hear me?" never closes it. The agent answers "Yes, I can hear you. Did you fall?", keeps asking, and calls for help after 6 unclear turns. Tested in Chrome with real recordings.
- [x] Human-sounding voice: Kokoro (`af_heart`) on the server laptop, 0.7–2.5 s per sentence; the phone's own voice if it's missing
- [x] One voice for everything (APP-3b): the sentence the phone waits for is made first, sentences no longer cut each other off, and no minute-long switch to the phone's voice. In Chrome: 9 of 9 sentences in the server's voice, 0 in the browser's.
- [x] The agent stays with the elder (AGT-9) and the family is put through (ESC-10, pretend calls): in Chrome, "help" → hospital and family, "On the line: Lin Hui (daughter)", 3 check-ins after the call, each heard and noted in the timeline
- [x] A fall during an open incident is never silent (HUB-3)
- [x] The server keeps Windows awake while it runs (the laptop slept for 31 min during a test)
- [x] The phone waits for the elder (CNF-2b): up to 15 s for a voice, then until 2 s of quiet, at most 15 s of talking. Tested on made-up sounds (bangs and a fan don't count) and the recorded answers; in Chrome, "I hear you…" 0.2 s after the voice started
- [x] Every recording is kept and played on the Incident page; "not a fall" deletes them; an answer cut short is still kept (CNF-2, DSH-3b)
- [x] Staff call for help from the Incident page, also on an incident the system closed (it opens again). In Chrome: escalated while the phone listened, then resolved as not a fall, recordings deleted
- [ ] The real family bridge with Twilio (API.md §5.1b)
- [ ] Checked on the demo phone with the installed app (`npm run build:apk`)

### CP4: Simulator and dashboard API (Thu AM, C) · M
- [x] The simulated elders (`server/keplesafe/simdata.py`): 15 elders × 60 days in 4 rooms, with the planted cases from SIM-1
- [x] The daily signals (VIS-1) are computed for every elder
- [x] Every dashboard endpoint in API.md §4 returns data for both the simulated elders and the live one
- [x] The dashboard SSE stream sends `incident`, `elder` and `device` events
- [x] Already built with the server: `GET /incidents/open`, `GET /incidents/{id}` and `POST /incidents/{id}/resolve`
- [ ] TypeScript types are generated from `openapi.json`. Instead, the dashboard's own types were updated by hand to match API.md.

### CP5a: React shell, Monitoring and Incident (Thu, D) · M
- [x] Top bar, alert banner with sound, live updates, and "Simulated" labels
- [x] P1 Monitoring tiles sorted by urgency, with sparklines and next visits
- [ ] A replayed fall turns the live tile to "Asking" within 10 s. With the simulator it takes under a second; not yet with the radar PC.
- [x] The P3 Incident timeline updates live, shows a countdown, and handles nobody-reached in red
- [x] Resolving an incident works
- [x] Every page has been screenshotted and checked, on the server's data

### CP5b: Elder, Analytics and Reports (Thu PM, D with C) · M
- [x] P2 shows the elder's information and rooms, the hourly movement chart (room selector and date), the night chart, the statistics and recent incidents
- [x] P2 shows the agent's visit suggestion with its evidence, and Accept, Change date and Dismiss all work
- [x] Recording a visit resets the next visit date
- [x] The planted cases show on their Elder pages
- [x] P4 filters drive every tile, chart and the table, and they are kept in the URL
- [ ] P5 generates a report, and "Download PDF" gives an A4 page with sharp charts. The report generates; check the PDF yourself.
- [ ] Every chart has a tooltip and a table view
- [ ] The palette passes `validate_palette.js` (light theme)

### CP5c: Dashboard extras (Fri AM, D) · S
- [ ] Dark theme, which passes the validator
- [ ] Summary row and search on Monitoring
- [ ] CSV export from Analytics

### CP6: Analyst agent: visit suggestions and summaries (Thu PM, D) · M
- [x] Every elder gets a daily visit suggestion from Nemotron, or "no visit needed", as JSON (AGT-7)
- [x] The planted cases get a suggestion with correct evidence: little movement in the house, and bedroom movement at night
- [x] A reason citing a number that isn't in the data is dropped
- [x] The report summary is written from the numbers only, and labeled "analyst agent"
- [x] Without credentials, the fallback rules suggest the visit dates (labeled "from rules"), and the template writes the summary

### CP7: Staged test and rehearsal (Fri AM, everyone) · M
- [ ] Staged test: 10 falls onto a mat and 10 normal movements (lying down, sitting down hard), with the radar mounted at 2.1 m and 0° tilt
- [ ] Fan test: a running fan in view of the radar for 10 min, counting the detections
- [ ] Latencies measured with `tools/measure_latency.py`
- [ ] The KPI table below is filled in
- [ ] The demo script has been run cleanly twice

## Cut order if we fall behind

Cut from the first item onwards, and stop as soon as we are back on schedule:
1. Conversation agent (CP3b)
2. CP5c (dark theme, summary row and search, CSV export)
3. APP-5 push wake-up
4. VIS-8 (device visits, suggested time of day)
5. RPT-4 (false-alarm list, comparison with the previous period)
6. ANA-4 and ANA-6 (inactivity alert, routine markers)
7. The LLM report summary (keep the templates). The agent's visit suggestions stay, because they are the reason the analyst agent exists.
8. Fewer simulated elders

If the app misses its 10:00 go/no-go, the **web app** runs the demo.

**Never cut** CP1, CP2, CP3, P1 Monitoring or P3 Incident.

## Demo script

| | Scenario | Expected |
|---|---|---|
| [ ] | 1. Fall, then silence | Asked again at 30 s. Both phones ring at about 60–80 s. The tile turns red, and the Incident page shows every step. |
| [ ] | 2. Fall, then "Help" | Both phones ring at once |
| [ ] | 3. Sit down hard, then "I'm OK" and move | Closed as a false alarm, and counted in the statistics |
| [ ] | 4. "I fell, but I'm OK", then "Yes", then get up | Only the family phone rings, and the message says so |
| [ ] | 5. "I'm OK" while lying still (the TV case) | Asked again; after the second failed check, a family-only call and a flag |
| [ ] | 6. Unplug the radar | The tile shows "Sensor offline" within 10 s |
| [ ] | 7. Dashboard tour | Monitoring → the live elder's page → Analytics with a filter → a report downloaded as a PDF |
| [ ] | 8. (APP-5 only) Lock the phone, then fall | The push notification wakes the phone and the question is asked |
| [ ] | 9. Analyst agent | On the planted "restless nights" elder, press "Check again". The agent suggests a visit and cites bedroom movement at night with its numbers. The night chart shows the same nights. Staff accept the suggestion, and the tile updates. |

## KPI table (fill in on Friday)

| KPI | Target | Source | Measured |
|---|---|---|---|
| Staged falls that trigger the question | ≥ 8/10 | HW7 | |
| Normal movements that trigger the question | ≤ 2/10 (report honestly) | HW7 | |
| Answered normal movements that lead to calls | 0/10 | new | |
| Movement → question on the phone | ≤ 3 s | FallGuard N1 | |
| Movement → dashboard | < 10 s | HW7 | |
| Escalation → calls dialing | ≤ 10 s | new | |
| Conversation agent reply time (S) | ≤ 3 s | new | |
| Detections caused by the fan in 10 min | report | HW7 test plan | |
| Planted cases the analyst agent flags with correct evidence | all of them | new | |
