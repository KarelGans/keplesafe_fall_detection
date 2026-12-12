# Keplesafe phone app

The phone stays in the elder's room. After a fall it asks out loud whether they are OK, listens to the answer and sends it to the server, which decides what happens next. The elder only speaks; there are no buttons to press. It follows [docs/API.md](../docs/API.md) §3 and requirements APP-1 to APP-4 and CNF-1 to CNF-6.

**The real server now exists** ([server/README.md](../server/README.md)). Its simulator page plays the radar PC, and it also serves this app as a web page at `/phone/`. Use it for anything that involves the rest of the system.

This folder keeps its small **test server** for testing the app on its own, without Python. It serves the same phone endpoints, runs the same incident flow ([REQUIREMENTS.md](../docs/REQUIREMENTS.md) §5) with the same sentences, and has a control page where you simulate falls, radar movement and calls.

| Path | What it is |
|---|---|
| `App.tsx`, `src/` | The app (Expo SDK 58, React Native, TypeScript) |
| `test-server/` | The phone test server and its control page; no dependencies |
| `eas.json` | Cloud build profiles for an installable Android app |
| `scripts/make-alarm.mjs` | Generates `assets/alarm.wav`, the "nobody reached" alarm |

## Before you start

Node isn't on the PATH on this laptop. In every new PowerShell window, run:

```powershell
$env:Path = "$env:LOCALAPPDATA\Programs\node-v26.14.0-win-x64;$env:Path"
cd "C:\Users\carol\Main\NYCU\Fog Computing\fall_detection_apps\phone-app"
```

The test server prints the addresses to use. On this laptop it is `http://localhost:8000`, and a phone uses `http://192.168.1.100:8000`. The phone token is `keplesafe-test`.

## Way 1: on this laptop, in Chrome (fastest, full voice)

1. Window 1: `npm run test-server` (real timers), or `npm run test-server:fast` (half as long).
2. Window 2: `npm run web`. It serves the app on `http://localhost:8081`.
3. Open the control page, `http://localhost:8000`, and click **Open the app in this browser**. The app connects by itself.
4. In the app, click **Tap to start**, and allow the microphone.
5. On the control page, click **Simulate a fall**. The app says the question, shows **Listening…**, and you answer out loud.

Chrome's speech recognition sends the audio to Google, so the laptop needs internet.

## Way 2: on your Android phone with Expo Go (voice out, typed answers)

Use this to check the app on the real phone before building it.

1. Install **Expo Go** from the Play Store.
2. Put the phone on the same network as the laptop, so its address starts with `192.168.1.`.
3. Window 1: `npm run test-server`. Window 2: `npm run start:go`, then scan the QR code with Expo Go.
4. In the app, enter the server URL `http://192.168.1.100:8000` and the token `keplesafe-test`, then tap **Connect**.

Expo Go doesn't include speech recognition, so the app switches to **typed answers**: it speaks the questions, and you answer by tapping a phrase or typing one.

## Way 3: the real app on the phone (full voice, for the demo)

Expo builds the app in its cloud, so Android Studio isn't needed. You need a free Expo account.

```powershell
npx eas-cli@latest login
npm run build:apk
```

1. The first time, it offers to create the project on Expo and to make a signing key. Accept both.
2. After about 10–20 minutes it shows a link and a QR code for the `.apk`. Open it on the phone and install it. Android asks you to allow installing apps from that source.
3. Open **Keplesafe**, connect as in Way 2, and allow the microphone.

The phone needs Google's speech service, which is part of the Google app on most Android phones. To recognize speech without internet, download the **English (US)** offline speech pack in the phone's settings.

`npm run build:dev` makes a development build instead. It loads the code from `npm run start` on the laptop, so code changes show up without rebuilding.

## What to check

Work down the list with the phone (or the browser) and the control page side by side. With real timers the elder has 60 s to answer and is asked again at 30 s. With fast timers (`npm run test-server:fast`, or **Timers: fast** on the control page) both times are halved.

| # | Do this | You should see and hear |
|---|---|---|
| 1 | Click **Simulate a fall** | The phone says "Possible fall detected. Are you OK? Say 'I'm OK', or say 'Help'.", then shows **Listening…**. The control page shows `asking` with a countdown. |
| 2 | Say "I'm OK", then click **Radar sees movement** | "OK. I will keep watching for a few minutes." Then "Thank you. I will keep watching over you." The phone goes back to "Keplesafe is watching". Outcome `closed_ok`. |
| 3 | New fall, say "Help" | "I am calling the hospital and your family now. Please stay still." The calls ring, then connect, and the phone says "Help is on the way." **Resolve incident** sends the phone back to idle. |
| 4 | New fall, say nothing | It asks again at 30 s, and escalates at 60 s. |
| 5 | New fall, say "I fell but I'm OK", then "Yes", then **Radar sees movement** | "Can you get up by yourself? Say 'Yes' or 'No'." Then "OK. I will let your family know." Outcome `family_only`. |
| 6 | As 5, but answer "No" | Escalated: hospital and family are called. |
| 7 | New fall, say "I'm OK", don't click movement | After 1 min it asks "I have not seen you move. Are you OK?…". Say "I'm OK" again. After another minute: "OK. I will let your family know." Outcome `family_only`, flag `ok_without_movement`. |
| 8 | Set **Calls: nobody answers**, new fall, say "Help" | After three tries per number the screen turns red, the alarm sounds, the phone vibrates and says "I could not reach anyone…" every 20 s. **Resolve incident** stops it. |
| 9 | During a question, click **Drop the phone's connection** | The app shows "Reconnecting…", then "Connected" within a few seconds. The question is still open and you can answer it. |
| 10 | During a question, click **Radar offline** | Escalated straight away (ESC-6). |
| 11 | Say something unclear, such as "banana" | "Sorry, I did not catch that. Say 'I'm OK', or say 'Help'." |
| 12 | In **Settings**, enter a wrong token | "The server rejected this token." |
| 13 | Leave the app open | The screen stays on. |

The control page shows what the phone heard, how the server understood it, the timeline, and every event sent to the phone. With **Pretend the phone heard…** you can answer without the phone, to check the server on its own.

## Automatic checks

```powershell
npm run test:server   # 20 answer phrases and 11 flows against the test server
npm run typecheck     # TypeScript
npx expo-doctor       # Expo project health
```

## If something doesn't work

- **The phone can't connect.** Open `http://192.168.1.100:8000` in the phone's browser. If that fails, the phone is on another network, or Windows Firewall blocks Node. Node is already allowed on this laptop; if Windows ever asks, click **Allow**.
- **No voice in Chrome.** Click **Tap to start**, and check that the tab isn't muted. For the microphone, click the icon left of the address and set **Microphone** to **Allow**.
- **"Speech recognition isn't available".** This happens in Expo Go and in browsers without it. The app uses typed answers instead.
- **The app keeps showing "Reconnecting…".** The test server isn't running, or the server URL is wrong. Check it in **Settings**.

## What isn't done yet

- **Push wake-up for a locked phone** (APP-5, a Should; not built). It needs Firebase credentials. The server already stores the push token.

`npm run export:web` builds the app for the browser into `dist/`. The real server serves that build at `/phone/` (the web fallback, APP-7). Run it again after changing the app.
