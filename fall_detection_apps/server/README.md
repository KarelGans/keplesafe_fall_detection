# Keplesafe server

The server runs the rules for every fall (the hub), stores everything in SQLite, and talks to the radar PC, the phone and the dashboard. It follows [docs/API.md](../docs/API.md), [docs/ERD.md](../docs/ERD.md) and the flow in [docs/REQUIREMENTS.md](../docs/REQUIREMENTS.md) §5.

It opens two ports:

| Port | Address | For | Through the tunnel? |
|---|---|---|---|
| Public | `0.0.0.0:8000` | The radar PC and the phone. The phone app's web page is at `/phone/`. | Yes, only this one |
| Local | `127.0.0.1:8001` | The **dashboard** and its API, the **API call simulator**, the "try it" pages | Never; it has no login |

**The API call simulator** plays the radar PC and the phone. It sends every API call over real HTTP and shows each request and answer. You can test the whole chain without the radar or the phone, and connect the real phone app at the same time.

| Path | What it is |
|---|---|
| `keplesafe/hub.py` | The incident state machine: timers, answers, calls, radar offline |
| `keplesafe/parser.py` | How answers are understood: FallGuard's English rules |
| `keplesafe/public_api.py`, `local_api.py` | The two ports |
| `keplesafe/simulator.py`, `static/simulator.html` | The API call simulator |
| `keplesafe/messages.py` | Every sentence the phone says, and what the calls say |
| `keplesafe/dashboard_api.py`, `insights.py` | The dashboard's endpoints; movement, nights, statistics, the daily signals and the next visit |
| `keplesafe/analyst.py` | The analyst agent: visit suggestions and report summaries (free NVIDIA Nemotron through OpenRouter) |
| `keplesafe/simdata.py` | The 15 simulated elders |
| `tests/` | Automated checks (`uv run pytest`) |
| `../config/seed.example.json` | The live elder, rooms, devices, contacts and timers |
| `../edge/fake_radar.py` | A pretend radar PC you can run from any computer, including the radar PC |

## Start it

uv (already installed) brings Python 3.12 and the packages, so there's nothing else to install. In PowerShell:

```powershell
cd "C:\Users\carol\Main\NYCU\Fog Computing\fall_detection_apps\server"
uv run python -m keplesafe --fast    # short timers for testing: 30 s to answer
uv run python -m keplesafe           # real timers: 60 s to answer (the demo)
```

The first start does three things:
- It downloads the packages, which takes a few seconds.
- It creates `config/seed.json` with new random keys.
- It makes the 15 simulated elders (about 5 s). It makes them again on the first start of each new day.
- Windows may ask whether Python may use the network. Click **Allow**, so the phone on Wi-Fi can reach the server.

It then prints what you need:

```
  Simulator (this laptop only):  http://127.0.0.1:8001/sim/
  Public port, for the radar PC and the phone:
    on the same Wi-Fi: http://192.168.1.100:8000
  Live elder e-01: Mei Lin
    radar-01   radar in the bedroom, key:  xxxx-xxxx-xxxx-xxxx
    phone-01   phone, token:  xxxx-xxxx-xxxx-xxxx
  Calls:     pretend calls (no Twilio keys in .env); nothing is dialed
  Analyst:   nvidia/nemotron-3.5-super-vl:free through OpenRouter; reviews every elder daily at 07:00
  Dashboard: http://127.0.0.1:8001/
```

Stop it with **Ctrl+C**. Other options:
- `--reset-db` starts with an empty database.
- `--public-port` and `--local-port` change the ports.
- `--new-sim-data` makes the simulated elders again.

## The simulator page

Open **http://127.0.0.1:8001/sim/** on the server laptop.

| Part | What it does |
|---|---|
| **Top bar** | **Timers:** real (60 s) or fast (30 s). **Calls:** answered or nobody answers. **Send radar and phone calls to:** this laptop, or through the tunnel. |
| **Radar PC** | **Simulate a fall** sends a fall event. **Person is moving** switches the movement the radar reports. **Radar sends activity every 2 s** is the radar's heartbeat; switch it off and the radar goes offline after 10 s. Below them are the other radar calls: one sample, a duplicate fall, a backlog batch, and a wrong key. |
| **Phone** | **Answer the question on the phone** sends what the elder says, through the same call the app uses. **Pretend phone listens to the stream** opens the phone's event stream and lists what arrives. Below them are the other phone calls, and the server address and token for pairing the real app. |
| **Incident** | The state, a countdown to the next step, the question, the timeline, the calls, and **Resolve** (the dashboard's call) |
| **Logs** | **Calls the simulator sent** (click "request and answer" for details), **Requests the public port received** (from anything, the real phone included), and **Sent to the phone** |

## What to check

Start with `uv run python -m keplesafe --fast`, open the simulator, and work down the list. With fast timers:
- the elder has 30 s to answer and is asked again at 15 s;
- a movement check lasts 15 s;
- a pretend call rings for 3 s.

With real timers these are 60 s, 30 s and 60 s (5 min if the radar saw movement since the fall), and a pretend call rings for 5 s.

**A. The radar PC's calls**

| # | Do this | You should see |
|---|---|---|
| 1 | Switch on **Radar sends activity every 2 s** | Radar **Online**. Untick **Hide activity**: `POST /api/v1/activity` with `202` every 2 s. |
| 2 | Switch it off | After 10 s the radar shows **Offline**. Switch it on again. |
| 3 | **Send a backlog of 30 samples** | `POST /api/v1/activity/batch` → `202`, answer `{"accepted": 30}` |
| 4 | **Wrong device key (401)** | `401`, answer `{"error": {"code": "unauthorized", ...}}` |

**B. The incident flows (CP2)**

Resolve or finish each incident before starting the next one. A fall while an incident is open joins it.

| # | Do this | You should see |
|---|---|---|
| 5 | **Simulate a fall** | **Asking**, "Asks again in 15 s", the question "Possible fall detected. Are you OK?…". Timeline: *Fall detected in the bedroom*, then the question. **Sent to the phone**: `state`, then `prompt`. |
| 6 | Click **I'm OK**, then switch on **Person is moving** | **Checking for movement**, then **Closed**, outcome "not a fall". The phone is told "Thank you. I will keep watching over you.", then `clear` 5 s later. Switch **Person is moving** off again. |
| 7 | Fall, then **Help** | **Escalated**, *Escalated: they asked for help*. Calls to the Hospital line and Lin Hui (daughter) show *calling (attempt 1, simulated)*, then *connected*. The phone is told "Help is on the way. Please stay still." Open **what the call says** to read the call's message. Type your name and click **Resolve**: **Resolved**, and the phone gets `clear`. |
| 8 | Fall, then answer nothing | At 15 s: *No clear answer yet: asking again*, and the question "I did not hear you…". At 30 s: *Escalated: they did not answer for 30 seconds* (1 minute with real timers). Resolve it. |
| 9 | Fall, **I fell but I'm OK**, **Yes**, then **Person is moving** | "Can you get up by yourself?", then **Checking for movement**, then **Closed**, outcome "family only". Only Lin Hui is called. Their message says the elder got up and the hospital was not called. |
| 10 | Fall, **I fell but I'm OK**, then **No** | *Escalated: they said they cannot get up* |
| 11 | Fall, **I'm OK**, keep **Person is moving** off | After 15 s: *No movement seen: asking again*, "I have not seen you move…". Click **I'm OK** again. 15 s later: **Closed**, family only, flag `ok_without_movement`. |
| 12 | Fall, then **banana** | "Sorry, I did not catch that…" with a new question ID. Then **Answer an old question (409)** → `409`. |
| 13 | During a question, **I'm OK (unsure, 0.2)** | The answer counts as `unclear`. A doubtful "I'm OK" never stands the alarm down; a doubtful "Help" still escalates. |

**C. Calls and the radar during an incident**

| # | Do this | You should see |
|---|---|---|
| 14 | **Calls: Nobody answers**, fall, **Help** | Each number is tried 3 times (about 15 s). Then *Nobody was reached: the phone sounds its alarm*, a red **Nobody reached** badge, and `alarm` under **Sent to the phone**. Resolve it, then set **Calls: Answered** again. |
| 15 | Fall, then switch off **Radar sends activity every 2 s** | Within 10 s: *The radar in the bedroom stopped sending*, then *Escalated: the sensor stopped working* (ESC-6). Resolve it and switch the radar back on. |
| 16 | Fall, then **Resend the last fall (duplicate)** | `202` with `"duplicate": true` and the same incident ID. A second **Simulate a fall** joins the open incident: *Another fall detected…*. |

**D. Robustness**

| # | Do this | You should see |
|---|---|---|
| 17 | Fall, **I'm OK**; then **Ctrl+C** in the server window, and start it again at once (with `--fast` again) | The incident is still there: *The server restarted; this incident continues*. The countdown carries on from before the restart. The pretend radar starts sending again by itself; the window says so. |
| 18 | Switch on **Pretend phone listens to the stream**. During a question, click **Drop every phone connection**. | The pretend phone shows *(stream ended)*, reconnects within about a second, and gets the current state and the same question again. |
| 19 | **Heartbeat**, **Push token**, **Wrong token (401)** | `204`, `204`, `401`. After a heartbeat the phone shows **Online** for 90 s. |

**E. The real phone app**

| # | Do this | You should see |
|---|---|---|
| 20 | On the simulator, click **Open the phone page**. Click **Tap to start** and allow the microphone. Then **Simulate a fall**. | The page connects by itself, says the question out loud, shows **Listening…**, and you answer out loud. The simulator's timeline shows your words. Chrome's speech recognition needs internet. |
| 21 | On the phone, in Expo Go (`npm run start:go` in `phone-app`) or the installed app: server `http://192.168.1.100:8000` and the token from the server window | The simulator shows "1 stream(s) open (1 from a real phone app)", and the phone shows **Online** within 30 s. The flows above now play on the phone. |
| 22 | In the phone's browser, open `http://192.168.1.100:8000/`, then `http://192.168.1.100:8001/` | The first shows "Keplesafe server is running". The second must **not** load: the local port is for this laptop only. |

Expo Go has no speech recognition, so the app uses typed answers there. The installed app (`npm run build:apk`) listens.

**F. Every endpoint by hand**

| # | Do this | You should see |
|---|---|---|
| 23 | Open `http://127.0.0.1:8001/docs/public`. Click **Authorize**, paste the radar key under `X-Device-Key` and the phone token under `HTTPBearer`. On `POST /api/v1/fall-events` click **Try it out**, give `event_id` a new value, and **Execute**. | `202` and an incident ID. The simulator shows the incident. |
| 24 | Open `http://127.0.0.1:8001/docs`. Try `GET /api/v1/incidents/open` and `GET /api/v1/incidents/{incident_id}`. | The same incidents as on the simulator, in the shape the dashboard will read |

**G. The dashboard and the analyst agent**

Open **http://127.0.0.1:8001/**. If it opens the simulator instead, build the dashboard first: `npm run build` in `dashboard/`.

| # | Do this | You should see |
|---|---|---|
| 25 | Look at Monitoring | 16 tiles, most urgent first. Hsieh Mei-chu **Sensor offline**. From 11:00, Tsai Ming-te **Inactive**. Kuo Chien-hung's visit **overdue**. **Visit suggested: review** on the elders with a planted case. |
| 26 | Click **Click to enable sound**. On the simulator, **Simulate a fall** | Within a few seconds Mei Lin's tile shows **Asking**, a banner appears on every page, and a chime plays. Click the banner: the Incident page, with the timeline growing live. |
| 27 | Open Li Ya-ting | The night chart shows bedroom movement on 5 of the last 7 nights. The suggestion card cites the same nights. |
| 28 | Press **Check again** | Up to a minute later: "The analyst agent suggests a visit by …", with the reason and its numbers. If OpenRouter is slow or down, the fixed rules answer and the card says so. |
| 29 | **Accept** it, then **Record visit** | Accept moves the next visit to the suggested date. Recording the visit closes the suggestion ("Visited on …") and the next visit moves 30 days on. |
| 30 | On Analytics, set Room **Bathroom** and Source **Simulated** | Every number, chart and the table change, and the address bar keeps the filters. **Export CSV** downloads the table. |
| 31 | On Reports, choose Li Ya-ting and a week, then **Generate** | The numbers, the daily activity and a summary "written by the analyst agent" (or "template" if the agent couldn't). **Download PDF** prints an A4 page. A report on all elders uses the template. |

## The pretend radar PC on its own

`edge/fake_radar.py` sends what the radar PC will send: activity every 2 s and falls when you ask. When the server can't be reached, it keeps the samples and sends them later as a batch. It needs only Python 3.10 or later, so it also runs on the radar PC, where it checks the way to the server before the radar works.

```powershell
uv run python ..\edge\fake_radar.py --server http://127.0.0.1:8000 --device radar-01 --key <radar key>
```

Type a letter and press Enter:
- `f`: a fall;
- `m`: the person moves; `s`: the person keeps still;
- `o`: the radar goes offline; `r`: it comes back;
- `d`: resend the last fall (a duplicate);
- `h`: health check;
- `q`: quit.

On the radar PC:
1. Copy `edge/config.example.json` to `edge/config.json`.
2. Fill in the tunnel URL and the key.
3. Run `python fake_radar.py`.

## The conversation agent (talking with the elder)

With `CONVERSATION_AGENT_ENABLED=true` in `.env` (it is on now), a fall starts a conversation instead of the fixed questions.

**Shorter since 19 Dec (branch `phone_revision`):** the first question is "Possible fall detected. Did you fall? Are you hurt?"; the agent answers in one short sentence and asks the missing facts together ("Are you hurt anywhere? Can you get up by yourself?"); it decides within 3 answers; the phone waits quietly while it thinks; and once it has decided, the phone says so and goes quiet: no check-ins. `CONVERSATION_FILLER=true`, `CONVERSATION_COMPANION=true` and `CONVERSATION_MAX_TURNS=6` bring back the old behaviour (points 2, 4 and 6 below).

1. The phone says the fixed first question, then **records** the answer and sends the recording. It **waits up to 10 s for your voice** (a bang or a fan doesn't count), then records **until you have been quiet for 1.5 s**, at most 15 s of talking (shorter since 19 Dec; was 15 s and 2 s). The screen says "Listening…", then "I hear you… Take your time."
   - **Every recording is kept** on this laptop (`server/data/recordings/`), and the Incident page plays them. Resolving an incident as **not a fall deletes them**; a real fall or unknown keeps them.
2. The free model `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` hears it, with the conversation so far, and decides. While it thinks (5–30 s), the phone waits quietly (with `CONVERSATION_FILLER=true` it says "One moment, please.").
3. Its decision: ask one more question, close the incident (they're OK), call the family only, or call the hospital and the family. Silence or nonsense twice means the hospital and the family.
4. **It must be certain.** It establishes three facts: did they fall, are they hurt, and can they get up. A greeting or an off-topic answer ("Hello, can you hear me?") answers none of them, so it acknowledges it and asks again. The server enforces this whatever the model says: it closes only after "I didn't fall" and "I'm not hurt", and calls the family only after "I fell", "I'm not hurt" and "I can get up". If it is still not certain after 3 answers (`CONVERSATION_MAX_TURNS`), the hospital is called.
5. If OpenRouter fails, the fixed rules take over (the questions and timers above).
6. **With `CONVERSATION_COMPANION=true`, once it has called for help, it stays with the elder** (decided 11 Dec; off since 19 Dec):
   - it tells them who it is calling, that their family will be put through to this phone, and that it is staying;
   - the family's call is **put through to the room phone**: the phone says "Your daughter, Lin Hui, is on the line now…" and shows **On the line: Lin Hui (daughter)**. The agent keeps quiet while they talk. Today this is a pretend call: it "talks" for 40 s (12 s with fast timers), and nobody speaks;
   - before and after, it **checks in every 40 s** (15 s fast): it tells them how the calls are going and, every other time or so, asks how they feel and records the answer;
   - it writes what it learns in the timeline ("Noted: pain in the lower back"), and the Incident page lists the notes under **What the conversation agent learned**;
   - if only the family was called and the elder gets worse, stops answering twice, or doesn't move, it **calls the hospital**, with its reason in the call. It can never cancel help;
   - it stops when staff resolve the incident, when it says goodbye (family only, after the family talked and the elder says they're fine), after 12 check-ins, after 3 failures, or when nobody was reached (the alarm takes over).
7. **A fall during an open incident is never silent.** It joins the incident (as before); while help is coming the phone says "I noticed another fall. Help is already on the way." and the agent asks about it at once. To start a fresh incident, resolve the open one on the dashboard first.

**Decided 11 Dec:** the agent decides alone. A spoken "help" has no instant override, "I'm OK" needs no radar movement, and there is no deadline on its decision.

- **Switch who talks:** on the simulator, **Who talks after a fall: Conversation agent / Fixed rules**, for the next fall. In `.env`, `CONVERSATION_AGENT_ENABLED=false` turns it off.
- **OpenRouter:** audio needs the key's spending limit to be at least $0.50, even for free models. Only `:free` models are accepted; the server refuses any other.
- **Typed answers and the simulator's answer box** still work: the agent reads the text.

**H. Talking with the agent** (Chrome on this laptop; use headphones if you can)

| # | Do this | You should see and hear |
|---|---|---|
| 32 | Open the phone page from the simulator, **Tap to start**, allow the microphone. **Simulate a fall**. | The question, then **Listening…**. Wait 5 s, then speak: it changes to **I hear you…** at once. Stop talking: about 2 s later, "One moment, please." |
| 32b | New fall, say nothing at all | It waits 15 s, then sends the silence. The Incident page lists the recording "no voice heard". |
| 32c | New fall, talk without stopping for 20 s | It stops recording after 15 s of talking. |
| 33 | During the recording, say "Help me, I fell and my hip hurts" | About 5–15 s later the phone says it is calling the hospital and your family, that they will be put through, and that it is staying with you. On the dashboard: **Emergency**, and the Incident page shows "Heard …: needs help, severity high", and pain yes. |
| 33b | Keep watching the phone | After about 5 s: "Your daughter, Lin Hui, is on the line now…" and **On the line: Lin Hui (daughter)**, marked simulated. The timeline: "Lin Hui (daughter) is put through to the room phone…". No questions while she is on the line. |
| 33c | Wait for the call to end (40 s) | "… hung up after talking for 40 seconds". A few seconds later the agent checks in, in the same voice ("Your daughter knows, and help is on the way. How does your hip feel?"), and records your answer. Say "It still hurts, I can't move my leg". |
| 33d | Open the Incident page | The timeline shows each check-in ("Checked in…", "Heard …. Noted: …"). **What the conversation agent learned** lists the notes. |
| 33e | Make another fall on the simulator while it is still open | The agent asks about it at once ("Did you fall again?"). Then **Resolve** on the dashboard: the phone goes back to "Keplesafe is watching" and the check-ins stop. |
| 34 | New fall, say "I'm fine, I just sat down too fast" | The agent closes it: they are OK. No calls. |
| 35 | New fall, say "I fell, but I'm OK, I can get up" | Only the family is called, and put through to you. The agent card shows pain no, can get up yes. After the call it checks in; say "I'm fine, my daughter is coming": it says goodbye and the phone goes back to watching. (If the radar saw no movement, it may call the hospital instead, to be safe.) |
| 36 | New fall, say nothing | The agent asks again ("Are you OK?"). Say nothing again: the hospital and family are called. |
| 36b | New fall, say "Hello, can you hear me?" | "Yes, I can hear you. Did you fall?" It never closes on that. Answer "No, I didn't fall", then "No, I'm not hurt": it closes. |
| 37 | On the simulator, set **Who talks: Fixed rules**, new fall | The old flow: the question with the 30 s/60 s timers and keyword understanding. |
| 38 | Fixed rules: fall, say "Help", then make another fall | The phone says "I noticed another fall. Help is already on the way. Please stay still." (before 11 Dec it stayed silent). |
| 39 | Listen to every sentence in 33–38 | **One female voice** for all of them: the first question, "One moment, please.", the agent's words, the alarm sentence. |

**I. The monitor listens and decides** (decided 11 Dec)

| # | Do this | You should see and hear |
|---|---|---|
| 40 | After any of 32–36, open the Incident page | **Recordings** on the right: one player per answer, in order, with "The agent heard: …". The timeline has a player under each "Elder said". |
| 41 | New fall. While the phone is still listening, on the Incident page: **Call for help now**, type your name and why, **Call the hospital and family**, **Yes, call now** | The phone says "The care team is calling the hospital and your family now." Both are called; the timeline says "Escalated: the care team (you) called for help: …". The answer you were giving is still kept ("cut short by what happened next: kept, not judged"). |
| 42 | **Resolve** it as **Not a fall** | The Recordings card says "Deleted when it was resolved as not a fall", and the timeline "N recordings deleted". |
| 43 | New fall, say "I didn't fall, I'm not hurt" (the agent closes it). On its Incident page: **Open again and call for help** | It opens again and escalates: the phone tells you, both are called. |
| 44 | New fall that the agent closes. **Label what happened: Real fall** | It stays closed, labeled, and keeps its recordings. |

## The voice

The phone speaks with **Kokoro**, a small open voice model (`af_heart`, a warm female voice) running on this laptop: free and private. The banner says `Voice: Kokoro (af_heart)` when it's on.
- **One voice for everything** (decided 11 Dec): the fixed sentences and the agent's alike. Sentences are said one after another, never cutting each other off.
- A new sentence takes 0.7 s while the CPU runs at full speed and about 2 s once Windows slows the server down (measured 11 Dec). The sentence the phone is waiting for is always made first; the fixed sentences are prepared at start.
- The phone waits up to 15 s for a sentence. Only a sentence it can't get is said by the phone's own voice (its most natural female English voice), and the next one asks the server again. (Before 11 Dec one slow sentence switched the phone to its own voice for a whole minute: that was the second, robotic voice.)
- The model files (120 MB) are in `server/models/`. On another laptop, fetch them with `uv run python -m keplesafe.voice --download`.
- Other voices: set `VOICE_NAME` in `.env`, for example `af_bella`, `af_sarah`, `am_michael` (male) or `bf_emma` (British). `VOICE_SPEED=0.95` sets the pace.
- If the model is missing or fails, the phone uses its own built-in voice.

## The analyst agent

It reviews every elder each day at 07:00 (once at start if the server starts later), after an incident is resolved, and when staff press **Check again**. It writes the report summaries too.

- **Model:** `OPENROUTER_MODEL_ANALYST` in `.env`, now `nvidia/nemotron-3.5-super-vl:free` (free; it answers in 15–45 s). The key is `OPENROUTER_API_KEY`.
- **What it gets:** the elder's given name and numbers only: the daily signals, 21 days of active time and 14 nights. Never an address, a phone number or the notes.
- **Checks:** every number it cites must match the signals it was sent, or the reason is dropped. A summary that uses a number it wasn't given is replaced by the template.
- **When it can't help** (no key, slow, wrong, rate-limited): the fixed rules suggest the visit and the template writes the summary, labeled as such. If the agent says "no visit" while a rule wants a visit within 2 days (an escalation, an inactivity alert, a device offline), the rules win.
- Free models allow about 20 requests a minute and a limited number a day. The daily review uses 16.

## The data assistant (asking the dashboard questions)

**Ask about the data**, at the bottom right of every dashboard page, opens a chat (decided 18 Dec). Staff ask in plain English ("Who needs a visit soonest?", "How many false alarms this week?") and a free model (`OPENROUTER_MODEL_CHAT`, default `nvidia/nemotron-3.5-super-vl:free`) answers in 10–60 s.

- **It looks things up instead of guessing.** Its tools are the dashboard's own read-only endpoints, called inside the server, plus two the server answers itself: `counts_by_elder` (exact counts by the dashboard's definitions; the model miscounted rows in a test) and `warning_signals` (the daily signals). It can't change anything.
- **Under every answer, "Looked at"** lists the lookups, with links to the pages that show the same data. Answers can still be wrong; check them there.
- **What leaves the server:** names, ages and the numbers. Addresses, phone numbers, contacts, care and visit notes, and call scripts are removed first.
- It's on when `OPENROUTER_API_KEY` is set; `CHAT_ENABLED=false` turns it off. Each question uses 1–6 free-model requests, which count against OpenRouter's daily limit for free models.
- `POST /api/v1/chat` on the local port, `chat.py`, `tests/test_chat.py`.

## Without the family (the demo)

With `FAMILY_CALLS=false` in `.env` (decided 18 Dec) nobody in the family is called or put through to the room phone:

| What happens | With the family (default) | `FAMILY_CALLS=false` |
|---|---|---|
| They need help, are hurt, can't get up, don't answer | The hospital and the family are called | Only the hospital line is called |
| They fell, are not hurt, and can get up | The family is called (and put through, with the agent) | Closed without a call, flagged `fell_not_hurt` |
| They said "I'm OK" twice but the radar saw no movement | The family is called | Closed without a call, flagged `ok_without_movement` |

The flags show on the Incident page ("check on them"). Such incidents keep the outcome `family_only` in the data (a fall handled without the hospital), which the dashboard labels **Fell, not hurt**. The conversation agent gets its own instructions without the family. The banner on start says which mode is on (`Family:`). `tests/test_no_family.py`.

## Through the tunnel (CP1)

1. Install Cloudflare's tunnel: `winget install --id Cloudflare.cloudflared`.
2. With the server running, in another window: `cloudflared tunnel --url http://localhost:8000`. It prints an address like `https://something.trycloudflare.com`. Only the public port goes through.
3. Copy `.env.example` (in the folder above this one) to `.env`, set `PUBLIC_URL=` to that address, and restart the server.
4. On the simulator, **Send radar and phone calls to: The tunnel**. Every call now goes out to Cloudflare and back.
5. Check: `https://something.trycloudflare.com/api/v1/health` answers, and `https://something.trycloudflare.com/api/v1/incidents/open` gives `404` (the dashboard isn't public).
6. On the phone, `https://something.trycloudflare.com/phone/?token=<phone token>` opens the web app with the microphone working, because the address is HTTPS.

A quick tunnel gets a new address every time `cloudflared` restarts; a named tunnel (a free Cloudflare account) keeps one.

## Automatic checks

```powershell
uv run pytest
```

146 checks:
- the answer parser on 29 phrases;
- every flow with a clock the test controls, including restarts, nobody reached and the radar going offline;
- every endpoint over HTTP;
- runs with both real servers and a phone listening to the event stream, including the simulator's calls;
- the simulated elders and their planted cases, every dashboard endpoint, and the analyst agent against a fake OpenRouter (checked evidence, fallbacks, and that no address or phone number is sent);
- the conversation agent with a scripted stand-in: each decision, follow-up questions, no recording, OpenRouter failing, the turn limit, and free models only;
- the agent staying with the elder: the family put through, no check-ins while they talk, check-ins after, notes, goodbye only after the family talked, two silences calling the hospital, another fall, failures, nobody reached, resolving, and no names or numbers sent;
- the voice making the sentence the phone waits for before the prepared ones;
- the recordings: kept, played on the local port only, deleted by "not a fall", kept when cut short; staff calling for help while it asks, in agent mode, and on a closed incident (it opens again); labeling closed incidents.

## Files and settings

| File | What it is |
|---|---|
| `config/seed.json` | The live elder: name, address, rooms, devices and their keys, contacts, timers. Edit it, then restart the server. The server says what's wrong if something is, and refuses the number 119. **Put the two demo phones' numbers here before Twilio.** |
| `.env` | Optional settings, copied from `.env.example`: ports, `PUBLIC_URL`, and later the Twilio and OpenRouter keys. Never commit it. |
| `server/data/keplesafe.db` | The database. `--reset-db` empties it; the seed is loaded again. |
| `server/data/simulator.json` | The simulator's radar and phone switches, kept across restarts |
| `server/data/analyst.json` | The day of the analyst agent's last daily review |

If you change a token in `seed.json`, pair the phone again.

## If something doesn't work

- **"Port 8000 is already in use."** Another server is running, maybe the phone test server (`npm run test-server`) or an earlier copy of this one. Stop it first.
- **The phone can't connect.** Open `http://192.168.1.100:8000/` in the phone's browser. If that fails:
  - the phone may be on another network;
  - or Windows Firewall blocks Python. Look in **Windows Security → Firewall → Allow an app**.
- **The phone page has no microphone.** Browsers allow it only on `localhost` and `https://`. Use the tunnel address, or switch on **Typed answers** in the app's settings.
- **An incident escalates with "the sensor stopped working".** The radar stopped sending activity. On the simulator, switch **Radar sends activity every 2 s** back on.
- **"Can't start: ..."** The message says what to fix in `config/seed.json`, or tells you to start once with `--reset-db`.
- **"I made another fall and the phone did nothing."** Before 11 Dec a fall during an open (escalated) incident joined it silently. Now the phone says so. To start a fresh incident, resolve the open one on the dashboard.
- **The computer went to sleep during a test** (it did on 11 Dec, for 31 minutes). The server now keeps Windows awake while it runs; the banner says `Sleep: this computer stays awake…`. Keep the lid open and the charger in.

## What isn't built yet

- **Real phone calls (CP3).** Every call is a pretend call until Twilio is added. The rest of the call handling already works.
- **The real family bridge.** Putting the family through to the room phone is simulated; with Twilio it becomes a conference the room phone joins (docs/API.md §5.1b).
- **The dashboard extras (dark theme, search) and push wake-up.** Not planned for Friday.
- **The conversation agent on the real phone.** It works in Chrome; the installed app records with expo-audio's stream, which only the APK can test.
