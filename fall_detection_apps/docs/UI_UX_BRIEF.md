# Keplesafe — UI/UX brief (fill-in template)

**Status:** TEMPLATE, to be filled in · **Filled by:** ______ · **Date:** ______

**Repository:** https://github.com/KarelGans/NYCU_Fog_Computing_Fall_App

**Built on:**
- [DASHBOARD.md](DASHBOARD.md): pages and user stories
- [REQUIREMENTS.md](REQUIREMENTS.md): rules and wording
- [API.md](API.md): data shapes

This brief is the input for the **UI skeleton**: the React dashboard first, then the phone app screens. Everything the frontend needs to know, and the documents don't settle yet, is asked here.

## How to fill this in

1. **Every question already has a default.** It comes from our agreed docs or is a sensible choice.
2. **Leave "Your answer" empty** to accept the default.
3. **To change something**, write your answer in "Your answer". "No" or "remove" is a valid answer.
4. **Images.** Put reference images or sketches in `docs/ui-references/` and give the file name in your answer.
5. **Unsure?** Write your question in [Q. Open questions](#q-open-questions) at the end.
6. **When you're done,** change the status at the top to **FILLED**.

The most important answers are marked with a ★: if you have little time, fill in only those.

---

## A. Context

| ID | Question | Default | Your answer |
|---|---|---|---|
| A1 | Product name shown in the UI | Keplesafe (from the Indonesian *kepleset*, "to slip", and *safe*) | |
| A2 | Short line under the name (optional) | "Fall monitoring for elders living alone" | |
| ★A3 | Who will see the demo, and where? | Course instructor and classmates, on a projector in class | |
| A4 | Demo date and time | Fri 11 Dec 2026, time to be confirmed | |
| ★A5 | The moments the UI must nail in the demo | 1. The live tile turns red within 10 s of a fall.<br>2. The Incident page shows the question, answer and calls, step by step.<br>3. The analyst agent's visit suggestion, with its evidence, checked by staff.<br>4. Analytics filters, plus a report downloaded as a PDF. | |
| A6 | Course rubric items about UI or UX, if any | None known | |
| A7 | Should it look like a product we sell to a monitoring company, or a class prototype? | A product we sell to a monitoring company | |
| A8 | What must the UI never do? | Hide or delay an emergency; feel cluttered; show simulated data without saying so | |

## B. Users and setting

| ID | Question | Default | Your answer |
|---|---|---|---|
| B1 | Who uses the dashboard? | Monitoring staff, one person at a time, no login | |
| ★B2 | Main screen | The server laptop: 1920×1080 at 125% scaling | |
| ★B3 | Projector resolution in the demo room | Unknown, so design for a minimum of 1280×720 | |
| B4 | Browser | Google Chrome, latest | |
| B5 | How the dashboard is watched | Always open during a shift and glanced at; full attention only during an incident | |
| B6 | Time zone | Asia/Taipei (UTC+8) | |
| B7 | Time format | 24-hour, e.g. 14:03 | |
| B8 | Date format | 10 Dec 2026 | |
| B9 | Is it needed on a tablet or phone? | No: desktop only, at least 1280 px wide | |

## C. Look and feel

| ID | Question | Default | Your answer |
|---|---|---|---|
| ★C1 | Logo | A text wordmark "Keplesafe" with a lucide icon (`ShieldCheck`) | |
| ★C2 | Brand or accent color (hex) | None yet: a neutral gray interface with one blue accent. Chart colors come from the dataviz skill's validated palette. | |
| C3 | Font | The system font (Segoe UI on Windows) | |
| C4 | Three words for the mood | Calm, clear, trustworthy | |
| C5 | Density | Comfortable: generous spacing, larger text | |
| C6 | Corners and shadows | shadcn/ui defaults: rounded corners, light shadows | |
| C7 | Light or dark | Light first; dark later (S) | |
| ★C8 | Reference designs you like (links, or files in `docs/ui-references/`) | None | |
| C9 | Things you dislike in dashboards | None | |
| C10 | Animation | Minimal: a short highlight when a tile changes status. Turned off when the system asks for reduced motion. | |

## D. Navigation and things on every page

| ID | Question | Default | Your answer |
|---|---|---|---|
| D1 | Navigation style | A top bar | |
| D2 | What the top bar contains | Product name; Monitoring, Analytics, Reports; a "Live" indicator; a sound on/off button | |
| D3 | Start page | Monitoring | |
| D4 | Where the alert banner appears | Full width under the top bar, on every page | |
| D5 | Banner text | "Emergency: Mei Lin, Bedroom, 14:03. Calling the hospital and family." | |
| ★D6 | Can the banner be closed? | No. It stays until the incident is closed or resolved. Several banners stack, most urgent first. | |
| ★D7 | Alert sound | A short two-tone chime.<br>• Once when an incident starts asking.<br>• Every 10 s while it is escalated or has reached nobody. | |
| D8 | Sound control | A mute button in the top bar. While muted, a visible "Sound off" warning shows. | |
| D9 | When the live connection drops | The "Live" dot turns gray with "Reconnecting…". The page keeps showing the last data and how old it is. | |

## E. Page P1: Monitoring

| ID | Question | Default | Your answer |
|---|---|---|---|
| E1 | Tiles per row, at 1920 px and at 1280 px | 4, and 3 | |
| E3 | Sort order | By urgency, then by name | |
| E4 | Can staff search or filter the tiles? | Not for Friday. A search box and a status filter are S. | |
| E5 | Summary row above the tiles (elders, open incidents, sensors offline, visits due this week) | S | |
| E6 | When a tile changes status | It moves to its new position and is highlighted for 5 s | |
| E7 | Clicking a tile | Opens the Elder page. If an incident is open, the tile also shows a "View incident" button. | |
| E8 | Empty state | "No elders yet. Add them to config/seed.json." | |
| E9 | Error state | A red notice above the tiles: "Can't reach the server. Retrying…". The tiles keep their last data. | |
| E10 | Anything else on this page? | None | |

**★E2. Tile contents.** Untick what you don't want, and add anything that's missing:
- [x] Name
- [x] LIVE or SIMULATED label
- [x] Status badge (icon + label + color)
- [x] Room with the latest movement, and how long ago
- [x] Sparkline of today's movement
- [x] Falls detected today
- [x] Next visit date with its badge, or "Visit suggested: review" while an agent suggestion waits
- [ ] Age
- [ ] Photo (the default is an initials avatar instead)
- [ ] Phone battery
- [ ] Address
- Other: ______

## F. Page P2: Elder

| ID | Question | Default | Your answer |
|---|---|---|---|
| ★F1 | Layout, top to bottom | 1. Header.<br>2. Two columns: information and rooms on the left, the next visit on the right.<br>3. The movement chart, full width.<br>4. The statistics.<br>5. The recent incidents. | |
| F2 | Header | Name, age, status badge, LIVE/SIMULATED label, "Back to Monitoring" | |
| F3 | Information fields | Address, contacts (name, relation, phone), hospital line, notes. No medical history, for privacy. | |
| F4 | Photo | No: an initials avatar | |
| F5 | Rooms list | Room name, sensor ID, online or offline, last movement | |
| ★F6 | Movement chart | x: hour 0–23. y: minutes with movement, 0–60. A room selector ("All rooms" stacks the rooms), a date picker, and a tooltip on every bar. | |
| F7 | A gray "typical day" line (the elder's 14-day average per hour) | S | |
| ★F8 | Statistics tiles and period | The tiles: detections, confirmed falls, false alarms, hospital calls, family-only calls, median answer time, and active time per day against the 14-day average. Periods: Today, 7 days, 30 days. | |
| F9 | Recent incidents | The last 10: time, room, outcome, and a link to the Incident page | |
| ★F10 | Visit card | The agent's suggestion: the date, the urgency, and each reason with its numbers, marked "agent" or "rules". Buttons: Accept, Change date, Dismiss (with a note). Below it: the next visit date, "Record visit" and "Check again". | |
| F11 | "Record visit" form | Date (today by default), visitor name, type (care or device), notes | |
| F12 | Night chart | The last 14 nights, per room: bedroom movement in the deep night (00:00–05:00) and bathroom visits, against the average | |
| F13 | Anything else on this page? | None | |

## G. Page P3: Incident

| ID | Question | Default | Your answer |
|---|---|---|---|
| G1 | Header | Elder name, room, start time, state badge, countdown to the next step | |
| ★G2 | Timeline style | A vertical list, oldest at the top. Each step has an icon, a time and a sentence. | |
| G3 | Step icons (lucide) | Detection `Activity`, question `MessageCircleQuestion`, answer `Mic`, decision `GitBranch`, call `Phone`, resolved `CircleCheck` | |
| G4 | Calls panel | Who, number, attempts, status (ringing, connected, no answer, failed) | |
| G5 | "Nobody reached" | A red panel at the top with the contacts' numbers in large text | |
| G6 | Resolve form | Outcome (real fall, not a fall, unknown), plus an optional note | |
| G7 | Confirm before resolving? | Yes, a short "Are you sure?" dialog | |
| G8 | Show what the conversation agent learned (pain, can get up) | S | |
| G9 | Anything else on this page? | None | |

## H. Page P4: Analytics

| ID | Question | Default | Your answer |
|---|---|---|---|
| ★H1 | Filter bar (one row) | Date range (Today, 7 days, 30 days, custom), elder, room, outcome, source (live, simulated, all) | |
| H2 | Filters when the page opens | Last 30 days; all elders, rooms, outcomes and sources | |
| H3 | Key numbers | Total incidents, confirmed falls, false alarms and their rate, median time from fall to question, median time from escalation to call | |
| ★H4 | Charts | Incidents per day by outcome (stacked columns); incidents by hour of day (columns); incidents by room (ranked bars) | |
| H5 | Table columns | Time, elder, room, source, outcome, resolution, answer, calls | |
| H6 | Table order and size | Newest first, 25 rows per page | |
| H7 | Clicking a row | Opens the Incident page | |
| H8 | CSV export | S | |
| H9 | Any other question Analytics should answer? | None | |

## I. Page P5: Reports

| ID | Question | Default | Your answer |
|---|---|---|---|
| I1 | Scope | One elder, or all elders | |
| I2 | Period | Day, week or month, ending on a chosen date | |
| ★I3 | Report sections, in order | Header, written summary, key numbers, movement chart, incidents, false alarms (S), next visit | |
| I4 | Page format | A4 portrait, one page per elder | |
| I5 | Header and footer | Header: Keplesafe, report title, period, and "Simulated data" when it applies. Footer: generated time and page number. | |
| I6 | Who wrote the summary | A small note: "Summary written by the analyst agent (NVIDIA Nemotron)" or "Summary from template" | |
| I7 | Preview before download | Yes: the report shows on the page first, then "Download PDF" | |
| I8 | Logo on the PDF | The same wordmark as C1 | |
| I9 | Anything else in the report? | None | |

## J. Components and formats

| ID | Question | Default | Your answer |
|---|---|---|---|
| J1 | Status names, icons and order | As in DASHBOARD.md §3: Nobody reached, Emergency, Asking, Sensor offline, Inactive, OK | |
| J2 | Room color order | Bedroom, bathroom, kitchen, living room | |
| J3 | Outcome color order | Hospital called, family only, not a fall, open | |
| J4 | Stat tile format | A big number, its label, and the change from the previous period (▲ or ▼ with the value) | |
| J5 | Durations | "6 s", "2 min", "1 h 20 min" | |
| J6 | Relative times | "now", "1 min ago", "3 h ago", then the date | |
| J7 | Percentages | Whole numbers, e.g. "72%" | |
| J8 | Icons | lucide-react | |
| J9 | Charts | Recharts. A tooltip on every chart and a "View as table" option. No pies, no dual axes. | |

## K. Phone app screens (Expo)

| ID | Question | Default | Your answer |
|---|---|---|---|
| ★K1 | Screens | Pairing, Idle, Question (listening), Calling for help, Nobody reached, Reconnecting | |
| K2 | The Idle screen shows | "Keplesafe is watching", the connection status, a clock, the battery level | |
| K3 | The Question screen shows | The question in very large text, a pulsing microphone with "Listening…", and the seconds left | |
| K4 | Text size | At least 32 pt for the main text | |
| K5 | Colors | Calm dark-on-light. Strong red only for "Nobody reached". | |
| K6 | Voice | English (US), speaking rate 0.9, maximum volume | |
| K7 | Orientation | Portrait, locked | |
| K8 | Pairing | Type the server URL and the phone token once. A QR code is S. | |
| K9 | Does the elder see what they said? | Yes: "I heard: 'I'm OK'" | |
| K10 | Build the phone screens in the skeleton now, or after the dashboard? | After the dashboard skeleton | |

## L. Words and labels

| ID | Question | Default | Your answer |
|---|---|---|---|
| L1 | What we call the person | Elder | |
| L2 | What we call an event | Incident | |
| L3 | False-alarm wording | "Not a fall" for an outcome; "False alarms" in statistics | |
| L4 | Hospital wording | "Hospital line" | |
| L5 | Tone | Short, neutral, no jargon | |
| L6 | Capitalization | Sentence case, e.g. "Record visit" | |
| L7 | Sentences the phone says | As in REQUIREMENTS.md §5.1 and §5.3 | |

## M. Mock data for the skeleton

| ID | Question | Default | Your answer |
|---|---|---|---|
| M1 | Where the skeleton gets data | Mock responses with exactly the API.md §4 shapes, served by Mock Service Worker (MSW). They are switched off when the backend is ready. | |
| M2 | Number of elders | 15 simulated and 1 live | |
| M3 | Names of the simulated elders | Fictional romanized Taiwanese names, e.g. "Chen Wei", "Lin Mei-hua" | |
| ★M4 | The live elder (fictional) | Name: ______. Age: ______. Room with the radar: Bedroom. | |
| M5 | Contacts | "Daughter" and "Hospital line", with placeholder numbers (never real ones in the mock) | |
| M6 | Rooms per simulated elder | Bedroom, bathroom, kitchen, living room | |
| M7 | Statuses in the mock | At least one elder in each status, so every badge can be reviewed | |
| M8 | Time span of the mock data | 21 days, ending today | |
| M9 | Triggering a fake incident in the skeleton | A small developer panel, only in development mode, with a "Simulate a fall" button. It plays the banner → tile → incident flow without the backend. | |

## N. Accessibility

| ID | Question | Default | Your answer |
|---|---|---|---|
| N1 | Text contrast | WCAG AA | |
| N2 | Color-blind safety | The palette is checked with the dataviz validator, and status always carries an icon and a label | |
| N3 | Minimum text size | 16 px body text; 14 px in tables | |
| N4 | Keyboard | Every action reachable by keyboard, with a visible focus ring | |
| N5 | Alerts | Never sound alone: the banner and the badge always show too | |
| N6 | Reduced motion | Follow the system setting | |

## O. What "UI skeleton done" means

| ID | Question | Default | Your answer |
|---|---|---|---|
| ★O1 | What the skeleton includes | All 5 routes, the top bar, the alert banner, and every component of every page with mock data. Empty, loading and error states are included. | |
| O2 | What it leaves for later | The real API and live stream (mocked for now), polishing the PDF, the dark theme | |
| O3 | Tech | Vite, React, TypeScript, Tailwind CSS, shadcn/ui, React Router, TanStack Query, Recharts, MSW | |
| O4 | Folder | `dashboard/` | |
| O5 | How we review it | Screenshots of every page at 1920×1080 and 1280×720, saved in `docs/ui-screenshots/` | |
| O6 | Who approves the skeleton | ______ | |
| ★O7 | Deadline for the skeleton | Thu 10 Dec, 12:00 | |

## P. Sign-off

| | Name | Date |
|---|---|---|
| Filled in by | | |
| Reviewed by | | |
| Approved to build | | |

## Q. Open questions

Write any question or doubt here. Each one gets an answer before the skeleton is built.

1. 
2. 
3. 
