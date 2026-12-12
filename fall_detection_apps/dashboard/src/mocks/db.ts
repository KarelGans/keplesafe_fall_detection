// In-memory dummy database for the UI skeleton. Everything the dashboard
// shows comes from here until the FastAPI backend exists. The query functions
// mirror docs/API.md §4, so the swap later only touches src/api/client.ts.

import type {
  Analytics,
  AnalyticsFilters,
  CallRow,
  Contact,
  ElderDetail,
  ElderNextVisit,
  ElderStats,
  ElderTile,
  IncidentDetail,
  IncidentPage,
  IncidentRow,
  IncidentSortKey,
  LastMovement,
  LiveEvent,
  MovementDay,
  Nights,
  OpenIncident,
  PhoneInfo,
  Report,
  ReportElderSection,
  ReportNumbers,
  ReportPeriod,
  Resolution,
  RoomInfo,
  RoomKind,
  Status,
  StatsPeriod,
  SuggestionReason,
  Urgency,
  VisitBadgeKind,
  VisitSuggestion,
} from "@/lib/types";
import { OUTCOME_ORDER, ROOM_LABEL, STATUS_ORDER } from "@/lib/colors";
import { HOUR, MIN, SEC, addDaysKey, dateKey, dateRange, daysBetween, parseDateKey, parts, toIso } from "@/lib/time";
import { firstName, formatDate, plural } from "@/lib/format";
import { ELDER_SEEDS, HOSPITAL_LINE, STAFF, type ElderSeed } from "./seed";
import {
  PHONE,
  RESOLUTION_LABEL,
  buildIncident,
  generateDay,
  summarizeCalls,
  type HourRow,
  type IncidentRecord,
  type Plan,
} from "./generate";
import { between, hashSeed, intBetween, median, mulberry32, pick, poisson, weightedIndex, type Rng } from "./random";

const HISTORY_DAYS = 60;
/** Demo-panel timers run this many times faster than the real ones. */
export const DEMO_SPEED = 3;
const MODEL = "nvidia/<pinned-model-id>";
const LIVE_ID = "e-00";

interface VisitRecord {
  date: string;
  visitor: string;
  type: "care" | "device";
  notes: string;
}

interface ElderRecord {
  seed: ElderSeed;
  id: string;
  name: string;
  age: number;
  simulated: boolean;
  address: string;
  notes: string;
  rooms: RoomInfo[];
  contacts: Contact[];
  phone: PhoneInfo;
  offlineSince: string | null;
  inactiveSince: string | null;
  movement: Map<string, Record<string, HourRow>>;
  bathVisits: Map<string, number>;
  lastMovement: LastMovement | null;
  visitIntervalDays: number;
  visits: VisitRecord[];
  suggestion: VisitSuggestion | null;
}

interface Db {
  generatedAt: number;
  today: string;
  elders: ElderRecord[];
  incidents: IncidentRecord[];
  seq: { incident: number; suggestion: number; report: number };
}

let db: Db | null = null;
const listeners = new Set<(event: LiveEvent) => void>();
let ticker: ReturnType<typeof setInterval> | null = null;

export function getDb(): Db {
  if (!db) build();
  return db as Db;
}

export function subscribe(listener: (event: LiveEvent) => void): () => void {
  listeners.add(listener);
  if (!ticker) ticker = setInterval(tick, 2000);
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0 && ticker) {
      clearInterval(ticker);
      ticker = null;
    }
  };
}

function emit(event: LiveEvent) {
  for (const listener of listeners) listener(event);
}

// ===================================================================== build

function build(): void {
  const now = Date.now();
  const today = dateKey(new Date(now));
  const d: Db = {
    generatedAt: now,
    today,
    elders: [],
    incidents: [],
    seq: { incident: 0, suggestion: 0, report: 0 },
  };
  // Register first: the helpers below read the database through getDb().
  db = d;
  d.elders = ELDER_SEEDS.map((seed) => buildElder(seed, now, today));
  generateHistory(d, now);
  plantOpenIncidents(d, now);
  d.incidents.sort((a, b) => a.opened_at.localeCompare(b.opened_at));
  d.incidents.forEach((inc, i) => (inc.id = `inc-${String(i + 1).padStart(4, "0")}`));
  d.seq.incident = d.incidents.length;
  for (const e of d.elders) e.suggestion = initialSuggestion(d, e, now);
}

function addMinutes(day: Record<string, HourRow> | undefined, roomId: string, h: number, add: number) {
  const row = day?.[roomId];
  if (!row || row[h] === null || row[h] === undefined) return;
  row[h] = Math.min(60, (row[h] as number) + add);
}

function chooseDistinct(rng: Rng, from: number[], count: number): Set<number> {
  const pool = [...from];
  const out = new Set<number>();
  while (out.size < count && pool.length) out.add(pool.splice(Math.floor(rng() * pool.length), 1)[0]);
  return out;
}

function buildElder(seed: ElderSeed, now: number, today: string): ElderRecord {
  const rng = mulberry32(hashSeed(`${seed.id}:movement`));
  const num = seed.id.slice(2);
  const np = parts(new Date(now));
  const rooms: RoomInfo[] = seed.rooms.map((kind, i) => ({
    id: `r-${num}-${i + 1}`,
    name: ROOM_LABEL[kind],
    kind,
    device_id: seed.simulated ? `radar-${num}-${i + 1}` : "radar-01",
    online: true,
    last_movement_at: null,
  }));
  const contacts: Contact[] = [
    { name: seed.family.name, relation: seed.family.relation, phone: `+886 900 000 ${100 + Number(num) * 2 + 1}`, role: "family" },
    { name: HOSPITAL_LINE.name, relation: HOSPITAL_LINE.relation, phone: HOSPITAL_LINE.phone, role: "hospital" },
  ];
  const routine = { wake: seed.wake, sleep: seed.sleep, activity: seed.activity };
  const has = (c: ElderSeed["cases"][number]) => seed.cases.includes(c);

  // ---- daily movement
  const movement = new Map<string, Record<string, HourRow>>();
  const declineDays = has("declining") ? chooseDistinct(rng, [1, 2, 3, 4, 5], 4) : new Set<number>();
  const hoursToday = np.h + 1;
  const fracToday = Math.max(0.15, np.min / 60);
  for (let off = HISTORY_DAYS - 1; off >= 0; off--) {
    let factor = between(rng, 0.88, 1.12);
    if (declineDays.has(off) || (has("declining") && off === 0)) factor = between(rng, 0.5, 0.62);
    const day = generateDay(rng, rooms, routine, factor, off === 0 ? hoursToday : 24, off === 0 ? fracToday : 1);
    movement.set(addDaysKey(today, -off), day);
  }

  // ---- nights: bathroom trips and restless nights (night n starts on day today-n)
  const bathroom = rooms.find((r) => r.kind === "bathroom");
  const bedroom = rooms.find((r) => r.kind === "bedroom");
  const bathVisits = new Map<string, number>();
  const restless = has("restless_nights") ? chooseDistinct(rng, [1, 2, 3, 4, 5, 6, 7], 5) : new Set<number>();
  const bathHigh = has("night_bathroom") ? chooseDistinct(rng, [1, 2, 3, 4, 5, 6, 7], 4) : new Set<number>();
  for (let n = HISTORY_DAYS - 1; n >= 1; n--) {
    const nightKey = addDaysKey(today, -n);
    const morning = movement.get(addDaysKey(today, -n + 1));
    const available = n === 1 ? hoursToday : 24;
    const visits = bathHigh.has(n) ? intBetween(rng, 3, 4) : Math.min(3, poisson(rng, 0.8));
    bathVisits.set(nightKey, visits);
    for (let v = 0; v < visits; v++) {
      const h = intBetween(rng, 0, 4);
      if (h >= available) continue;
      if (bathroom) addMinutes(morning, bathroom.id, h, intBetween(rng, 3, 6));
      if (bedroom) addMinutes(morning, bedroom.id, h, intBetween(rng, 1, 2));
    }
    if (restless.has(n) && bedroom) {
      for (let h = 1; h <= 4; h++) if (h < available) addMinutes(morning, bedroom.id, h, intBetween(rng, 2, 5));
    }
  }

  const todayMovement = movement.get(today);
  let inactiveSince: string | null = null;
  let offlineSince: string | null = null;
  let lastMovementOverride: LastMovement | null = null;

  // ---- planted: no movement anywhere for 5 hours today
  if (has("inactive") && todayMovement) {
    const lastH = Math.max(0, np.h - 5);
    for (const r of rooms) for (let h = lastH + 1; h <= np.h; h++) if (todayMovement[r.id][h] !== null) todayMovement[r.id][h] = 0;
    if (bathroom) todayMovement[bathroom.id][lastH] = Math.max(todayMovement[bathroom.id][lastH] ?? 0, 6);
    const lastAt = now - 5 * HOUR - 8 * MIN;
    inactiveSince = toIso(new Date(lastAt));
    lastMovementOverride = { room: "Bathroom", at: inactiveSince };
  }

  // ---- planted: kitchen radar offline for 2 hours
  if (has("sensor_offline") && todayMovement) {
    const kitchen = rooms.find((r) => r.kind === "kitchen");
    if (kitchen) {
      kitchen.online = false;
      offlineSince = toIso(new Date(now - 2 * HOUR - 4 * MIN));
      for (let h = Math.max(0, np.h - 1); h <= np.h; h++) todayMovement[kitchen.id][h] = null;
    }
  }

  // ---- last movement per room
  for (const r of rooms) r.last_movement_at = lastMovementInRoom(rng, movement, r.id, today, now, np.h, np.min);
  const latest = rooms
    .filter((r) => r.last_movement_at)
    .sort((a, b) => (b.last_movement_at as string).localeCompare(a.last_movement_at as string))[0];
  const lastMovement: LastMovement | null =
    lastMovementOverride ?? (latest ? { room: latest.name, at: latest.last_movement_at as string } : null);
  if (lastMovementOverride && bathroom) bathroom.last_movement_at = lastMovementOverride.at;

  // ---- visits
  const lastVisit = addDaysKey(today, -seed.lastVisitDaysAgo);
  const visits: VisitRecord[] = [
    { date: addDaysKey(lastVisit, -intBetween(rng, 27, 33)), visitor: pick(rng, STAFF), type: "care", notes: "Routine visit. All fine." },
    {
      date: lastVisit,
      visitor: pick(rng, STAFF),
      type: "care",
      notes: pick(rng, ["Routine visit. Talked about meals and sleep.", "Checked the walker and the bathroom mat.", "All fine. Family visited the same day."]),
    },
  ];

  return {
    seed,
    id: seed.id,
    name: seed.name,
    age: seed.age,
    simulated: seed.simulated,
    address: `No. ${seed.houseNo}, Sample Rd, ${seed.district} Dist., Hsinchu`,
    notes: seed.notes,
    rooms,
    contacts,
    phone: { device_id: `phone-${num}`, online: true, battery: Number(between(rng, 0.45, 1).toFixed(2)), charging: rng() < 0.8 },
    offlineSince,
    inactiveSince,
    movement,
    bathVisits,
    lastMovement,
    visitIntervalDays: 30,
    visits,
    suggestion: null,
  };
}

function lastMovementInRoom(
  rng: Rng,
  movement: Map<string, Record<string, HourRow>>,
  roomId: string,
  today: string,
  now: number,
  nowH: number,
  nowMin: number,
): string | null {
  for (let back = 0; back < 3; back++) {
    const key = addDaysKey(today, -back);
    const row = movement.get(key)?.[roomId];
    if (!row) continue;
    for (let h = back === 0 ? nowH : 23; h >= 0; h--) {
      const v = row[h];
      if (v === null || v === undefined || v <= 0) continue;
      if (back === 0 && h === nowH) return toIso(new Date(now - between(rng, 0.5, Math.max(1, Math.min(nowMin, 14))) * MIN));
      return toIso(new Date(parseDateKey(key).getTime() + h * HOUR + between(rng, 10, 55) * MIN));
    }
  }
  return null;
}

function contactsOf(e: ElderRecord) {
  const family = e.contacts.find((c) => c.role === "family") as Contact;
  return {
    family: { name: family.name, relation: family.relation, phone: family.phone },
    hospital: { name: HOSPITAL_LINE.name, phone: HOSPITAL_LINE.phone },
  };
}

function pickPlan(rng: Rng): Plan {
  const r = rng();
  if (r < 0.55) return "ok";
  if (r < 0.66) return "ok_unclear_first";
  if (r < 0.75) return "fell_ok_up";
  if (r < 0.79) return "ok_no_movement";
  if (r < 0.88) return "no_answer";
  if (r < 0.95) return "help";
  return "cant_get_up";
}

function generateHistory(d: Db, now: number) {
  for (const e of d.elders) {
    const rng = mulberry32(hashSeed(`${e.id}:incidents`));
    const extraFalseAlarmDays = e.seed.cases.includes("false_alarms") ? new Set([1, 2, 4, 6]) : new Set<number>();
    const lastVisit = e.visits[e.visits.length - 1].date;
    // Keep the demo readable: escalations since the last visit only for elders planted with one.
    const allowRecentEscalation = e.seed.cases.some((c) => c === "emergency" || c === "nobody_reached");
    for (let off = HISTORY_DAYS - 1; off >= 0; off--) {
      const key = addDaysKey(d.today, -off);
      const count = poisson(rng, e.seed.incidentRate) + (extraFalseAlarmDays.has(off) ? 1 : 0);
      for (let i = 0; i < count; i++) {
        const forcedOk = extraFalseAlarmDays.has(off) && i === count - 1;
        const placed = placeIncident(rng, e, key, now);
        if (!placed) continue;
        let plan: Plan = forcedOk ? "ok" : pickPlan(rng);
        const escalating = plan === "no_answer" || plan === "help" || plan === "cant_get_up";
        if (escalating && !allowRecentEscalation && key > lastVisit) plan = "ok";
        const rec = buildIncident(
          rng,
          {
            id: "tmp",
            elderId: e.id,
            elderName: e.name,
            roomName: placed.room.name,
            roomKind: placed.room.kind,
            source: e.simulated ? "simulated" : "live",
            peakAt: placed.peakAt,
            ...contactsOf(e),
            resolveBy: pick(rng, STAFF),
          },
          plan,
        );
        if (rec.timeline.some((t) => new Date(t.at).getTime() > now - 2 * MIN)) continue;
        d.incidents.push(rec);
      }
    }
  }
}

function placeIncident(rng: Rng, e: ElderRecord, key: string, now: number): { room: RoomInfo; peakAt: number } | null {
  const day = e.movement.get(key);
  if (!day) return null;
  const hourWeights = Array.from({ length: 24 }, (_, h) => e.rooms.reduce((sum, r) => sum + (day[r.id][h] ?? 0), 0));
  const h = weightedIndex(rng, hourWeights);
  if (hourWeights[h] === 0) return null;
  const room = e.rooms[weightedIndex(rng, e.rooms.map((r) => day[r.id][h] ?? 0))];
  const peakAt = parseDateKey(key).getTime() + h * HOUR + between(rng, 0, 59.5) * MIN;
  if (peakAt > now - 20 * MIN) return null;
  return { room, peakAt };
}

function plantOpenIncidents(d: Db, now: number) {
  for (const e of d.elders) {
    const rng = mulberry32(hashSeed(`${e.id}:open`));
    const room = (kind: RoomKind) => e.rooms.find((r) => r.kind === kind) ?? e.rooms[0];
    const base = (r: RoomInfo, peakAt: number) => ({
      id: "tmp",
      elderId: e.id,
      elderName: e.name,
      roomName: r.name,
      roomKind: r.kind,
      source: (e.simulated ? "simulated" : "live") as "simulated" | "live",
      peakAt,
      ...contactsOf(e),
      resolveBy: null,
    });
    // The radar's last movement must match the incident: the fall room, at the fall.
    const settleMovement = (r: RoomInfo, at: number) => {
      for (const other of e.rooms) {
        if (other.id === r.id) other.last_movement_at = toIso(new Date(at));
        else if (other.last_movement_at && new Date(other.last_movement_at).getTime() > at) {
          other.last_movement_at = toIso(new Date(at - between(rng, 8, 40) * MIN));
        }
      }
      e.lastMovement = { room: r.name, at: toIso(new Date(at)) };
    };
    if (e.seed.cases.includes("emergency")) {
      const peak = now - 6 * MIN - 2 * SEC;
      d.incidents.push(buildIncident(rng, { ...base(room("bathroom"), peak), openAt: "escalated_calling" }, "no_answer"));
      settleMovement(room("bathroom"), peak);
    }
    if (e.seed.cases.includes("asking")) {
      d.incidents.push(buildIncident(rng, { ...base(room("living_room"), now - 55 * SEC), openAt: "move_check", moveCheckMinutes: 5 }, "ok"));
      settleMovement(room("living_room"), now - 20 * SEC);
    }
    if (e.seed.cases.includes("nobody_reached")) {
      const peak = now - 4 * MIN;
      d.incidents.push(buildIncident(rng, base(room("kitchen"), peak), "help_nobody"));
      settleMovement(room("kitchen"), peak);
    }
  }
}

// ================================================================ helpers

function elderById(id: string): ElderRecord {
  const e = getDb().elders.find((x) => x.id === id);
  if (!e) throw new Error(`Elder ${id} not found`);
  return e;
}

const OPEN_STATES = new Set(["asking", "get_up", "move_check", "escalated"]);

function isOpen(i: IncidentRecord): boolean {
  return OPEN_STATES.has(i.state);
}

function openIncidentOf(elderId: string): IncidentRecord | null {
  const open = getDb().incidents.filter((i) => i.elder_id === elderId && isOpen(i));
  return open.length ? open[open.length - 1] : null;
}

function isNobodyReached(i: IncidentRecord): boolean {
  return i.flags.includes("nobody_reached");
}

function elderStatus(e: ElderRecord): { status: Status; since: string } {
  const open = openIncidentOf(e.id);
  if (open) {
    if (open.state === "escalated") return { status: isNobodyReached(open) ? "nobody_reached" : "emergency", since: open.opened_at };
    return { status: "asking", since: open.opened_at };
  }
  if (e.rooms.some((r) => !r.online) || !e.phone.online) return { status: "sensor_offline", since: e.offlineSince ?? toIso(new Date()) };
  if (e.inactiveSince) return { status: "inactive", since: e.inactiveSince };
  const ended = getDb()
    .incidents.filter((i) => i.elder_id === e.id && i.opened_at.startsWith(getDb().today))
    .map((i) => i.timeline[i.timeline.length - 1]?.at ?? i.opened_at)
    .sort();
  return { status: "ok", since: ended.length ? ended[ended.length - 1] : `${getDb().today}T00:00:00.000+08:00` };
}

function visitBadge(date: string, today: string): VisitBadgeKind {
  const diff = daysBetween(today, date);
  if (diff < 0) return "overdue";
  if (diff <= 2) return "due_2_days";
  if (diff <= 7) return "this_week";
  return "scheduled";
}

function nextVisitOf(e: ElderRecord): ElderNextVisit {
  const today = getDb().today;
  const last = e.visits.length ? e.visits[e.visits.length - 1].date : null;
  let date = last ? addDaysKey(last, e.visitIntervalDays) : today;
  let basedOn: ElderNextVisit["based_on"] = "routine";
  const s = e.suggestion;
  if (s && (s.status === "accepted" || s.status === "changed") && s.final_date && s.final_date < date) {
    date = s.final_date;
    basedOn = s.status === "changed" ? "changed_by_staff" : "accepted_suggestion";
  }
  return { date, badge: visitBadge(date, today), based_on: basedOn, last_visit: last };
}

function dailyActive(e: ElderRecord, key: string): number {
  const day = e.movement.get(key);
  if (!day) return 0;
  let sum = 0;
  for (const r of e.rooms) for (const v of day[r.id] ?? []) sum += v ?? 0;
  return sum;
}

function deepNightMinutes(e: ElderRecord, nightKey: string, roomId: string): number {
  const morning = e.movement.get(addDaysKey(nightKey, 1));
  let sum = 0;
  for (let h = 0; h <= 4; h++) sum += morning?.[roomId]?.[h] ?? 0;
  return sum;
}

function nightActive(e: ElderRecord, nightKey: string): number {
  const evening = e.movement.get(nightKey);
  const morning = e.movement.get(addDaysKey(nightKey, 1));
  let sum = 0;
  for (const r of e.rooms) {
    for (const h of [22, 23]) sum += evening?.[r.id]?.[h] ?? 0;
    for (let h = 0; h <= 5; h++) sum += morning?.[r.id]?.[h] ?? 0;
  }
  return sum;
}

const mean = (xs: number[]) => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : 0);
const round1 = (x: number) => Math.round(x * 10) / 10;

function isFalseAlarm(i: IncidentRecord): boolean {
  return i.outcome === "closed_ok" || i.resolution === "not_a_fall";
}

function isConfirmedFall(i: IncidentRecord): boolean {
  return i.metrics.confirmed_fall || i.resolution === "real_fall";
}

function toRow(i: IncidentRecord): IncidentRow {
  return {
    id: i.id,
    opened_at: i.opened_at,
    elder_id: i.elder_id,
    elder_name: i.elder_name,
    room: i.room,
    room_kind: i.room_kind,
    source: i.source,
    state: i.state,
    outcome: i.outcome,
    resolution: i.resolution,
    answer: i.answer,
    calls: summarizeCalls(i.calls),
  };
}

function toDetail(i: IncidentRecord): IncidentDetail {
  return {
    id: i.id,
    elder_id: i.elder_id,
    elder_name: i.elder_name,
    room: i.room,
    room_kind: i.room_kind,
    source: i.source,
    state: i.state,
    outcome: i.outcome,
    resolution: i.resolution,
    resolution_note: i.resolution_note,
    resolved_by: i.resolved_by,
    flags: [...i.flags],
    opened_at: i.opened_at,
    deadline_at: i.deadline_at,
    detection: { ...i.detection },
    timeline: i.timeline.map((t) => ({ ...t, data: t.data ? { ...t.data } : undefined })),
    calls: i.calls.map((c) => ({ ...c })),
    agent: i.agent ? { ...i.agent } : null,
  };
}

// ============================================================ visit signals

interface Signals {
  lowActivityDays: number;
  deepNightNights: number;
  deepNightBaseline: number;
  bathroomHighNights: number;
  bathroomBaseline: number;
  falseAlarms7d: number;
  falseAlarmBaseline: number;
  escalationsSinceVisit: number;
  lastEscalation: IncidentRecord | null;
  inactiveHours: number | null;
  deviceOfflineHours: number;
  daysSinceVisit: number;
}

function computeSignals(e: ElderRecord, now: number, includeOpen: boolean): Signals {
  const d = getDb();
  const today = d.today;
  const baseline = mean(Array.from({ length: 14 }, (_, i) => dailyActive(e, addDaysKey(today, -(i + 6)))));
  let lowActivityDays = 0;
  for (let off = 1; off <= 5; off++) if (baseline > 0 && dailyActive(e, addDaysKey(today, -off)) < 0.7 * baseline) lowActivityDays++;

  const bedroom = e.rooms.find((r) => r.kind === "bedroom");
  const restlessNight = (n: number) => (bedroom ? deepNightMinutes(e, addDaysKey(today, -n), bedroom.id) >= 6 : false);
  let deepNightNights = 0;
  for (let n = 1; n <= 7; n++) if (restlessNight(n)) deepNightNights++;
  let deepNightPrior = 0;
  for (let n = 8; n <= 21; n++) if (restlessNight(n)) deepNightPrior++;

  const hasBathroom = e.rooms.some((r) => r.kind === "bathroom");
  const priorBath = mean(Array.from({ length: 14 }, (_, i) => e.bathVisits.get(addDaysKey(today, -(i + 8))) ?? 0));
  let bathroomHighNights = 0;
  if (hasBathroom) {
    for (let n = 1; n <= 7; n++) if ((e.bathVisits.get(addDaysKey(today, -n)) ?? 0) >= Math.max(3, 2 * priorBath)) bathroomHighNights++;
  }

  const mine = d.incidents.filter((i) => i.elder_id === e.id && (includeOpen || !isOpen(i)));
  const since7 = addDaysKey(today, -6);
  const falseAlarms7d = mine.filter((i) => i.opened_at.slice(0, 10) >= since7 && isFalseAlarm(i)).length;
  const prior28 = mine.filter((i) => {
    const k = i.opened_at.slice(0, 10);
    return k >= addDaysKey(today, -34) && k < since7 && isFalseAlarm(i);
  }).length;
  const lastVisit = e.visits.length ? e.visits[e.visits.length - 1].date : addDaysKey(today, -30);
  const escalations = mine.filter((i) => i.outcome === "escalated" && i.opened_at.slice(0, 10) > lastVisit);

  return {
    lowActivityDays,
    deepNightNights,
    deepNightBaseline: round1((deepNightPrior * 7) / 14),
    bathroomHighNights,
    bathroomBaseline: round1(priorBath),
    falseAlarms7d,
    falseAlarmBaseline: round1(prior28 / 4),
    escalationsSinceVisit: escalations.length,
    lastEscalation: escalations.length ? escalations[escalations.length - 1] : null,
    inactiveHours: e.inactiveSince ? (now - new Date(e.inactiveSince).getTime()) / HOUR : null,
    deviceOfflineHours: e.offlineSince ? (now - new Date(e.offlineSince).getTime()) / HOUR : 0,
    daysSinceVisit: daysBetween(lastVisit, today),
  };
}

const URGENCY_RANK: Record<Urgency, number> = { low: 0, medium: 1, high: 2 };

function suggestionFromSignals(
  e: ElderRecord,
  s: Signals,
  createdAt: number,
  source: "analyst_agent" | "rules",
): VisitSuggestion {
  const d = getDb();
  const reasons: SuggestionReason[] = [];
  let within = Infinity;
  let urgency: Urgency = "low";
  const raise = (u: Urgency, days: number) => {
    within = Math.min(within, days);
    if (URGENCY_RANK[u] > URGENCY_RANK[urgency]) urgency = u;
  };
  const times = (n: number) => (n === 1 ? "1 night" : `${n} nights`);

  if (s.escalationsSinceVisit > 0 && s.lastEscalation) {
    reasons.push({
      finding: `${plural(s.escalationsSinceVisit, "escalated incident")} since the last visit; the latest on ${formatDate(s.lastEscalation.opened_at)} in the ${s.lastEscalation.room.toLowerCase()}`,
      evidence: { signal: "escalations_since_visit", value: s.escalationsSinceVisit, baseline: 0, window_days: s.daysSinceVisit },
    });
    raise("high", 2);
  }
  if (s.inactiveHours !== null) {
    reasons.push({
      finding: `No movement in any room for ${Math.round(s.inactiveHours)} hours today; last seen in the ${(e.lastMovement?.room ?? "house").toLowerCase()}`,
      evidence: { signal: "inactivity_alerts_since_visit", value: 1, baseline: 0, window_days: s.daysSinceVisit },
    });
    raise("high", 2);
  }
  if (s.lowActivityDays >= 3) {
    reasons.push({
      finding: `Little movement in the house: active time below 70% of the 14-day average on ${s.lowActivityDays} of the last 5 days`,
      evidence: { signal: "low_activity_days", value: s.lowActivityDays, baseline: 0, window_days: 5 },
    });
    raise("medium", 3);
  }
  if (s.deepNightNights >= 3 && s.deepNightBaseline <= 1.5) {
    reasons.push({
      finding: `Bedroom movement at night (00:00–05:00) on ${s.deepNightNights} of the last 7 nights; usually ${times(s.deepNightBaseline)} in 7`,
      evidence: { signal: "deep_night_bedroom_nights", value: s.deepNightNights, baseline: s.deepNightBaseline, window_days: 7 },
    });
    raise("medium", 7);
  }
  if (s.bathroomHighNights >= 3) {
    reasons.push({
      finding: `Night bathroom trips at least twice the usual (${s.bathroomBaseline} a night) on ${s.bathroomHighNights} of the last 7 nights`,
      evidence: { signal: "night_bathroom_high_nights", value: s.bathroomHighNights, baseline: s.bathroomBaseline, window_days: 7 },
    });
    raise("medium", 7);
  }
  if (s.falseAlarms7d >= 3) {
    reasons.push({
      finding: `${s.falseAlarms7d} false alarms in the last 7 days (usually ${s.falseAlarmBaseline} a week): check for unsteadiness or the sensor position`,
      evidence: { signal: "false_alarms_7d", value: s.falseAlarms7d, baseline: s.falseAlarmBaseline, window_days: 7 },
    });
    raise("low", 7);
  }
  if (s.deviceOfflineHours >= 24) {
    reasons.push({
      finding: `A sensor has been offline for ${Math.round(s.deviceOfflineHours)} hours`,
      evidence: { signal: "device_offline_hours", value: Math.round(s.deviceOfflineHours), baseline: 0, window_days: 1 },
    });
    raise("medium", 1);
  }

  const needed = reasons.length > 0;
  d.seq.suggestion += 1;
  return {
    id: `vs-${String(d.seq.suggestion).padStart(4, "0")}`,
    source,
    status: needed ? "pending" : "not_needed",
    model: source === "analyst_agent" ? MODEL : null,
    created_at: toIso(new Date(createdAt)),
    visit_needed: needed,
    visit_by: needed ? addDaysKey(d.today, within) : null,
    urgency: needed ? urgency : "low",
    reasons,
    reviewer: null,
    reviewed_at: null,
    review_note: null,
    final_date: null,
  };
}

function morningRun(now: number): number {
  const p = parts(new Date(now));
  const run = parseDateKey(dateKey(new Date(now))).getTime() + 7 * HOUR;
  return p.h >= 7 ? run : run - 24 * HOUR;
}

function initialSuggestion(d: Db, e: ElderRecord, now: number): VisitSuggestion {
  if (e.seed.cases.includes("accepted_visit")) {
    d.seq.suggestion += 1;
    const created = morningRun(now) - 3 * 24 * HOUR;
    return {
      id: `vs-${String(d.seq.suggestion).padStart(4, "0")}`,
      source: "analyst_agent",
      status: "accepted",
      model: MODEL,
      created_at: toIso(new Date(created)),
      visit_needed: true,
      visit_by: addDaysKey(d.today, 2),
      urgency: "medium",
      reasons: [
        {
          finding: "Little movement in the house: active time below 70% of the 14-day average on 3 of the last 5 days",
          evidence: { signal: "low_activity_days", value: 3, baseline: 0, window_days: 5 },
        },
      ],
      reviewer: "Grace Wu",
      reviewed_at: toIso(new Date(created + 2 * HOUR + 12 * MIN)),
      review_note: "Agreed. Will check his mobility and appetite.",
      final_date: addDaysKey(d.today, 2),
    };
  }
  const signals = computeSignals(e, now, false);
  const source = e.seed.cases.includes("night_bathroom") ? "rules" : "analyst_agent";
  let created = morningRun(now);
  if (e.inactiveSince) created = Math.min(now - 5 * MIN, new Date(e.inactiveSince).getTime() + HOUR);
  return suggestionFromSignals(e, signals, created, source);
}

// ================================================================= queries

export function getElders(): ElderTile[] {
  const d = getDb();
  const tiles = d.elders.map((e) => {
    const { status, since } = elderStatus(e);
    const today = e.movement.get(d.today);
    const movementToday = Array.from({ length: 24 }, (_, h) => {
      let any = false;
      let sum = 0;
      for (const r of e.rooms) {
        const v = today?.[r.id]?.[h];
        if (v !== null && v !== undefined) {
          any = true;
          sum += v;
        }
      }
      return any ? Math.min(60, sum) : null;
    });
    const nv = nextVisitOf(e);
    const tile: ElderTile = {
      id: e.id,
      name: e.name,
      age: e.age,
      simulated: e.simulated,
      status,
      status_since: since,
      open_incident_id: openIncidentOf(e.id)?.id ?? null,
      last_movement: e.lastMovement ? { ...e.lastMovement } : null,
      movement_today: movementToday,
      detections_today: d.incidents.filter((i) => i.elder_id === e.id && i.opened_at.startsWith(d.today)).length,
      next_visit: { date: nv.date, badge: nv.badge },
      visit_suggestion_pending: !!e.suggestion && e.suggestion.status === "pending" && e.suggestion.visit_needed,
    };
    return tile;
  });
  return tiles.sort((a, b) => STATUS_ORDER.indexOf(a.status) - STATUS_ORDER.indexOf(b.status) || a.name.localeCompare(b.name));
}

export function getElder(id: string): ElderDetail {
  const e = elderById(id);
  const { status } = elderStatus(e);
  return {
    id: e.id,
    name: e.name,
    age: e.age,
    simulated: e.simulated,
    address: e.address,
    notes: e.notes,
    status,
    open_incident_id: openIncidentOf(e.id)?.id ?? null,
    contacts: e.contacts.map((c) => ({ ...c })),
    rooms: e.rooms.map((r) => ({ ...r })),
    phone: { ...e.phone },
    next_visit: nextVisitOf(e),
    visit_suggestion: e.suggestion ? structuredClone(e.suggestion) : null,
  };
}

export function getMovement(id: string, date: string, room: string): MovementDay {
  const e = elderById(id);
  const day = e.movement.get(date);
  const rooms = e.rooms.filter((r) => room === "all" || r.id === room);
  return {
    date,
    rooms: rooms.map((r) => ({ id: r.id, name: r.name, kind: r.kind })),
    hours: Array.from({ length: 24 }, (_, h) => ({
      hour: h,
      minutes: Object.fromEntries(rooms.map((r) => [r.id, day ? (day[r.id]?.[h] ?? null) : null])),
    })),
  };
}

export function getStats(id: string, period: StatsPeriod): ElderStats {
  const d = getDb();
  const e = elderById(id);
  const len = period === "today" ? 1 : period === "7d" ? 7 : 30;
  const from = addDaysKey(d.today, -(len - 1));
  const prevFrom = addDaysKey(from, -len);
  const prevTo = addDaysKey(from, -1);
  const inRange = (i: IncidentRecord, a: string, b: string) => {
    const k = i.opened_at.slice(0, 10);
    return k >= a && k <= b;
  };
  const mine = d.incidents.filter((i) => i.elder_id === id);
  const cur = mine.filter((i) => inRange(i, from, d.today));
  const prev = mine.filter((i) => inRange(i, prevFrom, prevTo));
  const cmp = (fn: (i: IncidentRecord) => boolean) => ({ value: cur.filter(fn).length, previous: prev.filter(fn).length });
  const answers = (list: IncidentRecord[]) =>
    median(list.map((i) => i.metrics.answer_s).filter((x): x is number => x !== null));
  const activeDays = period === "today" ? [d.today] : dateRange(from, addDaysKey(d.today, -1));
  return {
    period,
    detections: { value: cur.length, previous: prev.length },
    confirmed_falls: cmp(isConfirmedFall),
    false_alarms: cmp(isFalseAlarm),
    hospital_calls: cmp((i) => i.outcome === "escalated"),
    family_only_calls: cmp((i) => i.outcome === "family_only"),
    median_answer_s: { value: answers(cur), previous: answers(prev) },
    active_min_per_day: {
      value: Math.round(mean(activeDays.map((k) => dailyActive(e, k)))),
      baseline_14d: Math.round(mean(Array.from({ length: 14 }, (_, i) => dailyActive(e, addDaysKey(d.today, -(i + 1)))))),
    },
  };
}

export function getNights(id: string, days = 14): Nights {
  const d = getDb();
  const e = elderById(id);
  const rooms = e.rooms.filter((r) => r.kind === "bedroom" || r.kind === "bathroom");
  const hasBathroom = e.rooms.some((r) => r.kind === "bathroom");
  const nightRow = (n: number) => {
    const key = addDaysKey(d.today, -n);
    return {
      date: key,
      deep_night_min: Object.fromEntries(rooms.map((r) => [r.id, deepNightMinutes(e, key, r.id)])),
      night_active_min: nightActive(e, key),
      bathroom_visits: hasBathroom ? (e.bathVisits.get(key) ?? 0) : 0,
    };
  };
  const shown = Array.from({ length: days }, (_, i) => nightRow(days - i));
  const prior = Array.from({ length: 14 }, (_, i) => nightRow(days + 1 + i));
  return {
    days,
    rooms: rooms.map((r) => ({ id: r.id, name: r.name, kind: r.kind })),
    nights: shown,
    average: {
      deep_night_min: Object.fromEntries(rooms.map((r) => [r.id, round1(mean(prior.map((p) => p.deep_night_min[r.id])))])),
      night_active_min: round1(mean(prior.map((p) => p.night_active_min))),
      bathroom_visits: round1(mean(prior.map((p) => p.bathroom_visits))),
    },
  };
}

export function getElderIncidents(id: string, limit = 10): IncidentRow[] {
  return getDb()
    .incidents.filter((i) => i.elder_id === id)
    .slice(-limit)
    .reverse()
    .map(toRow);
}

export function getIncident(id: string): IncidentDetail {
  const i = getDb().incidents.find((x) => x.id === id);
  if (!i) throw new Error(`Incident ${id} not found`);
  return toDetail(i);
}

export function getOpenIncidents(): OpenIncident[] {
  const rank = (i: IncidentRecord) => (i.state === "escalated" ? (isNobodyReached(i) ? 0 : 1) : 2);
  return getDb()
    .incidents.filter(isOpen)
    .sort((a, b) => rank(a) - rank(b) || b.opened_at.localeCompare(a.opened_at))
    .map((i) => ({ ...toRow(i), nobody_reached: isNobodyReached(i) }));
}

function applyFilters(f: AnalyticsFilters): IncidentRecord[] {
  return getDb().incidents.filter((i) => {
    const k = i.opened_at.slice(0, 10);
    if (k < f.from || k > f.to) return false;
    if (f.elder !== "all" && i.elder_id !== f.elder) return false;
    if (f.room !== "all" && i.room_kind !== f.room) return false;
    if (f.outcome !== "all" && i.outcome !== f.outcome) return false;
    if (f.source !== "all" && i.source !== f.source) return false;
    return true;
  });
}

export function getAnalytics(f: AnalyticsFilters): Analytics {
  const list = applyFilters(f);
  const total = list.length;
  const falseAlarms = list.filter(isFalseAlarm).length;
  const byDay = new Map(dateRange(f.from, f.to).map((k) => [k, { date: k, escalated: 0, family_only: 0, closed_ok: 0, open: 0 }]));
  const byHour = Array.from({ length: 24 }, (_, hour) => ({ hour, count: 0 }));
  const byRoom = new Map<RoomKind, number>();
  for (const i of list) {
    const row = byDay.get(i.opened_at.slice(0, 10));
    if (row) row[i.outcome] += 1;
    byHour[parts(new Date(i.opened_at)).h].count += 1;
    byRoom.set(i.room_kind, (byRoom.get(i.room_kind) ?? 0) + 1);
  }
  return {
    kpis: {
      total,
      confirmed_falls: list.filter(isConfirmedFall).length,
      false_alarms: falseAlarms,
      false_alarm_rate: total ? falseAlarms / total : null,
      median_fall_to_question_s: median(list.map((i) => i.metrics.fall_to_question_s)),
      median_escalation_to_call_s: median(list.map((i) => i.metrics.escalation_to_call_s).filter((x): x is number => x !== null)),
    },
    per_day: [...byDay.values()],
    by_hour: byHour,
    by_room: [...byRoom.entries()].map(([room, count]) => ({ room, count })).sort((a, b) => b.count - a.count),
  };
}

export function listIncidents(
  f: AnalyticsFilters,
  sort: IncidentSortKey,
  dir: "asc" | "desc",
  page: number,
  pageSize: number,
): IncidentPage {
  const rows = applyFilters(f).map(toRow);
  const key = (r: IncidentRow): string =>
    sort === "opened_at" ? r.opened_at : sort === "elder_name" ? r.elder_name : sort === "room" ? r.room : String(OUTCOME_ORDER.indexOf(r.outcome));
  rows.sort((a, b) => (dir === "asc" ? key(a).localeCompare(key(b)) : key(b).localeCompare(key(a))));
  return { total: rows.length, rows: rows.slice(page * pageSize, page * pageSize + pageSize) };
}

// ================================================================== reports

function reportNumbers(e: ElderRecord, from: string, to: string): ReportNumbers {
  const d = getDb();
  const list = d.incidents.filter((i) => i.elder_id === e.id && i.opened_at.slice(0, 10) >= from && i.opened_at.slice(0, 10) <= to);
  const lastFull = to >= d.today ? addDaysKey(d.today, -1) : to;
  const days = from === to ? [from] : dateRange(from, lastFull < from ? from : lastFull);
  return {
    detections: list.length,
    confirmed_falls: list.filter(isConfirmedFall).length,
    false_alarms: list.filter(isFalseAlarm).length,
    hospital_calls: list.filter((i) => i.outcome === "escalated").length,
    family_only_calls: list.filter((i) => i.outcome === "family_only").length,
    median_answer_s: median(list.map((i) => i.metrics.answer_s).filter((x): x is number => x !== null)),
    active_min_per_day: Math.round(mean(days.map((k) => dailyActive(e, k)))),
    baseline_14d: Math.round(mean(Array.from({ length: 14 }, (_, i) => dailyActive(e, addDaysKey(from, -(i + 1)))))),
  };
}

function templateSummary(e: ElderRecord, n: ReportNumbers, period: ReportPeriod, s: VisitSuggestion | null, nv: ElderNextVisit): string {
  const who = firstName(e.name);
  const when = period === "day" ? "that day" : period === "week" ? "this week" : "this month";
  const ratio = n.baseline_14d > 0 ? n.active_min_per_day / n.baseline_14d : null;
  const level =
    ratio === null ? "" : ratio < 0.8 ? `, less than usual (${Math.round(ratio * 100)}% of the 14-day average)` : ratio > 1.2 ? ", more than usual" : ", close to the usual level";
  let text = `${who} was active about ${(n.active_min_per_day / 60).toFixed(1)} hours a day ${when}${level}.`;
  text +=
    n.detections === 0
      ? " There were no fall detections."
      : ` There ${n.detections === 1 ? "was 1 detection" : `were ${n.detections} detections`}: ${plural(n.false_alarms, "false alarm")}, ${plural(n.confirmed_falls, "confirmed fall")} and ${plural(n.hospital_calls, "hospital call")}.`;
  if (s && s.visit_needed && s.status === "pending" && s.visit_by) {
    text += ` The analyst agent suggests a visit by ${formatDate(s.visit_by)} (${s.reasons[0]?.finding.charAt(0).toLowerCase()}${s.reasons[0]?.finding.slice(1)}); it is waiting for staff review.`;
  } else {
    text += ` The next visit is planned for ${formatDate(nv.date)}.`;
  }
  return text;
}

function reportSection(e: ElderRecord, from: string, to: string, period: ReportPeriod): ReportElderSection {
  const d = getDb();
  const numbers = reportNumbers(e, from, to);
  const list = d.incidents.filter((i) => i.elder_id === e.id && i.opened_at.slice(0, 10) >= from && i.opened_at.slice(0, 10) <= to);
  const nv = nextVisitOf(e);
  const lastDay = to > d.today ? d.today : to;
  return {
    elder: { id: e.id, name: e.name, age: e.age, simulated: e.simulated },
    numbers,
    daily_active: period === "day" ? [] : dateRange(from, lastDay).map((k) => ({ date: k, minutes: dailyActive(e, k) })),
    movement: period === "day" ? getMovement(e.id, from, "all") : null,
    incidents: [...list].reverse().slice(0, 12).map(toRow),
    false_alarms: list.filter(isFalseAlarm).reverse().map(toRow),
    next_visit: nv,
    visit_suggestion: e.suggestion ? structuredClone(e.suggestion) : null,
    summary: { text: templateSummary(e, numbers, period, e.suggestion, nv), written_by: "template", model: null },
  };
}

export function createReport(elderId: string | null, period: ReportPeriod, date: string): Report {
  const d = getDb();
  const len = period === "day" ? 1 : period === "week" ? 7 : 30;
  const from = addDaysKey(date, -(len - 1));
  const elders = elderId ? [elderById(elderId)] : d.elders;
  const sections = elders.map((e) => reportSection(e, from, date, period));
  d.seq.report += 1;
  const sum = (fn: (s: ReportElderSection) => number) => sections.reduce((a, s) => a + fn(s), 0);
  return {
    id: `rep-${String(d.seq.report).padStart(4, "0")}`,
    generated_at: toIso(new Date()),
    elder_id: elderId,
    period,
    from,
    to: date,
    simulated: elders.some((e) => e.simulated),
    fleet: elderId
      ? null
      : {
          elders: elders.length,
          detections: sum((s) => s.numbers.detections),
          confirmed_falls: sum((s) => s.numbers.confirmed_falls),
          false_alarms: sum((s) => s.numbers.false_alarms),
          hospital_calls: sum((s) => s.numbers.hospital_calls),
          visits_suggested: sections.filter((s) => s.visit_suggestion?.status === "pending" && s.visit_suggestion.visit_needed).length,
        },
    sections,
  };
}

// ================================================================ mutations

export function resolveIncident(id: string, resolution: Resolution, note: string, reviewer: string): IncidentDetail {
  const i = getDb().incidents.find((x) => x.id === id);
  if (!i) throw new Error(`Incident ${id} not found`);
  if (i.state !== "escalated") throw new Error("Only escalated incidents can be resolved.");
  i.state = "resolved";
  i.resolution = resolution;
  i.resolution_note = note || null;
  i.resolved_by = reviewer;
  i.deadline_at = null;
  i.timeline.push({
    at: toIso(new Date()),
    kind: "resolve",
    text: `Resolved as ${RESOLUTION_LABEL[resolution]} by ${reviewer}${note ? `: ${note}` : ""}`,
  });
  emit({ type: "incident", change: "resolved", id: i.id, elder_id: i.elder_id });
  // AGT-8: the analyst agent re-checks the elder after an incident is resolved.
  setTimeout(() => {
    const e = elderById(i.elder_id);
    replaceSuggestion(e, computeSignals(e, Date.now(), false));
  }, 1500);
  return toDetail(i);
}

function replaceSuggestion(e: ElderRecord, signals: Signals): VisitSuggestion {
  const next = suggestionFromSignals(e, signals, Date.now(), "analyst_agent");
  const cur = e.suggestion;
  // A plan staff already accepted stays, unless the agent finds something new or more urgent.
  const planned = cur && (cur.status === "accepted" || cur.status === "changed") && cur.final_date && cur.final_date >= getDb().today;
  const newFindings = next.reasons.some((r) => !cur?.reasons.some((c) => c.evidence.signal === r.evidence.signal));
  const sooner = !!next.visit_by && !!cur?.final_date && next.visit_by < cur.final_date;
  const keepPlan = planned && (!next.visit_needed || (!newFindings && !sooner));
  if (!keepPlan) e.suggestion = next;
  emit({ type: "visit_suggestion", elder_id: e.id, id: (e.suggestion as VisitSuggestion).id });
  return structuredClone(e.suggestion as VisitSuggestion);
}

export function checkVisitSuggestion(elderId: string): VisitSuggestion {
  const e = elderById(elderId);
  return replaceSuggestion(e, computeSignals(e, Date.now(), false));
}

export function reviewSuggestion(
  id: string,
  action: "accept" | "change" | "dismiss",
  date: string | null,
  note: string,
  reviewer: string,
): ElderDetail {
  const e = getDb().elders.find((x) => x.suggestion?.id === id);
  if (!e || !e.suggestion) throw new Error(`Suggestion ${id} not found`);
  const s = e.suggestion;
  if (s.status !== "pending") throw new Error("This suggestion was already reviewed.");
  s.status = action === "accept" ? "accepted" : action === "change" ? "changed" : "dismissed";
  s.final_date = action === "accept" ? s.visit_by : action === "change" ? date : null;
  s.reviewer = reviewer;
  s.reviewed_at = toIso(new Date());
  s.review_note = note || null;
  emit({ type: "visit_suggestion", elder_id: e.id, id: s.id });
  return getElder(e.id);
}

export function recordVisit(
  elderId: string,
  visit: { date: string; visitor: string; type: "care" | "device"; notes: string },
): ElderDetail {
  const e = elderById(elderId);
  e.visits.push({ ...visit });
  e.visits.sort((a, b) => a.date.localeCompare(b.date));
  // Signals from before the visit stop counting (VIS-7).
  if (e.suggestion && e.suggestion.status !== "not_needed") {
    e.suggestion = { ...e.suggestion, status: e.suggestion.status === "pending" ? "dismissed" : e.suggestion.status, final_date: null };
    if (e.suggestion.status === "dismissed" && !e.suggestion.review_note) e.suggestion.review_note = `Visited on ${formatDate(visit.date)}.`;
  }
  if (e.inactiveSince && visit.date === getDb().today) e.inactiveSince = null;
  emit({ type: "elder", id: e.id });
  return getElder(e.id);
}

// ====================================================== planted timers

/** Planted movement checks close themselves when their window ends. */
function tick() {
  const now = Date.now();
  for (const i of getDb().incidents) {
    if (i.dev || i.state !== "move_check" || !i.deadline_at) continue;
    if (new Date(i.deadline_at).getTime() > now) continue;
    const at = toIso(new Date(now));
    i.timeline.push({ at, kind: "state", text: `Movement seen in the ${i.room}. Closed as not a fall.` });
    i.timeline.push({ at, kind: "question", text: PHONE.closed });
    i.state = "closed";
    i.outcome = "closed_ok";
    i.deadline_at = null;
    emit({ type: "incident", change: "updated", id: i.id, elder_id: i.elder_id });
  }
}

// ====================================================== demo scenarios

export type Scenario = "no_answer" | "says_ok" | "says_help" | "nobody_reached";
let scenarioTimers: ReturnType<typeof setTimeout>[] = [];

export function resetLive() {
  scenarioTimers.forEach(clearTimeout);
  scenarioTimers = [];
  const d = getDb();
  const removed = d.incidents.filter((i) => i.dev);
  d.incidents = d.incidents.filter((i) => !i.dev);
  for (const i of removed) emit({ type: "incident", change: "resolved", id: i.id, elder_id: i.elder_id });
}

export function runScenario(kind: Scenario) {
  resetLive();
  const d = getDb();
  const e = elderById(LIVE_ID);
  const room = e.rooms[0];
  const { family, hospital } = contactsOf(e);
  const start = Date.now();
  d.seq.incident += 1;
  const id = `inc-${String(d.seq.incident).padStart(4, "0")}`;
  const now = () => toIso(new Date());
  const score = kind === "says_ok" ? 1.21 : 1.86;
  const rec: IncidentRecord = {
    id,
    elder_id: e.id,
    elder_name: e.name,
    room: room.name,
    room_kind: room.kind,
    source: "live",
    state: "asking",
    outcome: "open",
    resolution: null,
    resolution_note: null,
    resolved_by: null,
    flags: [],
    opened_at: now(),
    deadline_at: toIso(new Date(start + (60 * SEC) / DEMO_SPEED)),
    detection: { peak_at: toIso(new Date(start - 2100)), score_mps: score, threshold_mps: 1, severity: score >= 1.5 ? "high_impact" : "suspected" },
    timeline: [
      { at: now(), kind: "detection", text: `Fall-like movement in the ${room.name}: ${score.toFixed(2)} m/s (${score >= 1.5 ? "high impact" : "suspected"})`, data: { score_mps: score } },
      { at: now(), kind: "question", text: PHONE.ask },
    ],
    calls: [],
    agent: null,
    metrics: { fall_to_question_s: 2.3, answer_s: null, escalation_to_call_s: null, confirmed_fall: false },
    answer: null,
    dev: true,
  };
  d.incidents.push(rec);
  emit({ type: "incident", change: "started", id, elder_id: e.id });

  const at = (seconds: number, fn: () => void, change: "updated" | "escalated" | "nobody_reached" = "updated") => {
    scenarioTimers.push(
      setTimeout(() => {
        fn();
        emit({ type: "incident", change, id, elder_id: e.id });
      }, (seconds * SEC) / DEMO_SPEED),
    );
  };
  const push = (k: IncidentRecord["timeline"][number]["kind"], text: string, data?: Record<string, string | number | boolean | null>) =>
    rec.timeline.push({ at: now(), kind: k, text, data });
  const setCall = (role: "family" | "hospital", status: CallRow["status"], attempt: number) => {
    const contact = role === "family" ? { name: `${family.name} (${family.relation})`, phone: family.phone } : hospital;
    const existing = rec.calls.find((c) => c.role === role);
    if (existing) {
      existing.status = status;
      existing.attempts = attempt;
    } else rec.calls.push({ role, name: contact.name, phone: contact.phone, purpose: "escalation", attempts: attempt, status });
    const label = status === "completed" ? "connected" : status.replace("-", " ");
    push("call", `${contact.name} (${contact.phone}): ${label}, attempt ${attempt}`, { role, status, attempt });
    if (status === "completed" && rec.metrics.escalation_to_call_s === null) rec.metrics.escalation_to_call_s = 8;
  };
  const escalate = (reason: string) => {
    push("decision", `Escalated: ${reason}.`);
    push("question", PHONE.escalate);
    rec.state = "escalated";
    rec.outcome = "escalated";
    rec.deadline_at = null;
    setCall("hospital", "ringing", 1);
    setCall("family", "ringing", 1);
  };

  switch (kind) {
    case "no_answer":
      at(30, () => {
        push("question", PHONE.reask);
      });
      at(60, () => escalate("they did not answer for 60 seconds"), "escalated");
      at(68, () => {
        setCall("hospital", "completed", 1);
        setCall("family", "no-answer", 1);
      });
      at(98, () => setCall("family", "completed", 2));
      break;
    case "says_help":
      at(6, () => {
        push("answer", "Help me", { class: "help", confidence: 0.91 });
        rec.answer = "Help me";
        rec.metrics.answer_s = 6;
        escalate("they asked for help");
      }, "escalated");
      at(14, () => {
        setCall("hospital", "completed", 1);
        setCall("family", "completed", 1);
      });
      break;
    case "says_ok":
      at(6, () => {
        push("answer", "I'm OK", { class: "ok", confidence: 0.94 });
        rec.answer = "I'm OK";
        rec.metrics.answer_s = 6;
        push("decision", "Classified as OK. There was movement since the fall, so the radar must see movement within 5 min.");
        push("question", PHONE.moveCheck);
        rec.state = "move_check";
        rec.deadline_at = toIso(new Date(Date.now() + (5 * MIN) / DEMO_SPEED));
      });
      at(36, () => {
        push("state", `Movement seen in the ${room.name}. Closed as not a fall.`);
        push("question", PHONE.closed);
        rec.state = "closed";
        rec.outcome = "closed_ok";
        rec.deadline_at = null;
      });
      break;
    case "nobody_reached":
      at(6, () => {
        push("answer", "Help", { class: "help", confidence: 0.89 });
        rec.answer = "Help";
        rec.metrics.answer_s = 6;
        escalate("they asked for help");
      }, "escalated");
      at(14, () => {
        setCall("hospital", "failed", 1);
        setCall("family", "no-answer", 1);
      });
      at(44, () => {
        setCall("hospital", "failed", 2);
        setCall("family", "no-answer", 2);
      });
      at(
        74,
        () => {
          setCall("hospital", "failed", 3);
          setCall("family", "no-answer", 3);
          push("decision", "Nobody reached after 3 attempts per number. The phone is sounding its alarm.");
          push("question", PHONE.nobody);
          rec.flags.push("nobody_reached");
        },
        "nobody_reached",
      );
      break;
  }
}

export function getMeta() {
  return { generated_at: toIso(new Date(getDb().generatedAt)), dummy: true as const };
}
