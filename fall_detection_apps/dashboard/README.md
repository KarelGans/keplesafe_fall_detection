# Keplesafe dashboard

This is the staff dashboard for Keplesafe. It has the five pages from [docs/DASHBOARD.md](../docs/DASHBOARD.md).

**Current state:** the dashboard runs on the real server. Every page reads the server's local port ([docs/API.md](../docs/API.md) §4), and live updates come from its event stream. The elders, incidents and visit suggestions are the server's: one live elder from `config/seed.json` and 15 simulated ones, labeled "Simulated" everywhere.

The dashboard has no login, so it listens on `127.0.0.1` only (D9). Never expose it through the Cloudflare tunnel.

## Run it

The server must be running (see [server/README.md](../server/README.md)). It serves the built dashboard itself:

```powershell
cd ..\dashboard
npm run build        # builds into dist/
# then open http://127.0.0.1:8001/ (the server's local port)
```

While changing the dashboard, `npm run dev` serves it on http://127.0.0.1:5173 and forwards `/api` to the server (`vite.config.ts`). Run `npm run build` again afterwards, so the server shows the new version.

You need Node.js 22 or newer; it was tested with Node 26.14 (not on the PATH on this laptop: see the phone app's README).

| Script | What it does |
|---|---|
| `npm run typecheck` | Type-checks the project (`tsc -b`) |
| `npm run build` | Type-checks, then builds into `dist/` |
| `npm run dev` | Development server on http://127.0.0.1:5173, using the running server's data |
| `npm run screenshots` | Screenshots every page into `docs/ui-screenshots/`. It uses the installed Chrome, so nothing is downloaded. |

## Pages

| Page | Route | Shows |
|---|---|---|
| Monitoring | `/` | A summary row, then a tile for every elder, most urgent first |
| Elder | `/elders/:id` | Information, rooms, the movement chart, statistics, the night chart, incidents, and the next visit with the agent's suggestion |
| Incident | `/incidents/:id` | The live timeline, the countdown, the calls, and the resolve form |
| Analytics | `/analytics` | Filters (kept in the URL), key numbers, three charts, and the incident table with CSV export |
| Reports | `/reports` | One elder or all elders for a day, week or month; "Download PDF" prints an A4 page |

The alert banner and the sound control appear on every page.

## The data

All of it comes from the server:
- **The live elder** (e-01 in `config/seed.json`) shows what the radar PC and the phone send. Use the simulator (the **Simulator** link in the top bar, or http://127.0.0.1:8001/sim/) to play falls without the radar.
- **15 simulated elders** (e-s01 to e-s15) with 60 days of movement, incidents and visits. The server makes them on its first start of each day. Their planted cases:

| Elder | Case |
|---|---|
| e-s02 Huang Shu-fen | An escalated fall two days ago, since the last visit |
| e-s03 Chang Chih-hao | Activity declining over the last days |
| e-s05 Li Ya-ting | Restless nights: bedroom movement between 00:00 and 05:00 |
| e-s06 Wang Kuo-hua | A visit suggestion that staff already accepted |
| e-s07 Wu Hsiu-lan | More night bathroom trips |
| e-s09 Tsai Ming-te | Inactive: no movement for hours (from 11:00 on) |
| e-s11 Hsu Wen-hsiung | Many false alarms this week |
| e-s12 Cheng Pao-yu | Nobody reached: every call failed (5 days ago) |
| e-s13 Hsieh Mei-chu | Sensor offline (the kitchen radar, for 30 hours) |
| e-s14 Kuo Chien-hung | Visit overdue |

None of the simulated elders has an incident in progress, so the alert banner only shows the live elder. All names, addresses and phone numbers are fictional; the numbers are placeholders that are never called.

The earlier offline demo data is still in `src/mocks/`, but it is no longer built (`tsconfig.app.json` leaves it out).

### Sound

Browsers block sound until the user interacts with the page, so the sound starts off. Click **Click to enable sound** in the top bar once. After that:
- a chime plays when an incident starts or changes;
- an urgent tone repeats every 10 s while an incident is escalated.

The same button then switches between **Sound on** and **Sound off**.

## Visit suggestions

On the Elder page, **Check again** asks the analyst agent (a free NVIDIA Nemotron model through OpenRouter) to look at the elder now. It can take up to a minute. If the agent is off or fails, the fixed rules answer, and the card says which one did. Staff then **Accept**, **Change date** or **Dismiss** it, and **Record visit** closes it.

## Layout

```
src/
  api/client.ts      the only door to data: fetch and the event stream
  api/hooks.ts       TanStack Query hooks, mutations, live updates
  lib/types.ts       the API.md §4 shapes
  lib/colors.ts      fixed room, outcome and status colors
  lib/time.ts        Asia/Taipei date helpers
  mocks/             the earlier offline demo data (not built)
  components/        badges, stat tiles, charts (with "View as table"), layout (top bar, banner)
  components/ui/     shadcn/ui components
  pages/             one file per page
scripts/screenshots.mjs
```

## Design rules

- **Accent:** green `#047857`. It is darker and bluer than the "OK" status green, so the two are never confused.
- **Status colors** (OK, warning, serious, critical) are used only for states, and always with an icon and a label.
- **Rooms and outcomes** keep the same color on every chart.
- **Every chart** has a tooltip, a legend when it shows two or more series, and a "View as table" button. Charts with simulated data say so in the chart itself.
- **No pies, no dual axes.**

The full rules are in [docs/DASHBOARD.md](../docs/DASHBOARD.md).
