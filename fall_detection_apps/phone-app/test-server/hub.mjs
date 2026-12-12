// A small stand-in for the real hub: one incident at a time, following the flow
// in docs/REQUIREMENTS.md §5. It decides what the phone says and asks, and it
// "calls" people by writing to the timeline (no Twilio).
//
//   asking      -- "help" / timeout ---------------> escalated
//   asking      -- "I fell but I'm OK" ------------> get_up
//   asking      -- "I'm OK" -----------------------> move_check
//   get_up      -- "yes" --------------------------> move_check
//   get_up      -- "no" / "help" / timeout --------> escalated
//   move_check  -- radar movement -----------------> closed
//   move_check  -- no movement --------------------> asking (twice, then family-only call)

import { classify } from "./understand.mjs";
import { LABEL, SAY } from "./messages.mjs";

export const TIMER_PRESETS = {
  real: { askTimeout: 60, askReminder: 30, getUpTimeout: 60, moveCheckStill: 60, moveCheckMoved: 300, callConnect: 6, callRetry: 5, clearAfter: 6 },
  fast: { askTimeout: 30, askReminder: 15, getUpTimeout: 30, moveCheckStill: 15, moveCheckMoved: 30, callConnect: 3, callRetry: 2, clearAfter: 5 },
};

const OPEN = new Set(["asking", "get_up", "move_check", "escalated"]);
const ASKING = new Set(["asking", "get_up"]);

const DEFAULT_CONTACTS = {
  hospital: { name: "Hospital line", phone: "+886 900 000 199" },
  family: { name: "Lin Hui-wen (daughter)", phone: "+886 900 000 101" },
};

const iso = (ms) => new Date(ms).toISOString();
const fmt = (s) => (s >= 120 && s % 60 === 0 ? `${s / 60} min` : `${Math.round(s * 10) / 10} s`);

export class Hub {
  /**
   * @param {object} opts
   * @param {"real"|"fast"} [opts.speed]
   * @param {number} [opts.scale] multiplies every timer (the self-test uses a small value)
   * @param {(event: string, data: object) => void} opts.toPhone sends one event to every connected phone
   * @param {() => void} [opts.onChange] called after every change, for the test page
   */
  constructor(opts) {
    this.scale = opts.scale ?? 1;
    this.speed = opts.speed ?? "real";
    this.sendToPhone = opts.toPhone;
    this.onChange = opts.onChange ?? (() => {});
    this.contacts = DEFAULT_CONTACTS;
    this.callMode = "answer"; // or "nobody"
    this.radarOffline = false;
    this.incident = null;
    this.seq = 0;
    this.promptSeq = 0;
    this.timers = new Set();
    this.phoneLog = [];
    this.lastHeartbeat = null;
    this.lastAnswer = null;
    this.lastMovementAt = null;
    this.phonesConnected = 0;
  }

  /** Timer lengths in seconds, after scaling. */
  get t() {
    const base = TIMER_PRESETS[this.speed];
    return Object.fromEntries(Object.entries(base).map(([k, v]) => [k, v * this.scale]));
  }

  // ------------------------------------------------------------------ inputs

  /** The radar reports a fall. */
  fall() {
    const inc = this.incident;
    if (inc && OPEN.has(inc.state)) {
      this.log("detection", "Another fall was detected; it joins the open incident (HUB-3)");
      return this.changed();
    }
    this.clearTimers();
    this.seq += 1;
    const now = Date.now();
    this.incident = {
      id: `inc-${String(this.seq).padStart(4, "0")}`,
      state: "asking",
      outcome: "open",
      flags: [],
      fallAt: iso(now - 2000),
      openedAt: iso(now),
      deadlineAt: null,
      path: "ok",
      moveCheckFailures: 0,
      movedSinceFall: false,
      prompt: null,
      helpConnectedSaid: false,
      timeline: [],
      calls: [],
    };
    this.log("detection", "Fall detected in the bedroom (simulated radar)");
    this.enterAsking(SAY.askFirst);
    this.changed();
  }

  /** The radar sees movement. */
  movement() {
    this.lastMovementAt = iso(Date.now());
    const inc = this.incident;
    if (inc && OPEN.has(inc.state)) {
      inc.movedSinceFall = true;
      this.log("radar", "Radar sees movement");
      if (inc.state === "move_check") this.close();
    }
    this.changed();
  }

  setRadarOffline(offline) {
    this.radarOffline = !!offline;
    const inc = this.incident;
    if (inc) this.log("radar", offline ? "Radar went offline" : "Radar is back online");
    if (offline && inc && ["asking", "get_up", "move_check"].includes(inc.state)) {
      this.escalate("The radar went offline during the check (ESC-6)");
    }
    this.changed();
  }

  setSpeed(speed) {
    if (TIMER_PRESETS[speed]) this.speed = speed;
    this.changed();
  }

  setCallMode(mode) {
    if (mode === "answer" || mode === "nobody") this.callMode = mode;
    this.changed();
  }

  heartbeat(source) {
    this.lastHeartbeat = { at: iso(Date.now()), source };
    this.changed();
  }

  /**
   * The phone's answer (API.md §3.2). Returns the HTTP status and body.
   * @returns {{status: number, body: object}}
   */
  answer({ incidentId, promptId, text, confidence, source }) {
    const inc = this.incident;
    if (!inc || inc.id !== incidentId) return { status: 404, body: error("not_found", "No such open incident.") };
    if (!inc.prompt || promptId !== inc.prompt.prompt_id || !ASKING.has(inc.state)) {
      return { status: 409, body: error("stale_prompt", "That question is no longer current.") };
    }
    const said = String(text ?? "").trim();
    const cls = classify(said, inc.state);
    this.lastAnswer = { at: iso(Date.now()), text: said, confidence: confidence ?? null, source: source ?? null, class: cls };
    this.log("answer", said ? `"${said}"` : "(nothing heard)", { class: cls, confidence: confidence ?? null, source: source ?? null });

    if (inc.state === "asking") {
      if (cls === "help") this.escalate("They asked for help");
      else if (cls === "fell_ok") this.enterGetUp();
      else if (cls === "ok") this.enterMoveCheck();
      else if (said) this.prompt(SAY.askSorry, this.secondsToNextTimer());
    } else if (inc.state === "get_up") {
      if (cls === "help") this.escalate("They asked for help");
      else if (cls === "no") this.escalate("They can't get up");
      else if (cls === "yes") this.enterMoveCheck();
      else if (said) this.prompt(SAY.getUpSorry, this.secondsToNextTimer());
    }
    this.changed();
    return { status: 200, body: { class: cls, next_state: inc.state } };
  }

  /** Staff close the incident (the dashboard's Resolve button). */
  resolve() {
    const inc = this.incident;
    if (!inc || !OPEN.has(inc.state)) return this.changed();
    this.clearTimers();
    inc.state = "resolved";
    inc.deadlineAt = null;
    inc.prompt = null;
    this.log("resolve", "Resolved by staff on the test page");
    this.toPhone("clear", { incident_id: inc.id });
    this.changed();
  }

  reset() {
    this.clearTimers();
    const inc = this.incident;
    this.incident = null;
    this.lastAnswer = null;
    this.toPhone("clear", { incident_id: inc?.id ?? null });
    this.changed();
  }

  // ------------------------------------------------------------------ states

  enterAsking(sentence) {
    const inc = this.incident;
    const t = this.t;
    this.clearTimers();
    const start = Date.now();
    inc.state = "asking";
    inc.deadlineAt = iso(start + t.askTimeout * 1000);
    inc.nextTimerAt = start + t.askReminder * 1000;
    this.sendState();
    this.prompt(sentence, t.askReminder);
    this.after(t.askReminder, () => {
      if (this.incident !== inc || inc.state !== "asking") return;
      inc.nextTimerAt = start + t.askTimeout * 1000;
      this.log("decision", "No clear answer yet: asking again");
      this.prompt(SAY.askReminder, t.askTimeout - t.askReminder);
      this.changed();
    });
    this.after(t.askTimeout, () => {
      if (this.incident !== inc || inc.state !== "asking") return;
      this.escalate(`No clear answer within ${fmt(t.askTimeout)}`);
      this.changed();
    });
  }

  enterGetUp() {
    const inc = this.incident;
    const t = this.t;
    this.clearTimers();
    inc.state = "get_up";
    inc.path = "fell_ok";
    inc.deadlineAt = iso(Date.now() + t.getUpTimeout * 1000);
    inc.nextTimerAt = Date.now() + t.getUpTimeout * 1000;
    this.log("decision", "They fell but say they are OK: asking whether they can get up");
    this.sendState();
    this.prompt(SAY.getUp, t.getUpTimeout);
    this.after(t.getUpTimeout, () => {
      if (this.incident !== inc || inc.state !== "get_up") return;
      this.escalate("No answer to \"Can you get up?\"");
      this.changed();
    });
  }

  enterMoveCheck() {
    const inc = this.incident;
    const t = this.t;
    this.clearTimers();
    const windowS = inc.movedSinceFall ? t.moveCheckMoved : t.moveCheckStill;
    inc.state = "move_check";
    inc.prompt = null;
    inc.deadlineAt = iso(Date.now() + windowS * 1000);
    const why = inc.path === "fell_ok" ? "They say they can get up" : "They say they are OK";
    const seen = inc.movedSinceFall ? "the radar saw movement since the fall" : "the radar has seen no movement since the fall";
    this.log("decision", `${why}: waiting up to ${fmt(windowS)} for movement (${seen})`);
    this.sendState();
    this.say(SAY.moveCheck);
    this.after(windowS, () => {
      if (this.incident !== inc || inc.state !== "move_check") return;
      inc.moveCheckFailures += 1;
      if (inc.moveCheckFailures >= 2) {
        this.familyOnly("No movement after two \"I'm OK\" answers", "ok_without_movement");
      } else {
        this.log("decision", "No movement seen: asking again");
        this.enterAsking(SAY.askAfterNoMovement);
      }
      this.changed();
    });
  }

  close() {
    const inc = this.incident;
    this.clearTimers();
    inc.state = "closed";
    inc.deadlineAt = null;
    inc.prompt = null;
    if (inc.path === "fell_ok") {
      inc.outcome = "family_only";
      this.log("decision", "Movement seen after \"I can get up\": closed, and the family is told (family only)");
      this.sendState();
      this.say(SAY.closedUp);
      this.call(["family"], "family_only");
    } else {
      inc.outcome = "closed_ok";
      this.log("decision", "Movement seen after \"I'm OK\": closed as not a fall");
      this.sendState();
      this.say(SAY.closedOk);
    }
    this.after(this.t.clearAfter, () => {
      if (this.incident === inc) this.toPhone("clear", { incident_id: inc.id });
      this.changed();
    });
  }

  familyOnly(reason, flag) {
    const inc = this.incident;
    this.clearTimers();
    inc.state = "closed";
    inc.outcome = "family_only";
    inc.deadlineAt = null;
    inc.prompt = null;
    if (flag && !inc.flags.includes(flag)) inc.flags.push(flag);
    this.log("decision", `${reason}: calling the family only`);
    this.toPhone("state", { incident_id: inc.id, state: inc.state, label: LABEL.family_only });
    this.say(SAY.familyCheck);
    this.call(["family"], "family_only");
    this.after(this.t.clearAfter * 2, () => {
      if (this.incident === inc) this.toPhone("clear", { incident_id: inc.id });
      this.changed();
    });
  }

  escalate(reason) {
    const inc = this.incident;
    this.clearTimers();
    inc.state = "escalated";
    inc.outcome = "escalated";
    inc.deadlineAt = null;
    inc.prompt = null;
    this.log("decision", `Escalated: ${reason}`);
    this.sendState();
    this.say(SAY.escalate);
    this.call(["hospital", "family"], "escalation");
  }

  // ------------------------------------------------------------------ simulated calls

  call(roles, purpose) {
    const inc = this.incident;
    for (const role of roles) {
      const c = this.contacts[role];
      const callRow = { role, name: c.name, phone: c.phone, purpose, attempts: 0, status: "queued" };
      inc.calls.push(callRow);
      this.attempt(inc, callRow, 1);
    }
  }

  attempt(inc, callRow, n) {
    const t = this.t;
    callRow.attempts = n;
    callRow.status = "ringing";
    this.log("call", `${callRow.name}: ringing (attempt ${n}, simulated)`, { role: callRow.role, purpose: callRow.purpose });
    this.after(t.callConnect, () => {
      if (this.incident !== inc) return;
      if (this.callMode === "answer") {
        callRow.status = "completed";
        this.log("call", `${callRow.name}: connected (attempt ${n})`, { role: callRow.role, status: "completed" });
        if (callRow.purpose === "escalation" && inc.state === "escalated" && !inc.helpConnectedSaid) {
          inc.helpConnectedSaid = true;
          this.say(SAY.helpConnected);
        }
      } else {
        callRow.status = "no-answer";
        this.log("call", `${callRow.name}: no answer (attempt ${n})`, { role: callRow.role, status: "no-answer" });
        if (n < 3) this.after(t.callRetry, () => this.incident === inc && this.attempt(inc, callRow, n + 1));
        else this.checkNobodyReached(inc);
      }
      this.changed();
    });
  }

  checkNobodyReached(inc) {
    const escalation = inc.calls.filter((c) => c.purpose === "escalation");
    const finished = escalation.every((c) => c.status === "no-answer" && c.attempts >= 3);
    if (inc.state === "escalated" && escalation.length && finished && !inc.flags.includes("nobody_reached")) {
      inc.flags.push("nobody_reached");
      this.log("decision", "Nobody was reached: the phone sounds the alarm (ESC-4)");
      this.toPhone("alarm", { incident_id: inc.id, reason: "nobody_reached" });
    }
  }

  // ------------------------------------------------------------------ phone output

  prompt(sentence, listenSeconds) {
    const inc = this.incident;
    this.promptSeq += 1;
    inc.prompt = {
      incident_id: inc.id,
      prompt_id: `p-${this.promptSeq}`,
      state: inc.state,
      say: sentence,
      listen_s: Math.max(1, Math.round(listenSeconds)),
      deadline_at: inc.deadlineAt,
    };
    this.log("question", sentence);
    this.toPhone("prompt", inc.prompt);
  }

  say(sentence) {
    const inc = this.incident;
    this.log("say", sentence);
    this.toPhone("say", { incident_id: inc.id, say: sentence });
  }

  sendState() {
    const inc = this.incident;
    this.toPhone("state", { incident_id: inc.id, state: inc.state, label: LABEL[inc.state] ?? inc.state });
  }

  toPhone(event, data) {
    this.phoneLog.push({ at: iso(Date.now()), event, data });
    if (this.phoneLog.length > 60) this.phoneLog.splice(0, this.phoneLog.length - 60);
    this.sendToPhone(event, data);
  }

  /** What a phone that (re)connects needs to catch up on (API.md §3.1). */
  catchUp() {
    const inc = this.incident;
    if (!inc || !OPEN.has(inc.state)) return [];
    const events = [["state", { incident_id: inc.id, state: inc.state, label: LABEL[inc.state] ?? inc.state }]];
    if (inc.prompt && ASKING.has(inc.state)) events.push(["prompt", inc.prompt]);
    if (inc.flags.includes("nobody_reached")) events.push(["alarm", { incident_id: inc.id, reason: "nobody_reached" }]);
    return events;
  }

  // ------------------------------------------------------------------ helpers

  secondsToNextTimer() {
    const inc = this.incident;
    return Math.max(1, ((inc?.nextTimerAt ?? Date.now()) - Date.now()) / 1000);
  }

  log(kind, text, data) {
    const inc = this.incident;
    if (!inc) return;
    inc.timeline.push({ at: iso(Date.now()), kind, text, ...(data ? { data } : {}) });
  }

  after(seconds, fn) {
    const handle = setTimeout(() => {
      this.timers.delete(handle);
      fn();
    }, Math.max(0, seconds * 1000));
    this.timers.add(handle);
    return handle;
  }

  clearTimers() {
    for (const h of this.timers) clearTimeout(h);
    this.timers.clear();
  }

  changed() {
    this.onChange();
  }

  snapshot() {
    return {
      now: iso(Date.now()),
      speed: this.speed,
      timers: this.t,
      call_mode: this.callMode,
      radar_offline: this.radarOffline,
      last_movement_at: this.lastMovementAt,
      phone: { connected: this.phonesConnected, last_heartbeat: this.lastHeartbeat, last_answer: this.lastAnswer },
      incident: this.incident,
      phone_log: this.phoneLog.slice(-30),
    };
  }
}

function error(code, message) {
  return { error: { code, message } };
}
