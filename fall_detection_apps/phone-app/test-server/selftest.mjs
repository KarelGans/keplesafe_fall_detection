// Automated check of the test server: a fake phone runs every flow from
// docs/REQUIREMENTS.md §5 against it, with the timers shortened 20x.
//
//   npm run test:server

import assert from "node:assert/strict";
import { classify } from "./understand.mjs";
import { SAY } from "./messages.mjs";
import { startServer } from "./server.mjs";

const TOKEN = "selftest-token";

class FakePhone {
  constructor(base, token) {
    this.base = base;
    this.token = token;
    this.queue = [];
    this.waiters = [];
  }

  async connect() {
    this.ctrl = new AbortController();
    const res = await fetch(`${this.base}/api/v1/phone/stream`, {
      headers: { Authorization: `Bearer ${this.token}` },
      signal: this.ctrl.signal,
    });
    this.status = res.status;
    if (res.status !== 200) return this;
    this.pump(res.body.getReader());
    return this;
  }

  async pump(reader) {
    const decoder = new TextDecoder();
    let buf = "";
    try {
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        let i;
        while ((i = buf.indexOf("\n\n")) >= 0) {
          const frame = buf.slice(0, i);
          buf = buf.slice(i + 2);
          let event = "message";
          let data = "";
          for (const line of frame.split("\n")) {
            if (line.startsWith("event:")) event = line.slice(6).trim();
            else if (line.startsWith("data:")) data += line.slice(5).trim();
          }
          if (!data || event === "ping") continue;
          this.queue.push({ event, data: JSON.parse(data) });
          this.flush();
        }
      }
    } catch {
      /* closed */
    }
  }

  /** Waits for the next event that matches. */
  next(event, test = () => true, timeoutMs = 4000) {
    return new Promise((resolve, reject) => {
      const w = { match: (m) => m.event === event && test(m.data), resolve };
      w.timer = setTimeout(() => {
        this.waiters = this.waiters.filter((x) => x !== w);
        reject(new Error(`timed out waiting for "${event}" (queue: ${this.queue.map((m) => m.event).join(", ") || "empty"})`));
      }, timeoutMs);
      this.waiters.push(w);
      this.flush();
    });
  }

  flush() {
    for (const w of [...this.waiters]) {
      const i = this.queue.findIndex(w.match);
      if (i < 0) continue;
      const [m] = this.queue.splice(i, 1);
      clearTimeout(w.timer);
      this.waiters = this.waiters.filter((x) => x !== w);
      w.resolve(m.data);
    }
  }

  drain() {
    this.queue = [];
  }

  async answer(prompt, text) {
    const res = await fetch(`${this.base}/api/v1/incidents/${prompt.incident_id}/answer`, {
      method: "POST",
      headers: { Authorization: `Bearer ${this.token}`, "Content-Type": "application/json" },
      body: JSON.stringify({ prompt_id: prompt.prompt_id, text, confidence: 0.9, alternatives: [], source: "app" }),
    });
    return { status: res.status, body: await res.json() };
  }

  close() {
    this.ctrl?.abort();
  }
}

// ---------------------------------------------------------------- run

const srv = await startServer({ port: 0, host: "127.0.0.1", token: TOKEN, speed: "fast", scale: 0.05, quiet: true });
const base = `http://127.0.0.1:${srv.port}`;
const sim = (action, body = {}) =>
  fetch(`${base}/sim/${action}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).then((r) => r.json());

const phone = await new FakePhone(base, TOKEN).connect();
const results = [];

async function scenario(name, fn) {
  await sim("reset");
  await sim("settings", { call_mode: "answer", radar_offline: false });
  await new Promise((r) => setTimeout(r, 30));
  phone.drain();
  try {
    await fn();
    results.push([name, "ok"]);
    console.log(`  ✓ ${name}`);
  } catch (err) {
    results.push([name, err]);
    console.log(`  ✗ ${name}\n      ${err.message}`);
  }
}

console.log("\nAnswer parser");
const phrases = [
  ["I'm OK", "asking", "ok"],
  ["I'm fine, thank you", "asking", "ok"],
  ["I didn't fall", "asking", "ok"],
  ["I don't need help, I'm fine", "asking", "ok"],
  ["help", "asking", "help"],
  ["help me please", "asking", "help"],
  ["I'm not OK", "asking", "help"],
  ["I can't get up", "asking", "help"],
  ["my hip hurts", "asking", "help"],
  ["call an ambulance", "asking", "help"],
  ["I fell but I'm OK", "asking", "fell_ok"],
  ["I fell", "asking", "unclear"],
  ["banana", "asking", "unclear"],
  ["", "asking", "unclear"],
  ["yes", "get_up", "yes"],
  ["yes I can", "get_up", "yes"],
  ["no", "get_up", "no"],
  ["I can't", "get_up", "no"],
  ["no, help me", "get_up", "help"],
  ["maybe", "get_up", "unclear"],
];
let parserOk = true;
for (const [text, state, expected] of phrases) {
  const got = classify(text, state);
  if (got !== expected) {
    parserOk = false;
    console.log(`  ✗ "${text}" while ${state}: expected ${expected}, got ${got}`);
  }
}
results.push(["Answer parser", parserOk ? "ok" : new Error("see above")]);
if (parserOk) console.log(`  ✓ ${phrases.length} phrases classified as expected`);

console.log("\nFlows");

await scenario("\"I'm OK\" + movement → closed as not a fall", async () => {
  await sim("fall");
  await phone.next("state", (d) => d.state === "asking");
  const p = await phone.next("prompt");
  assert.equal(p.say, SAY.askFirst);
  const r = await phone.answer(p, "I'm OK");
  assert.deepEqual(r.body, { class: "ok", next_state: "move_check" });
  await phone.next("state", (d) => d.state === "move_check");
  await phone.next("say", (d) => d.say === SAY.moveCheck);
  await sim("movement");
  await phone.next("say", (d) => d.say === SAY.closedOk);
  await phone.next("clear");
  const s = await sim("reset");
  assert.equal(s.incident, null);
});

await scenario("\"Help\" → escalated at once, calls connect", async () => {
  await sim("fall");
  const p = await phone.next("prompt");
  const r = await phone.answer(p, "help me");
  assert.deepEqual(r.body, { class: "help", next_state: "escalated" });
  await phone.next("state", (d) => d.state === "escalated");
  await phone.next("say", (d) => d.say === SAY.escalate);
  await phone.next("say", (d) => d.say === SAY.helpConnected);
  const s = await fetch(`${base}/sim/state`).then((x) => x.json());
  assert.equal(s.incident.outcome, "escalated");
  assert.deepEqual(s.incident.calls.map((c) => [c.role, c.status]), [["hospital", "completed"], ["family", "completed"]]);
  await sim("resolve");
  await phone.next("clear");
});

await scenario("Silence → asked again → escalated when time runs out", async () => {
  await sim("fall");
  const first = await phone.next("prompt");
  const again = await phone.next("prompt", (d) => d.prompt_id !== first.prompt_id);
  assert.equal(again.say, SAY.askReminder);
  await phone.next("state", (d) => d.state === "escalated");
  const s = await fetch(`${base}/sim/state`).then((x) => x.json());
  assert.ok(s.incident.timeline.some((e) => e.kind === "decision" && e.text.startsWith("Escalated: No clear answer")));
});

await scenario("\"I fell but I'm OK\" → \"Can you get up?\" → yes + movement → family only", async () => {
  await sim("fall");
  const p = await phone.next("prompt");
  const r = await phone.answer(p, "I fell but I'm OK");
  assert.deepEqual(r.body, { class: "fell_ok", next_state: "get_up" });
  const q = await phone.next("prompt", (d) => d.say === SAY.getUp);
  const r2 = await phone.answer(q, "yes I can");
  assert.deepEqual(r2.body, { class: "yes", next_state: "move_check" });
  await sim("movement");
  await phone.next("say", (d) => d.say === SAY.closedUp);
  const s = await fetch(`${base}/sim/state`).then((x) => x.json());
  assert.equal(s.incident.outcome, "family_only");
  assert.equal(s.incident.calls[0].role, "family");
});

await scenario("\"Can you get up?\" → no → escalated", async () => {
  await sim("fall");
  const p = await phone.next("prompt");
  await phone.answer(p, "I fell but I'm OK");
  const q = await phone.next("prompt", (d) => d.say === SAY.getUp);
  const r = await phone.answer(q, "no");
  assert.deepEqual(r.body, { class: "no", next_state: "escalated" });
});

await scenario("\"I'm OK\" while still → asked again → twice → family only, flagged", async () => {
  await sim("fall");
  const p = await phone.next("prompt");
  await phone.answer(p, "I'm fine");
  const again = await phone.next("prompt", (d) => d.say === SAY.askAfterNoMovement);
  const r = await phone.answer(again, "I'm OK");
  assert.equal(r.body.next_state, "move_check");
  await phone.next("say", (d) => d.say === SAY.familyCheck);
  const s = await fetch(`${base}/sim/state`).then((x) => x.json());
  assert.equal(s.incident.outcome, "family_only");
  assert.deepEqual(s.incident.flags, ["ok_without_movement"]);
});

await scenario("Unclear answer → asked again in other words", async () => {
  await sim("fall");
  const p = await phone.next("prompt");
  const r = await phone.answer(p, "banana");
  assert.deepEqual(r.body, { class: "unclear", next_state: "asking" });
  await phone.next("prompt", (d) => d.say === SAY.askSorry);
});

await scenario("Nobody answers the calls → the phone sounds the alarm", async () => {
  await sim("settings", { call_mode: "nobody" });
  await sim("fall");
  const p = await phone.next("prompt");
  await phone.answer(p, "help");
  const a = await phone.next("alarm");
  assert.equal(a.reason, "nobody_reached");
  const s = await fetch(`${base}/sim/state`).then((x) => x.json());
  assert.ok(s.incident.flags.includes("nobody_reached"));
  assert.ok(s.incident.calls.every((c) => c.attempts === 3 && c.status === "no-answer"));
});

await scenario("Radar offline while asking → escalated (ESC-6)", async () => {
  await sim("fall");
  await phone.next("prompt");
  await sim("settings", { radar_offline: true });
  await phone.next("state", (d) => d.state === "escalated");
});

await scenario("A phone that connects mid-incident catches up", async () => {
  await sim("fall");
  const p = await phone.next("prompt");
  const late = await new FakePhone(base, TOKEN).connect();
  await late.next("state", (d) => d.state === "asking");
  const caught = await late.next("prompt");
  assert.equal(caught.prompt_id, p.prompt_id);
  late.close();
});

await scenario("Wrong token → 401; an old question → 409", async () => {
  const intruder = await new FakePhone(base, "wrong").connect();
  assert.equal(intruder.status, 401);
  await sim("fall");
  const p = await phone.next("prompt");
  await phone.answer(p, "banana");
  const stale = await phone.answer(p, "I'm OK"); // p was replaced by the "Sorry" question
  assert.equal(stale.status, 409);
});

phone.close();
await srv.close();

const failed = results.filter(([, r]) => r !== "ok");
console.log(`\n${results.length - failed.length} of ${results.length} checks passed${failed.length ? "" : " ✓"}\n`);
process.exit(failed.length ? 1 : 0);
