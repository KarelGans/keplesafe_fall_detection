import type {
  AnswerClass,
  CallRow,
  CallStatus,
  IncidentDetail,
  IncidentState,
  Outcome,
  Resolution,
  RoomKind,
  TimelineItem,
} from "@/lib/types";
import { SEC, MIN, toIso } from "@/lib/time";
import { between, chance, pick, type Rng } from "./random";

// Sentences from REQUIREMENTS.md §5.1 and §5.3.
export const PHONE = {
  ask: "Possible fall detected. Are you OK? Say 'I'm OK', or say 'Help'.",
  reask: "I did not hear you. If you are OK, say 'I'm OK'. If you need help, say 'Help'.",
  getUp: "Can you get up by yourself? Say 'Yes' or 'No'.",
  moveCheck: "OK. I will keep watching for a few minutes.",
  escalate: "I am calling the hospital and your family now. Please stay still.",
  family: "OK. I will let your family know.",
  closed: "Thank you. I will keep watching over you.",
  nobody: "I could not reach anyone. Please call out loudly, or bang on the floor or a wall.",
} as const;

const ANSWERS = {
  ok: ["I'm OK", "I'm fine", "No, I didn't fall", "I'm alright, I just sat down", "I'm OK, thank you"],
  fell_ok: ["I fell, but I'm OK", "I fell, I'm fine"],
  help: ["Help", "Help me", "It hurts", "I'm not OK", "Help, I can't get up"],
  yes: ["Yes", "Yes, I'm up"],
  no: ["No", "I can't"],
  unclear: ["Mm... what?", "Hello?", "Wait"],
} as const;

const RESOLUTION_NOTES: Record<Resolution, readonly string[]> = {
  real_fall: [
    "Daughter found her on the floor. No injury.",
    "Ambulance took him to the ER for a check-up. Home the same day.",
    "Fell in the bathroom. Bruised hip, treated at home.",
    "Neighbor helped him up. Family visited in the evening.",
  ],
  not_a_fall: [
    "She was in the garden and did not hear the phone.",
    "Dropped into the sofa. The phone was in another room.",
    "Hearing aid was off. She was fine.",
  ],
  unknown: ["Could not confirm what happened. Family will check in tomorrow."],
};

export const RESOLUTION_LABEL: Record<Resolution, string> = {
  real_fall: "real fall",
  not_a_fall: "not a fall",
  unknown: "unknown",
};

// ---------------------------------------------------------------- movement

export interface Routine {
  wake: number;
  sleep: number;
  activity: number;
}

export type HourRow = (number | null)[];

/** Typical minutes with movement for a room at an hour of the day. */
export function expectedMinutes(kind: RoomKind, h: number, r: Routine): number {
  const awake = h >= r.wake && h < r.sleep;
  switch (kind) {
    case "bedroom":
      // Deep night (00:00-05:00) is almost still; turning over rarely counts as movement.
      if (!awake) return h < 5 ? 0.3 : 1.2;
      if (h === r.wake) return 12;
      if (h === r.sleep - 1) return 10;
      if (h === 14) return 7;
      return 3;
    case "bathroom":
      if (!awake) return 0;
      if (h === r.wake) return 14;
      if (h === r.wake + 1) return 5;
      if (h === r.sleep - 1) return 9;
      if (h === 13 || h === 19) return 5;
      return 2.5;
    case "kitchen":
      if (!awake) return 0;
      if (h === r.wake + 1) return 18;
      if (h === 12) return 20;
      if (h === 18) return 22;
      if (h === 11 || h === 17) return 9;
      return 2;
    case "living_room":
      if (!awake) return 0;
      if (h >= 9 && h <= 11) return 24;
      if (h >= 13 && h <= 16) return 20;
      if (h >= 19 && h < r.sleep - 1) return 26;
      return 7;
  }
}

/** One day of minutes with movement, per room. Hours past `hoursAvailable` are null. */
export function generateDay(
  rng: Rng,
  rooms: { id: string; kind: RoomKind }[],
  routine: Routine,
  dayFactor: number,
  hoursAvailable: number,
  lastHourFraction: number,
): Record<string, HourRow> {
  const out: Record<string, HourRow> = {};
  for (const room of rooms) {
    const row: HourRow = [];
    for (let h = 0; h < 24; h++) {
      if (h >= hoursAvailable) {
        row.push(null);
        continue;
      }
      let v = expectedMinutes(room.kind, h, routine) * routine.activity * dayFactor * between(rng, 0.7, 1.3);
      if (v >= 2) v += between(rng, -1, 1.5);
      if (h === hoursAvailable - 1) v *= lastHourFraction;
      row.push(Math.max(0, Math.min(60, Math.round(v))));
    }
    out[room.id] = row;
  }
  return out;
}

// --------------------------------------------------------------- incidents

export type Plan =
  | "ok" // "I'm OK" + movement -> closed as not a fall
  | "ok_unclear_first" // unclear, asked again, then OK
  | "fell_ok_up" // "I fell, but I'm OK" + "Yes" + movement -> family only
  | "ok_no_movement" // OK twice but no movement -> family only + flag
  | "no_answer" // silence -> escalated
  | "help" // "Help" -> escalated
  | "cant_get_up" // "I fell" + "No" -> escalated
  | "help_nobody"; // "Help" -> escalated, no call connects

export interface IncidentMetrics {
  fall_to_question_s: number;
  answer_s: number | null;
  escalation_to_call_s: number | null;
  confirmed_fall: boolean;
}

export interface IncidentRecord extends IncidentDetail {
  metrics: IncidentMetrics;
  answer: string | null;
  dev: boolean;
}

export interface BuildContext {
  id: string;
  elderId: string;
  elderName: string;
  roomName: string;
  roomKind: RoomKind;
  source: "live" | "simulated";
  peakAt: number; // epoch ms
  family: { name: string; relation: string; phone: string };
  hospital: { name: string; phone: string };
  /** Resolve escalations with a staff note (historical incidents). */
  resolveBy: string | null;
  /** Leave the incident open at this point (planted live cases). */
  openAt?: "move_check" | "escalated_calling";
  /** Force the movement-check window (minutes). */
  moveCheckMinutes?: 1 | 5;
}

export function buildIncident(rng: Rng, ctx: BuildContext, plan: Plan): IncidentRecord {
  const escalating = plan === "no_answer" || plan === "help" || plan === "cant_get_up" || plan === "help_nobody";
  const score = Number((escalating ? between(rng, 1.15, 2.4) : between(rng, 1.0, 1.75)).toFixed(2));
  const threshold = 1.0;
  const severity = score >= 1.5 * threshold ? "high_impact" : "suspected";
  const room = ctx.roomName;

  const tl: TimelineItem[] = [];
  const iso = (ms: number) => toIso(new Date(ms));
  const detectedAt = ctx.peakAt + between(rng, 1.95, 2.25) * SEC;
  const askedAt = detectedAt + between(rng, 0.15, 0.4) * SEC;
  let t = askedAt;

  tl.push({
    at: iso(detectedAt),
    kind: "detection",
    text: `Fall-like movement in the ${room}: ${score.toFixed(2)} m/s (${severity === "high_impact" ? "high impact" : "suspected"})`,
    data: { score_mps: score, severity },
  });
  tl.push({ at: iso(askedAt), kind: "question", text: PHONE.ask });

  // `as` keeps the declared types wide: several of these are set inside closures.
  let answer = null as string | null;
  let answerS = null as number | null;
  let confirmed = false;
  let state = "closed" as IncidentState;
  let outcome = "closed_ok" as Outcome;
  let deadline = null as number | null;
  const flags: string[] = [];
  const calls: CallRow[] = [];
  let escalatedAt = null as number | null;
  let firstConnect = null as number | null;

  const say = (cls: AnswerClass, delayS: number) => {
    t += delayS * SEC;
    const phrase = pick(rng, ANSWERS[cls]);
    tl.push({ at: iso(t), kind: "answer", text: phrase, data: { class: cls, confidence: Number(between(rng, 0.78, 0.97).toFixed(2)) } });
    if (answer === null && cls !== "unclear") {
      answer = phrase;
      answerS = (t - askedAt) / SEC;
    }
  };
  const decide = (text: string, delayS = 0.4) => {
    t += delayS * SEC;
    tl.push({ at: iso(t), kind: "decision", text });
  };
  const phone = (text: string, delayS = 0.3) => {
    t += delayS * SEC;
    tl.push({ at: iso(t), kind: "question", text });
  };
  const note = (text: string, delayS = 0) => {
    t += delayS * SEC;
    tl.push({ at: iso(t), kind: "state", text });
  };
  const call = (
    contact: { name: string; relation: string; phone: string; role: "family" | "hospital" },
    purpose: "escalation" | "family_only",
    results: CallStatus[],
    startAt: number,
  ) => {
    let at = startAt;
    results.forEach((status, i) => {
      at += (i === 0 ? between(rng, 5, 9) : between(rng, 25, 40)) * SEC;
      const label = status === "completed" ? "connected" : status === "ringing" ? "ringing" : status.replace("-", " ");
      tl.push({
        at: iso(at),
        kind: "call",
        text: `${contact.name} (${contact.phone}): ${label}, attempt ${i + 1}`,
        data: { role: contact.role, status, attempt: i + 1 },
      });
      if (status === "completed" && (firstConnect === null || at < firstConnect)) firstConnect = at;
    });
    calls.push({
      role: contact.role,
      name: contact.role === "hospital" ? contact.name : `${contact.name} (${contact.relation})`,
      phone: contact.phone,
      purpose,
      attempts: results.length,
      status: results[results.length - 1],
    });
    return at;
  };
  const familyContact = { ...ctx.family, role: "family" as const };
  const hospitalContact = { name: ctx.hospital.name, relation: "Hospital", phone: ctx.hospital.phone, role: "hospital" as const };

  const escalate = (reason: string, callPlan: "normal" | "nobody" | "calling") => {
    decide(`Escalated: ${reason}.`);
    escalatedAt = t;
    phone(PHONE.escalate);
    const start = t;
    let hospitalRes: CallStatus[];
    let familyRes: CallStatus[];
    if (callPlan === "nobody") {
      hospitalRes = ["failed", "failed", "failed"];
      familyRes = ["no-answer", "no-answer", "no-answer"];
    } else if (callPlan === "calling") {
      hospitalRes = ["completed"];
      familyRes = ["no-answer", "no-answer", "ringing"];
    } else {
      hospitalRes = ["completed"];
      familyRes = chance(rng, 0.7) ? ["completed"] : ["no-answer", "completed"];
    }
    const endH = call(hospitalContact, "escalation", hospitalRes, start);
    const endF = call(familyContact, "escalation", familyRes, start + 0.5 * SEC);
    t = Math.max(endH, endF);
    tl.sort((a, b) => a.at.localeCompare(b.at));
    if (callPlan === "nobody") {
      decide("Nobody reached after 3 attempts per number. The phone is sounding its alarm.", 1);
      phone(PHONE.nobody);
      flags.push("nobody_reached");
    }
    state = "escalated";
    outcome = "escalated";
  };

  const moveCheckWindow = ctx.moveCheckMinutes ?? (chance(rng, 0.7) ? 5 : 1);

  switch (plan) {
    case "ok":
    case "ok_unclear_first": {
      if (plan === "ok_unclear_first") {
        say("unclear", between(rng, 4, 9));
        decide("Unclear answer. Asking again at 30 s.");
        t = askedAt + 30 * SEC;
        tl.push({ at: iso(t), kind: "question", text: PHONE.reask });
      }
      say("ok", between(rng, 3, 10));
      decide(
        moveCheckWindow === 5
          ? "Classified as OK. There was movement since the fall, so the radar must see movement within 5 min."
          : "Classified as OK. No movement since the fall, so the radar must see movement within 1 min.",
      );
      phone(PHONE.moveCheck);
      if (ctx.openAt === "move_check") {
        state = "move_check";
        outcome = "open";
        deadline = t + moveCheckWindow * MIN;
        break;
      }
      note(`Movement seen in the ${room}. Closed as not a fall.`, between(rng, 15, moveCheckWindow * 50));
      phone(PHONE.closed);
      state = "closed";
      outcome = "closed_ok";
      break;
    }
    case "fell_ok_up": {
      say("fell_ok", between(rng, 4, 10));
      decide("Classified as 'fell but OK'. Asking whether they can get up.");
      phone(PHONE.getUp);
      say("yes", between(rng, 3, 8));
      decide("Classified as yes. The radar must see movement within 1 min.");
      phone(PHONE.moveCheck);
      note(`Movement seen in the ${room}. Calling the family only.`, between(rng, 10, 45));
      phone(PHONE.family);
      t = call(familyContact, "family_only", ["completed"], t);
      note("Closed: they fell but got up by themselves. Family informed; hospital not called.", 30);
      confirmed = true;
      state = "closed";
      outcome = "family_only";
      break;
    }
    case "ok_no_movement": {
      say("ok", between(rng, 3, 9));
      decide("Classified as OK. No movement since the fall, so the radar must see movement within 1 min.");
      phone(PHONE.moveCheck);
      note("No movement within 1 min. Asking again.", 60);
      phone(PHONE.ask);
      say("ok", between(rng, 4, 9));
      decide("Classified as OK. Second movement check (1 min).");
      note("No movement again. Calling the family only and flagging the incident.", 60);
      phone(PHONE.family);
      t = call(familyContact, "family_only", ["completed"], t);
      note("Closed with a flag: they said OK but the radar saw no movement.", 30);
      flags.push("ok_without_movement");
      state = "closed";
      outcome = "family_only";
      break;
    }
    case "no_answer": {
      t = askedAt + 30 * SEC;
      tl.push({ at: iso(t), kind: "question", text: PHONE.reask });
      t = askedAt + 60 * SEC;
      escalate("they did not answer for 60 seconds", ctx.openAt === "escalated_calling" ? "calling" : "normal");
      break;
    }
    case "help": {
      say("help", between(rng, 3, 8));
      escalate("they asked for help", "normal");
      break;
    }
    case "help_nobody": {
      say("help", between(rng, 3, 8));
      escalate("they asked for help", "nobody");
      break;
    }
    case "cant_get_up": {
      say("fell_ok", between(rng, 4, 9));
      decide("Classified as 'fell but OK'. Asking whether they can get up.");
      phone(PHONE.getUp);
      say("no", between(rng, 3, 8));
      confirmed = true;
      escalate("they said they cannot get up", "normal");
      break;
    }
  }

  let resolution: Resolution | null = null;
  let resolutionNote: string | null = null;
  let resolvedBy: string | null = null;
  if (state === "escalated" && ctx.resolveBy && !ctx.openAt) {
    const r = rng();
    resolution =
      plan === "cant_get_up"
        ? "real_fall"
        : plan === "help"
          ? r < 0.6
            ? "real_fall"
            : r < 0.85
              ? "not_a_fall"
              : "unknown"
          : r < 0.4
            ? "real_fall"
            : r < 0.85
              ? "not_a_fall"
              : "unknown";
    resolutionNote = pick(rng, RESOLUTION_NOTES[resolution]);
    resolvedBy = ctx.resolveBy;
    t += between(rng, 20, 120) * MIN;
    tl.push({ at: iso(t), kind: "resolve", text: `Resolved as ${RESOLUTION_LABEL[resolution]} by ${resolvedBy}: ${resolutionNote}` });
    state = "resolved";
  }

  tl.sort((a, b) => a.at.localeCompare(b.at));

  const record: IncidentRecord = {
    id: ctx.id,
    elder_id: ctx.elderId,
    elder_name: ctx.elderName,
    room: ctx.roomName,
    room_kind: ctx.roomKind,
    source: ctx.source,
    state,
    outcome,
    resolution,
    resolution_note: resolutionNote,
    resolved_by: resolvedBy,
    flags,
    opened_at: iso(detectedAt),
    deadline_at: deadline === null ? null : iso(deadline),
    detection: { peak_at: iso(ctx.peakAt), score_mps: score, threshold_mps: threshold, severity },
    timeline: tl,
    calls,
    agent: null,
    metrics: {
      fall_to_question_s: Number(((askedAt - ctx.peakAt) / SEC).toFixed(2)),
      answer_s: answerS === null ? null : Number(answerS.toFixed(1)),
      escalation_to_call_s:
        escalatedAt !== null && firstConnect !== null ? Number(((firstConnect - escalatedAt) / SEC).toFixed(1)) : null,
      confirmed_fall: confirmed,
    },
    answer,
    dev: false,
  };
  return record;
}

/** "Hospital line: connected; Lin Hui-wen (Daughter): no answer x2, ringing" */
export function summarizeCalls(calls: CallRow[]): string {
  return calls
    .map((c) => {
      const status = c.status === "completed" ? "connected" : c.status.replace("-", " ");
      return `${c.name}: ${status}${c.attempts > 1 ? ` (attempt ${c.attempts})` : ""}`;
    })
    .join("; ");
}
