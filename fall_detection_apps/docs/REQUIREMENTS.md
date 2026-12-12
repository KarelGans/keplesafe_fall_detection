# Keplesafe — Requirements (baseline v1)

**Status:** agreed baseline, Wed 9 Dec 2026 · **Demo:** Fri 11 Dec 2026

**Related documents:**
- [DASHBOARD.md](DASHBOARD.md): dashboard pages and user stories
- [API.md](API.md): every endpoint and message
- [CHECKPOINTS.md](CHECKPOINTS.md): plan to Friday
- [ADR 0008](adr/0008-voice-only-confirmation-and-conversation-agent.md): why voice can cancel and what the LLM may do

Requirement IDs carry a priority: **M** = must for Friday, **S** = should, if time, **L** = later.

---

## 1. Purpose

**Keplesafe** protects elders who live alone. The name is a play on the Indonesian word *kepleset* ("to slip") and *safe*.
1. A UWB radar detects a possible fall.
2. A phone in the room asks the elder by voice whether they are OK.
3. If they fell, need help, or don't answer, Keplesafe calls the hospital line and the family automatically.

A monitoring dashboard shows every elder, every incident, and analytics of daily movement.

An **analyst agent** reviews every elder's movement patterns each day, to catch what people can miss, such as little movement in the house or bedroom movement at night. It suggests visits, and the monitoring staff check each suggestion.

The guiding rule is **recall first**. A false alarm costs a question or a phone call; a missed fall can cost a life. The voice confirmation absorbs the false alarms, so the detector can stay sensitive.

Keplesafe is a term project for the NYCU Fog Computing course. Everything runs in English.

## 2. People

| Who | What they do with Keplesafe |
|---|---|
| Elder (lives alone) | Answers the phone's questions by voice. Wears nothing and presses nothing. |
| Family | Receive automatic calls. |
| Hospital line | Receives automatic calls. It is a configured number: a teammate's phone in the demo, and never 119. |
| Monitoring staff | Use the dashboard on the server laptop to watch every elder, follow incidents, read analytics and download reports. They check the analyst agent's visit suggestions, and plan visits. |

## 3. Decisions

| # | Decision |
|---|---|
| D1 | The elder confirms **by voice on a dedicated Android phone** placed in the room. There is no button. |
| D2 | Escalation **automatically calls the hospital line and the family at the same time**, using Twilio. 119 is never called automatically. |
| D3 | When the elder says "I fell, but I'm OK", the phone asks **"Can you get up by yourself?"**. If they say yes and the radar then sees them move, only the family is called. If they say no, or stay silent, the hospital and the family are called. |
| D4 | A spoken **"I'm OK" counts only once the radar sees movement**. The window is 1 minute if the radar has seen no movement since the fall, otherwise 5 minutes. With no movement, the phone asks again. After two failed checks, the family is called and the incident is flagged. Silence escalates. |
| D5 | **Changed 11 Dec: the conversation agent decides.** After a fall, an LLM agent talks with the elder, hears their recorded answers, judges how serious it is and decides who is called (nobody, the family, or the hospital and the family). There is no keyword override, no movement check and no deadline on its decision. The fixed rules take over only when the agent can't answer: OpenRouter fails or times out, the reply is unusable, or it hasn't decided after 5 turns. The analyst agent assists staff with visits and reports. Both run on free NVIDIA Nemotron models through **OpenRouter**. |
| D6 | **The radar PC only detects and posts** to our API. Everything else runs on **one server laptop**, which the radar PC and the phone reach through a Cloudflare tunnel (HTTPS). |
| D7 | **English everywhere**: phone voice, speech recognition, answer parsing, calls, dashboard, reports, agents. |
| D8 | Deadline Fri 11 Dec. Priorities are M, S and L. |
| D9 | **No login, no roles.** The dashboard runs on one device, the server laptop, and shows every elder. Because there is no login, it listens on **localhost only**. The tunnel exposes only the radar PC and phone endpoints. |
| D10 | **The analyst agent concludes when a visit is needed**, from the analytics: for example little movement in the house, or unusual habits such as bedroom movement at night. Each reason shows the numbers behind it. **Monitoring staff cross-check every suggestion**: they accept it, change the date, or dismiss it with a note. The server computes the signals the agent reads; if the agent is unavailable, fixed rules suggest the date instead. One person watching many elders over many days can miss a slow change; the agent's job is to see it, and the staff's job is to judge it. |
| D11 | The **React dashboard has 5 pages**: Monitoring, Elder, Incident, Analytics and Reports. Its design follows the dataviz skill's rules. |
| D12 | The phone runs a **React Native (Expo) app**, built now. The same app built for the browser, served by the server at `/phone/`, is the fallback and uses the same endpoints. The app's go/no-go is Fri 10:00. |
| D13 | The dashboard shows **about 15 simulated elders plus 1 live elder**. Every simulated elder is labeled "Simulated" wherever it appears. |

## 4. System overview

### 4.1 Devices

| Device | Runs | Talks to |
|---|---|---|
| **Radar PC** (Windows, Novelda SDK) | The detector service, and nothing else | The server, through the tunnel: fall events, and activity every 2 s |
| **Server laptop** | One Python process with two ports:<br>• the **public port**, which the tunnel forwards, serves the radar PC and phone endpoints;<br>• the **local port**, 127.0.0.1 only, serves the dashboard and its API.<br>The same process runs the hub, the call dispatcher, both agents, SQLite and the simulator. | Twilio and OpenRouter (outbound) |
| **Android phone** (in the room) | The Expo app, or the web page as the fallback. It speaks and listens. | The server, through the tunnel |
| **Twilio** | Phone calls | The hospital line and the family |

### 4.2 Diagram

```
 HOME                                       SERVER LAPTOP (one Python process)
+---------------------------+  HTTPS     +------------------------------------------------+
| Radar PC (Windows)        |  (tunnel)  | PUBLIC PORT (tunneled)                         |
| X7F202 -> detector service| ---------> |   radar PC endpoints: fall events, activity    |
+---------------------------+            |   phone endpoints: stream, answers, heartbeat  |
+---------------------------+ <--SSE---- |                                                |
| Android phone (Expo app)  | --answers->|   HUB (rule engine, timers) --> Twilio calls   |
+---------------------------+            |   conversation agent --> OpenRouter (Nemotron) |
                                         |   SQLite                                       |
                                         | LOCAL PORT (127.0.0.1 only)                    |
                                         |   dashboard API + React dashboard              |
                                         |   analyst agent --> OpenRouter (Nemotron)      |
                                         +------------------------------------------------+
```

### 4.3 The fog-computing point

The radar PC handles about **0.9 MB/s** of raw radar data: 500 frames/s × 2 receivers × 112 range bins × I/Q × 4 bytes. It turns this into about **75 B/s** of events and activity samples, so roughly **10,000× less data** leaves the home. Raw radar data never leaves the radar PC.

### 4.4 Tech stack

| Part | Tools |
|---|---|
| Radar | Novelda X7F202 on USB (FT4222H bridge), firmware RadarDirect 6.11.5, mode `1tx500` (500 frames/s), range 0.8–5.0 m. Wall-mounted 2.1 m high, not tilted (0°), as in the training recordings. |
| Radar PC | Windows 10/11 x64, Python 3.10 (required by the SDK) in a `uv` environment, Novelda X7 SDK 0.6 (`PySignalFlow`), `novelda-uwb-demos`, `x7_probe.py` |
| Detector | The `fallguard` package from the classifier repo: `X7RadarSource` or `ReplaySource` → `FallDetector` → `FallEvent`, `ActivityState`; numpy 1.26.4, scipy 1.15.3 |
| Detector service (new) | `edge/detector_service.py`: adds the device ID and wall-clock time, then POSTs with `urllib` and retries with backoff. Its configuration lives in `edge/config.json`. |
| Server | Python 3.12 and FastAPI, with two Uvicorn servers (public port and local port) in one process, run with `uv`. SSE uses Starlette's streaming responses, with no extra package. |
| Hub | `server/keplesafe/hub.py`: the §5 state machine, with FallGuard's English answer parser (`assistant.py`) reused as is. FallGuard's `manager.py` assumed one machine and taps on a screen, so the flow was rewritten from it. A clock step every 0.25 s drives the timers, and each incident stores its timers in SQLite. |
| Phone app | Expo (React Native + TypeScript), installed as a development build on an Android 12+ phone. Libraries: `expo-speech`, `expo-speech-recognition`, `react-native-sse`, `expo-keep-awake`, and `expo-notifications` with FCM (S). |
| Phone web fallback | The phone app itself, built for the browser (`npm run export:web`) and served by the server at `/phone/`. In a browser it uses `speechSynthesis`, `webkitSpeechRecognition` and the Screen Wake Lock. |
| HTTPS | Cloudflare Tunnel (`cloudflared`), forwarding the public port only |
| Calls | Twilio Programmable Voice REST API (`Calls.json` with inline `<Say>`), sent through FallGuard's `twilio_call` |
| Agents | OpenRouter through the `openai` package (base URL `https://openrouter.ai/api/v1`), using NVIDIA Nemotron models pinned in `.env` |
| Database | SQLite in WAL mode, through `sqlite3` |
| Analytics | pandas |
| Dashboard | React + TypeScript on Vite, with React Router, TanStack Query and Table, Tailwind CSS, shadcn/ui, lucide-react, Recharts, date-fns and `react-to-print`. Types are generated from FastAPI's OpenAPI by `openapi-typescript`. |
| Report text fallback | Jinja2 templates |
| Simulator | `sim/generate.py` (numpy, pandas) |
| Secrets | A `.env` file read with python-dotenv, kept out of git |
| Shared | Git and GitHub, `uv`, pytest, GitHub Actions, Node.js LTS and npm, Expo CLI and EAS, Playwright (S) |

**Folders:**
- `edge/`: the detector service that runs on the radar PC, and `fake_radar.py`, which stands in for it
- `server/`: the `keplesafe` package (hub, public and local APIs, the API call simulator) and its `tests/`
- `config/`: `seed.example.json`; the real `seed.json` stays out of git
- `dashboard/`: the React app
- `phone-app/`: the Expo app
- `sim/`, `docs/`, `tests/`

## 5. How a fall is handled

### 5.1 States

| State | Phone says | What happens next |
|---|---|---|
| **ASKING**: 60 s; asks again at 30 s | "Possible fall detected. Are you OK? Say 'I'm OK', or say 'Help'." | HELP → ESCALATED<br>FELL_OK → GET_UP<br>OK → MOVE_CHECK<br>No clear answer within 60 s → ESCALATED |
| **GET_UP**: 60 s | "Can you get up by yourself? Say 'Yes' or 'No'." | YES → MOVE_CHECK (1 min), then a family-only call<br>NO, HELP or silence → ESCALATED |
| **MOVE_CHECK**: 1 min if there was no movement since the fall, otherwise 5 min | "OK. I will keep watching for a few minutes." | Movement → CLOSED<br>No movement → back to ASKING<br>Second failed check → family-only call, and the incident is flagged |
| **ESCALATED** | "I am calling the hospital and your family now. Please stay still." | Staff resolve it on the Incident page → RESOLVED |
| **CLOSED / RESOLVED** | "Thank you. I will keep watching over you." (CLOSED only) | The outcome is saved as a label for retraining |

If the radar goes offline during ASKING, GET_UP or MOVE_CHECK, the incident moves to ESCALATED. Losing information counts as "not moving".

### 5.2 Timers (configurable defaults)

| Setting | Default |
|---|---|
| ASKING timeout | 60 s, asking again at 30 s |
| GET_UP timeout | 60 s |
| MOVE_CHECK window | 60 s if the radar has seen no movement since the fall, otherwise 300 s |
| Failed MOVE_CHECKs before a family-only call | 2 |
| Radar marked offline | after 10 s without activity |
| Phone heartbeat | every 30 s |
| Phone marked offline | after 90 s without a heartbeat |
| Activity sample | every 2 s |
| Call attempts | 3 per number, 2 s backoff, 10 s timeout per attempt |
| Conversation agent timeout | 3 s |
| Visit base interval | 30 days, set per elder |

### 5.3 Other things the phone says

| When | Phone says |
|---|---|
| Asking again at 30 s | "I did not hear you. If you are OK, say 'I'm OK'. If you need help, say 'Help'." |
| The answer was unclear | "Sorry, I did not catch that. Say 'I'm OK', or say 'Help'." |
| The answer to "Can you get up?" was unclear | "Sorry, I did not catch that. Can you get up by yourself? Say 'Yes' or 'No'." |
| No movement after "I'm OK": asking again | "I have not seen you move. Are you OK? Say 'I'm OK', or say 'Help'." |
| Another fall while waiting for movement | "Another fall was detected. Are you OK? Say 'I'm OK', or say 'Help'." |
| The first escalation call connects | "Help is on the way. Please stay still." |
| Family-only call | "OK. I will let your family know." |
| Nobody could be reached | "I could not reach anyone. Please call out loudly, or bang on the floor or a wall." |

### 5.4 What the calls say

Twilio reads each message twice, in English. In drill mode, every message starts with "This is a test."

| Call | Message |
|---|---|
| Escalation (hospital and family) | "This is an automated alert from Keplesafe. {name} at {address} may have fallen in the {room} at {time}. {reason}. The sensor {has / has not} seen movement since. Please check on them now." |
| Family-only, after "I fell, but I'm OK" | "This is an automated message from Keplesafe. {name} had a fall in the {room} at {time}. They said they are OK and got up by themselves. The hospital was not called." |
| Family-only, after two failed movement checks | "This is an automated message from Keplesafe. {name} said they were OK after a possible fall in the {room} at {time}, but the sensor has not seen them move since. Please check on them." |

`{reason}` is one of:
- "They asked for help"
- "They said they cannot get up"
- "They did not answer for 60 seconds"
- "The sensor stopped working"

### 5.5 How answers are classified

| The elder says | Class |
|---|---|
| "I'm OK", "I'm fine", "I'm alright", "I didn't fall", "No, I didn't fall" | OK |
| "I fell but I'm OK", "I fell, I'm fine" | FELL_OK |
| "Help", "Help me", "I'm hurt", "It hurts", "I can't get up", "I'm not OK", "Not fine", "Call an ambulance" | HELP |
| "Yes", "I'm up", "I can" (in GET_UP) | YES |
| "No", "I can't" (in GET_UP) | NO |
| Anything else, a low-confidence transcript, or silence | UNCLEAR |

Three rules apply on top of the table:
- **Help words win.** "I'm OK but my hip hurts" is HELP.
- **A negation turns an OK word into HELP.** "Not OK" and "not fine" are HELP.
- **"Didn't fall" is OK, not FELL_OK.**

## 6. Requirements

### DET: detector service (radar PC)
- **DET-1 M** The radar PC runs only the detector service, either on the live X7F202 or on replayed clips.
- **DET-2 M** Within 1 s of each `FallEvent`, the service POSTs `/api/v1/fall-events` with the device ID, a unique event ID and the time of the fall.
- **DET-3 M** Every 2 s, the service POSTs `/api/v1/activity` with whether there is movement. This doubles as the heartbeat.
- **DET-4 M** If the server is unreachable, the service retries with backoff and keeps unsent data in memory, sending fall events first. The server ignores duplicate event IDs.
- **DET-5 M** The threshold setting, standard (1.0 m/s) or sensitive (0.75 m/s), is configurable. The CP7 staged test decides which one to use.
- **DET-6 L** Later work:
  - several rooms, one radar PC each;
  - 30 or more recorded falls;
  - detecting a still person through presence or breathing;
  - posture and walking speed;
  - keeping raw clips around incidents.

### HUB: rule engine (server)
- **HUB-1 M** The hub maps each device to an elder and a room, and keeps every device's latest radar state. A radar with no activity for 10 s is marked offline.
- **HUB-2 M** One state machine runs per incident (§5.1), following FallGuard's rules and reusing its English answer parser.
- **HUB-3 M** A fall event that arrives while an incident is open joins that incident instead of opening a new one. *(11 Dec)* It is never silent: while help is coming the phone says "I noticed another fall. Help is already on the way. Please stay still.", and when the agent is staying with the elder (AGT-9) it asks about the new fall at once.
- **HUB-4 M** Incidents are stored in SQLite and resume after a server restart.
- **HUB-5 M** *Changed 11 Dec.* When the conversation agent is on (`CONVERSATION_AGENT_ENABLED=true`), it decides each incident (D5). No dashboard action sits in the decision path. If the agent fails, the rules carry on alone.
- **HUB-6 S** Each incident's outcome is kept as a fall or non-fall label for retraining.

### CNF: confirmation by voice
- **CNF-1 M** The phone stays in the room, charging, with the app open and the screen awake. Within 3 s of a fall it asks the ASKING question, and repeats it until it gets an answer.
- **CNF-2 M** The phone listens (en-US) only while waiting for an answer, never while it speaks. *(Changed 11 Dec)* With the conversation agent on, **every recorded answer is kept** on the server laptop, never on the public port, so the monitor can play it. Resolving the incident as not a fall deletes its recordings; a real fall or unknown keeps them. With the fixed rules and on-device recognition, the audio never leaves the phone and only the text is kept.
- **CNF-2b M** *(11 Dec)* **The phone waits for the elder.** It waits up to 15 s for a human voice (a bang, a click or a fan doesn't count). Once the elder speaks, it records until they have been quiet for 2 s, or have talked for 15 s, and keeps 1 s before the voice started. If nobody speaks it sends the 15 s anyway, for the agent and the monitor. The screen says "Listening…", then "I hear you… Take your time." An answer cut short by something newer (help called, the family on the line) is still sent and kept, but not judged.
- **CNF-3 M** The hub classifies every answer as described in §5.5. Help words win, and negations are handled.
- **CNF-4 M** OK → MOVE_CHECK (D4).
- **CNF-5 M** FELL_OK → GET_UP (D3).
- **CNF-6 M** Silence or an unclear answer leads to asking again at 30 s, and to escalation at 60 s. The timers run on the server, so a dead phone still leads to escalation.
- **CNF-7 L** Offline speech recognition on the server, a wake word, a dedicated room unit, other languages.

### APP: phone app (React Native + Expo)
- **APP-1 M** The Expo app is installed on the demo phone as a development build. It pairs once with the server, using the server URL and a phone token from the seed file, typed in or scanned as a QR code.
- **APP-2 M** The app keeps the event stream open and reconnects on its own. It sends a heartbeat every 30 s.
- **APP-3 M** On a prompt, the app speaks (en-US), then listens, then posts the transcript. It never listens while speaking.
- **APP-3b M** *(11 Dec)* **One voice for everything:** every sentence, fixed or the agent's, is said by the server's human-sounding female voice (Kokoro `af_heart`, API.md §3.6). Sentences are said one after another, never cutting each other off. Only a sentence the server can't give is said by the phone's own voice, and then by its most natural female English voice.
- **APP-3c M** *(11 Dec)* When the family is put through (ESC-10), the phone says so, shows "On the line: Lin Hui (daughter)" for the whole call, and stops listening and recording.
- **APP-4 M** The app has one large, simple screen: what the phone just said, a "Listening…" indicator, and the current state, e.g. "Calling your family and the hospital". The screen stays awake.
- **APP-5 S** Push wake-up: a high-priority notification with sound alerts a locked phone and opens the app (`expo-notifications`, FCM).
- **APP-6 L** A full-screen alarm-style alert and alarm-volume audio (Notifee), kiosk mode, Play Store release, iOS.
- **APP-7 M** Fallback: the same app built for the browser, served by the server at `/phone/` and opened through the tunnel (the microphone needs HTTPS). It uses the same endpoints. If the installed app isn't stable by Fri 10:00, the demo uses the web page.

### AGT: LLM agents (OpenRouter, NVIDIA Nemotron)
- **AGT-1 M** *(changed 11 Dec)* **Conversation agent.** After a fall it talks with the elder through the phone. Each turn it hears the recorded answer (or reads typed text), with the conversation so far and whether the radar saw movement. It returns JSON: `{heard, assessment: ok|fell_but_ok|needs_help|unclear|no_response, severity: none|low|high, pain, can_get_up, action: continue|close|call_family|call_hospital_and_family, reply}`.
- **AGT-2 M** The agent decides alone: `close` ends the incident as not a fall, `call_family` calls the family only, `call_hospital_and_family` escalates, and `continue` asks one more question. Silence or answers that make no sense twice lead to the hospital and family.
- **AGT-2b M** *(11 Dec)* **Certainty.** The agent establishes three facts from what the elder says: did they fall, are they hurt, and (if they fell) can they get up. A greeting such as "Hello, can you hear me?" answers none of them. The server enforces it: `close` only when the elder said they did not fall and are not hurt; `call_family` only when they fell, are not hurt and can get up. Otherwise the phone asks the missing question, and if it is still not certain after 6 turns, the hospital and family are called.
- **AGT-3 M** The fixed rules (§5) take over when OpenRouter fails, times out (45 s), answers with something unusable, or the agent hasn't decided after 5 turns. When the phone sends no recording at all, that counts as a turn and the agent decides.
- **AGT-4 M** The first question is a fixed sentence: it has to play within 3 s of the fall, too soon to ask the model. The agent words everything after it, in short, calm sentences, with no medical advice. Both are said in the same voice (APP-3b).
- **AGT-5 M** Only free models (`:free`) may be used; the server refuses any other. Sent: the recordings and the conversation (with whether a voice was heard), and whether the radar saw movement. Never a name, an address or a phone number. The recordings go to a free model that may keep what it receives.
- **AGT-6 M** The **analyst agent** uses the larger Nemotron model. It reviews every elder's analytics and concludes when a visit is needed (VIS-2 to VIS-4). It also writes the report summaries (RPT-2).
- **AGT-7 M** Its visit conclusion is JSON: `{visit_needed, visit_by, urgency: low|medium|high, reasons: [{finding, evidence}], confidence}`. The evidence may only cite numbers the server gave it.
- **AGT-8 M** The agent runs:
  - every morning at 07:00, for every elder;
  - after an incident is resolved;
  - on demand, through "Check again" on the Elder page.

  It receives aggregated numbers and the elder's first name only. If it fails, the fallback rules (VIS-6) and the report template (RPT-2) take over.
- **AGT-9 M** *(11 Dec)* **The agent stays with the elder.** Once it has called for help (hospital and family, or family only), the agent keeps the elder company until staff resolve the incident:
  - its decision tells the elder who it is calling, that their family will be put through to this phone, and that it is staying with them;
  - it keeps quiet while the family is on the line (ESC-10), and checks in before and after: every 40 s it tells the elder how the calls are going ("Your daughter knows, and help is on the way") and, every other time or so, asks how they feel and records the answer;
  - it notes what it learns (where it hurts, whether they can move, what the family said) in the timeline, and the Incident page lists the notes under "What the conversation agent learned";
  - it can call the hospital when only the family was called and the elder gets worse, stops answering twice, or doesn't move; it can never cancel help. Its reason goes into the hospital's call;
  - it says goodbye only in the family-only case, after the family has talked with the elder and the elder says they are fine. The server enforces this;
  - it stops after 12 check-ins (`CONVERSATION_COMPANION_MAX_TURNS`), after 3 failures in a row (the phone then says a fixed sentence), or when nobody could be reached (the alarm takes over, ESC-4);
  - it is told how each call stands by role only ("their daughter"), never a name or a number.

### ESC: automatic calls
- **ESC-1 M** Escalation calls the hospital line and the family at the same time. Each message is read twice (§5.4).
- **ESC-2 M** The message says who it is about, the address, the room, the time, why the incident escalated, and whether the radar has seen movement since the fall.
- **ESC-3 M** Each number gets up to 3 tries. Call results appear on the Incident page.
- **ESC-4 M** If no call connects, the incident shows as "Nobody reached" in red on the dashboard, and the phone sounds an alarm.
- **ESC-5 M** 119 is never called automatically. The hospital line is a configured number; in the demo it is a teammate's phone.
- **ESC-6 M** If the radar goes offline during an open incident, the system escalates.
- **ESC-7 M** Family-only calls say exactly what happened (§5.4) and never call the hospital.
- **ESC-8 M** Drill mode runs the whole chain with test calls.
- **ESC-9 L** "Press 1 if you are handling this", SMS or LINE, an ordered call list with acknowledgement.
- **ESC-10 M** *(11 Dec)* **The family is put through to the elder.** When the conversation agent calls the family, the call is bridged: a short introduction ("… I am putting you through to the phone in their room now"), then the family talks with the elder through the room phone. The hospital line keeps its message call. Today the calls are pretend calls: the family "talks" for 40 s and the phone shows it is simulated. With Twilio the bridge is a conference that the room phone joins (API.md §5.1b); not built yet.

### DSH: dashboard (details in [DASHBOARD.md](DASHBOARD.md))
- **DSH-1 M** No login. The dashboard and its API listen on localhost only; the tunnel exposes only the radar PC and phone endpoints.
- **DSH-2 M** P1 Monitoring shows a tile for every elder, sorted by urgency: nobody reached, emergency, asking, sensor offline, inactive, OK.
- **DSH-3 M** P3 Incident shows the live timeline and lets staff resolve the incident. An alert banner with a sound appears on every page.
- **DSH-3b M** *(11 Dec)* **The monitor listens and decides.** The Incident page plays every recorded answer, in order, with what the agent heard in it. Staff can then:
  - **call for help now** (API.md §4.8b): while the phone is still asking, or on an incident the system closed by itself, which opens again. The phone tells the elder, and the hospital and the family are called;
  - **resolve it without calling** while the phone is still asking (it stops asking), or **label** an incident the system closed by itself;
  - "Not a fall" deletes the recordings; "Real fall" and "Unknown" keep them.
- **HUB-5 note** *(11 Dec)* Staff calling for help is the one dashboard action in the decision path: it can only add help, never cancel a call already made.
- **DSH-4 M** P2 Elder shows the elder's information, rooms, hourly movement chart, night chart, statistics and incidents. It also shows the next visit, and the agent's visit suggestion for staff to review.
- **DSH-5 M** P4 Analytics shows all incidents, with filters.
- **DSH-6 M** P5 Reports produces a summary to download as a PDF.
- **DSH-7 S** A dark theme, a summary row and search on Monitoring, and CSV export.
- **DSH-8 L** Login and roles, a settings page, a devices page, a visits page for all elders, several companies.

### ANA: analytics
- **ANA-1 M** Minutes with movement per hour, per room, for any day, built from the 2 s activity samples.
- **ANA-2 M** Active time per day, compared with the elder's own 14-day average.
- **ANA-3 M** Detection statistics, per elder and across all elders: detections, confirmed falls, false alarms, hospital calls, family-only calls, answer time and call time (definitions in §8).
- **ANA-4 S** An inactivity alert when no room sees movement for N hours (default: 4 h between 07:00 and 22:00). The alert names the last room with movement.
- **ANA-5 M** Night activity per room, compared with the elder's own average. It covers bedroom movement in the deep night (00:00–05:00) and bathroom visits at night. Both the analyst agent and the staff use it.
- **ANA-6 S** Daily routine markers for the analyst agent: first and last movement of the day, kitchen use at meal times, and the longest still period.
- **ANA-7 L** Trends over months, walking speed.

### RPT: reports
- **RPT-1 M** The Reports page takes one elder or all elders and a day, week or month. The report shows key numbers, the movement chart, incidents and false alarms, and the next visit.
- **RPT-2 M** The analyst agent writes a short summary from those numbers only. If it fails, a template writes the summary, and the report says which one wrote it.
- **RPT-3 M** "Download PDF" produces an A4 PDF with sharp charts.
- **RPT-4 S** A list of every false alarm (time, room, answer), and a comparison with the previous period.
- **RPT-5 L** Scheduled reports, sharing with family.

### VIS: next-visit planner (the analyst agent concludes, staff cross-check)

**Why an agent:** one person watching many elders over many days can miss a slow change, such as an elder moving a little less each day, or getting up at night more often. The analyst agent reads every elder's numbers every day, so nothing goes unlooked-at. A person still judges each conclusion before it sets a visit.

- **VIS-1 M** Every day, the server computes **signals** for every elder from the analytics (table below). They are plain numbers and comparisons, so they can be reproduced and checked.
- **VIS-2 M** The **analyst agent** reviews each elder's signals and daily patterns. It concludes whether a visit is needed, by which date, and how urgent it is. It may also point out patterns the table doesn't cover, for example the kitchen not being used at meal times.
- **VIS-3 M** Every reason shows the numbers behind it, e.g. "Bedroom movement between 00:00 and 05:00 on 5 of the last 7 nights; usually 1 night in 7". The server checks each cited number against the data and drops any reason that doesn't match.
- **VIS-4 M** **Monitoring staff cross-check every suggestion** on the Elder page: they **accept** it, **change the date**, or **dismiss** it with a note. Until then, the Monitoring tile shows "Visit suggested: review".
- **VIS-5 M** The next visit is the earlier of two dates:
  - the routine date: the last visit plus the base interval (30 days by default, set per elder);
  - the date of an accepted (or changed) suggestion.
- **VIS-6 M** If the agent is unavailable, the fixed rules in the table suggest the date instead, labeled "from rules". Staff review it the same way.
- **VIS-7 M** Staff record a visit on the Elder page: date, visitor, type (care or device) and notes. Signals from before the visit stop counting.
- **VIS-8 S** Device visits when a radar or phone has been offline for more than 24 h, and a suggested time of day to visit, based on when the elder is usually active.
- **VIS-9 L** Calendar and scheduling, route planning, a visits page for all elders, and letting the agent learn from staff decisions.

The signals and fallback rules are first values kept in config. They are not clinically validated.

| Signal (since the last visit) | What it may mean | Fallback rule: visit within |
|---|---|---|
| An escalated incident | A fall or an emergency happened | 2 days |
| An inactivity alert (ANA-4) | Possible collapse or illness | 2 days |
| **Little movement in the house:** active time below 70% of the 14-day average on 3 of the last 5 days | Illness, low mood, decline | 3 days |
| **Bedroom movement at night:** movement in the bedroom in the deep night (00:00–05:00) on 3 or more of the last 7 nights, when it is usually 1 or fewer | Restless nights, pain, confusion | 7 days |
| Night bathroom trips at least twice the average on 3 of the last 7 nights | Possible infection, sleep problems | 7 days |
| 3 or more false alarms in 7 days | Unsteadiness, or a sensor that needs adjusting | 7 days |
| Radar or phone offline for more than 24 h | A device problem | 1 day (device visit) |
| (S) Kitchen unused at meal times on 2 of the last 3 days | Not eating | 3 days |
| (S) First movement of the day at least 2 h later than usual on 3 of the last 5 days | A change in sleep or health | 7 days |

### SIM: simulated elders
- **SIM-1 M** The simulator creates about 15 elders with 21 days of activity in 4 rooms (bedroom, bathroom, kitchen, living room). Each elder has a daily routine and a last-visit date.
  - Planted cases: little movement in the house (declining activity), bedroom movement at night (restless nights), more night bathroom trips, a long still period, false alarms, an escalated fall, and one elder overdue for a visit.
  - Every simulated elder is labeled "Simulated" on tiles, charts, pages and reports.
  - The real radar room appears as the one live elder.

## 7. Non-functional requirements

| Area | Requirement |
|---|---|
| Latency | Movement → phone question ≤ 3 s. Movement → dashboard < 10 s. Escalation → calls dialing ≤ 10 s. |
| Fail-safe | Silence, unclear answers and radar loss all escalate. Agents never block the rules. |
| Privacy | • No camera.<br>• Raw radar data stays on the radar PC.<br>• *(11 Dec)* With the conversation agent on, the recorded answers are kept on the server laptop only (local port, never tunneled) and deleted when the incident is resolved as not a fall. With the fixed rules and on-device recognition, audio never leaves the phone.<br>• Transcripts reach OpenRouter only when the conversation agent is on.<br>• The analyst agent receives aggregated numbers and the elder's first name only.<br>• The dashboard has no login, so it is never exposed through the tunnel.<br>• Keys live in `.env`, never in git. |
| Reliability | Incidents survive a server restart. The radar PC retries. Drill mode tests the whole chain. |
| Usability | The elder only speaks, and the phone talks slowly and clearly. On the dashboard, an elder is one click from their tile and an incident is one click from the elder or the banner. |
| Language | English everywhere. |

## 8. Definitions (used by the statistics)

| Term | Meaning |
|---|---|
| Incident | Everything that follows one detection, including detections that joined it |
| Detection | An incident opened by a fall event |
| Confirmed fall | The elder said they fell (FELL_OK), or staff resolved the incident as "real fall" |
| False alarm | The incident closed after "I'm OK" plus movement, or staff resolved it as "not a fall" |
| Hospital call | The incident escalated, and the hospital line and family were called |
| Family-only call | "I fell, but I'm OK" + got up, or two failed movement checks |
| Answer time | From the first question to the first answer that isn't UNCLEAR |
| Call time | From escalation to the first call that connects |
| Minutes with movement | In a given hour, the number of minutes with at least one sample where the person was moving (0–60) |
| Active time | Minutes with movement in a day, summed over all rooms |
| Night | 22:00 to 06:00 |
| Deep night | 00:00 to 05:00 |
| Visit suggestion | The analyst agent's conclusion for one elder: whether a visit is needed, by when, and why. It waits for staff to accept, change or dismiss it. |

## 9. Data model (SQLite)

The full schema, with the diagram, keys and indexes, is in [ERD.md](ERD.md).

| Table | Key columns |
|---|---|
| `elders` | id, name, age, address, notes, visit_interval_days |
| `rooms` | id, elder_id, room_name (bedroom, bathroom, kitchen or living_room) |
| `devices` | id, kind (radar or phone), elder_id, room_id (radars only), secret_hash, last_seen_at; for phones only: push_token |
| `contacts` | id, elder_id, name, relation, phone, role (family or hospital) |
| `incidents` | id, elder_id, room_id, state, opened_at, closed_at, deadline_at, outcome (closed_ok, family_only, escalated or open), resolution (real_fall, not_a_fall, unknown or null), resolution_note, resolved_by, current_prompt_id, move_check_failures, flags (ok_without_movement, nobody_reached) |
| `fall_events` | event_id (unique, so retried POSTs are ignored), device_id, incident_id, at |
| `incident_events` | id, incident_id, at, kind (detection, question, answer, decision, call, agent, state, resolve), text, data_json |
| `calls` | id, incident_id, contact_id, purpose (escalation or family_only), attempt, twilio_sid, status, started_at, answered_at, ended_at |
| `activity_samples` | device_id, at, moving. Kept for 7 days. |
| `activity_minutes` | elder_id, room_id, minute_start, moving |
| `daily_signals` | elder_id, date, signal, value, baseline, window_days. The VIS-1 signals that the analyst agent reads. |
| `visits` | id, elder_id, date, visitor, type (care or device), notes |
| `visit_suggestions` | id, elder_id, created_at, source (analyst_agent or rules), model, visit_needed, visit_by, urgency, reasons_json, status (pending, accepted, changed, dismissed or not_needed), reviewer, reviewed_at, review_note, final_date |
| `reports` | id, created_at, elder_id (null means all elders), period, date, payload_json, written_by (analyst_agent or template), model |

## 10. Known limits (say these in the demo)

- **A motionless person is invisible to the radar.** Silence therefore escalates, and ANA-4 adds an inactivity alert.
- **A fast fall looks like dropping into a chair or jumping.** Expect many questions; the statistics track them.
- **Only 4 falls have been recorded.** Friday's staged test is the first real measurement of the detector.
- **Everything after the radar PC needs the internet**: the tunnel, Twilio, OpenRouter, and speech recognition when the phone lacks the offline English pack. If the home internet is down, a fall is reported only when it comes back. There is no local alarm, because the radar PC only detects.
- **A quick tunnel changes its URL whenever `cloudflared` restarts.** A named tunnel keeps a stable address.
- **A spoken "I'm OK" can be wrong**, for example when it comes from a TV. The movement check (D4) handles this.
- **There is only one radar**, so the other elders and rooms are simulated and labeled as such.
- **Visitors and pets** trigger detections and count as movement.
- **The visit signals and fallback rules are first guesses**, not clinical guidance.
- **The analyst agent can be wrong or miss something.** Staff review every suggestion, and every reason shows its numbers so it can be checked.
- **The family call is simulated.** The agent "puts the family through" and the phone shows it, but nobody speaks until the Twilio bridge (API.md §5.1b) is built.
- **The server laptop must not sleep.** The server asks Windows to stay awake while it runs (the screen may still turn off). A closed lid or a power cut still stops it.
- **The voice takes 1–2.5 s for a new sentence** on the server laptop, on top of the agent's 5–15 s to answer. The phone says "One moment, please." meanwhile.

## 11. What we reuse

From `../fallguard_backup_before_phone_removal_20261209.zip` (FallGuard v1.1.0), into `server/hub/` and `server/phone/`:
- `fallguard/alerting/*`: the state machine, rules, answer parser, messages, and notifiers including `twilio_call`
- `fallguard/web/*`: the phone web app, which becomes the fallback
- `config/node.example.json`: the timer values
- `docs/API.md`, `docs/adr/0005–0007`, `tools/measure_latency.py`
- `tests/test_alerting.py`, `tests/test_assistant.py`, `tests/test_notifiers.py`

`node.py` and `server.py` are **not** reused, because they ran detection and alerting on one machine.

From `../fall_classifier_based_on_uwb_sensor/`, used on the radar PC:
- `fallguard/detector.py`, `fallguard/sources.py`, `x7_probe.py`, `models/fall_model.json`
- the interface described in `docs/DESIGN.md` §5.3

## 12. Later (not for Friday)

| Area | Later work |
|---|---|
| Hardware | Several rooms and radars; still-person presence or breathing; posture; walking speed |
| Phone | A full-screen alarm and alarm-volume audio, kiosk mode, store release, iOS, offline recognition on the server, a wake word |
| Calls | Acknowledgement by keypress, SMS or LINE, an ordered call list, two-way audio |
| Dashboard | Login and roles, settings, devices and visits pages, several companies |
| Analytics and reports | Trends over months, scheduled reports, sharing with family, letting the analyst agent learn from staff decisions |

## 13. Traceability to the original brief

| Original brief | Requirements |
|---|---|
| Detect falls; the radar PC only detects and posts | DET |
| The hardware asks for confirmation; if it isn't a fall, carry on | CNF, APP |
| A fall leads to calls to the hospital and family | ESC |
| An agent as the central hub; LLM agents | HUB, AGT |
| Monitoring tiles that open the Elder page | DSH-2, DSH-4 ([DASHBOARD.md](DASHBOARD.md) P1, P2) |
| Movement per hour, per room | ANA-1 (US-2.3) |
| Statistics on detected falls and false alarms | ANA-3 (US-2.4) |
| Analytics with filters | DSH-5 (P4) |
| Reports as PDF | DSH-6, RPT |
| When the next visit should be: concluded by the agent, cross-checked by staff | VIS, AGT-6 to AGT-8, ANA-5 |
| Project name: Keplesafe | §1 |
| No login | D9, DSH-1 |
| English | D7 |
| Prefer false positives to false negatives | CNF-3, CNF-4, CNF-6, ESC-6, D4 |

Every M requirement appears in at least one exit criterion in [CHECKPOINTS.md](CHECKPOINTS.md).
