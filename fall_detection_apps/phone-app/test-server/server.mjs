// Keplesafe phone test server.
//
// Stands in for the real server so the phone app can be tested before the hub
// exists. It serves the phone endpoints from docs/API.md §3 on the public port,
// and a control page (http://localhost:8000/) where you simulate falls,
// movement, the radar going offline and calls that nobody answers.
//
//   node test-server/server.mjs                 real timers (60 s to answer)
//   node test-server/server.mjs --fast          short timers for quick tests
//   node test-server/server.mjs --token abc     a different phone token
//
// No dependencies: Node's built-in http module only.

import { readFileSync } from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { Hub } from "./hub.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const CONTROL_PAGE = path.join(HERE, "control.html");

export const DEFAULT_TOKEN = "keplesafe-test";

/**
 * Starts the server. Resolves once it is listening.
 * @param {{port?: number, host?: string, token?: string, speed?: "real"|"fast", scale?: number, quiet?: boolean}} [options]
 */
export function startServer(options = {}) {
  const port = options.port ?? 8000;
  const host = options.host ?? "0.0.0.0";
  const token = options.token ?? DEFAULT_TOKEN;
  const quiet = options.quiet ?? false;

  const phones = new Set(); // open phone streams
  const pages = new Set(); // open control-page streams

  const hub = new Hub({
    speed: options.speed ?? "real",
    scale: options.scale ?? 1,
    toPhone: (event, data) => {
      for (const res of phones) sse(res, event, data);
      if (!quiet) console.log(`  → phone  ${event.padEnd(6)} ${summary(event, data)}`);
    },
    onChange: () => {
      const snap = snapshot();
      for (const res of pages) sse(res, "snapshot", snap);
    },
  });

  function snapshot() {
    return { ...hub.snapshot(), pairing: pairing(port, token) };
  }

  const server = http.createServer(async (req, res) => {
    try {
      await route(req, res);
    } catch (err) {
      if (!res.headersSent) json(res, 500, { error: { code: "server_error", message: String(err?.message ?? err) } });
      else res.end();
    }
  });

  async function route(req, res) {
    const url = new URL(req.url ?? "/", "http://localhost");
    cors(req, res);
    if (req.method === "OPTIONS") {
      res.writeHead(204).end();
      return;
    }

    // ---------------------------------------------------------- control page (you)
    if (req.method === "GET" && url.pathname === "/") {
      res.writeHead(200, { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" });
      res.end(readFileSync(CONTROL_PAGE));
      return;
    }
    if (req.method === "GET" && url.pathname === "/sim/state") return json(res, 200, snapshot());
    if (req.method === "GET" && url.pathname === "/sim/events") {
      openStream(req, res, pages);
      sse(res, "snapshot", snapshot());
      return;
    }
    if (req.method === "POST" && url.pathname.startsWith("/sim/")) {
      const body = await readJson(req);
      if (body === undefined) return json(res, 400, { error: { code: "invalid_body", message: "Body is not JSON." } });
      const action = url.pathname.slice("/sim/".length);
      if (action === "fall") hub.fall();
      else if (action === "movement") hub.movement();
      else if (action === "resolve") hub.resolve();
      else if (action === "reset") hub.reset();
      else if (action === "drop") {
        // Ends every phone stream, like a Wi-Fi drop: the app should reconnect by itself (APP-2).
        for (const res of [...phones]) res.end();
      }
      else if (action === "settings") {
        if (body.speed) hub.setSpeed(body.speed);
        if (body.call_mode) hub.setCallMode(body.call_mode);
        if (typeof body.radar_offline === "boolean") hub.setRadarOffline(body.radar_offline);
      } else if (action === "answer") {
        // "Pretend the phone heard ..." on the control page.
        const inc = hub.incident;
        if (!inc?.prompt) return json(res, 409, { error: { code: "no_question", message: "The phone is not being asked anything right now." } });
        const r = hub.answer({ incidentId: inc.id, promptId: inc.prompt.prompt_id, text: body.text ?? "", confidence: 1, source: "test-page" });
        return json(res, r.status, r.body);
      } else return json(res, 404, { error: { code: "not_found", message: `Unknown action ${action}.` } });
      if (!quiet) console.log(`  ← page   ${action}${Object.keys(body).length ? " " + JSON.stringify(body) : ""}`);
      return json(res, 200, snapshot());
    }

    // ---------------------------------------------------------- phone API (docs/API.md §3)
    if (url.pathname.startsWith("/api/v1/")) {
      if (!authorized(req, url, token)) {
        return json(res, 401, { error: { code: "unauthorized", message: "Wrong or missing phone token." } });
      }
      if (req.method === "GET" && url.pathname === "/api/v1/phone/stream") {
        openStream(req, res, phones, () => {
          hub.phonesConnected = phones.size;
          hub.changed();
          if (!quiet) console.log(`  phone stream ${phones.size ? "connected" : "closed"} (${phones.size} open)`);
        });
        hub.phonesConnected = phones.size;
        hub.changed();
        if (!quiet) console.log(`  phone stream connected from ${req.socket.remoteAddress} (${phones.size} open)`);
        for (const [event, data] of hub.catchUp()) sse(res, event, data);
        return;
      }
      if (req.method === "POST" && url.pathname === "/api/v1/phone/heartbeat") {
        await readJson(req);
        hub.heartbeat(req.headers["user-agent"] ?? "unknown");
        res.writeHead(204).end();
        return;
      }
      if (req.method === "POST" && url.pathname === "/api/v1/phone/push-token") {
        await readJson(req);
        res.writeHead(204).end();
        return;
      }
      const m = url.pathname.match(/^\/api\/v1\/incidents\/([^/]+)\/answer$/);
      if (req.method === "POST" && m) {
        const body = await readJson(req);
        if (!body || typeof body.prompt_id !== "string") {
          return json(res, 422, { error: { code: "invalid_body", message: "prompt_id and text are required." } });
        }
        const r = hub.answer({
          incidentId: decodeURIComponent(m[1]),
          promptId: body.prompt_id,
          text: typeof body.text === "string" ? body.text : "",
          confidence: typeof body.confidence === "number" ? body.confidence : null,
          source: body.source ?? null,
        });
        if (!quiet) console.log(`  ← phone  answer "${body.text ?? ""}" → ${r.status} ${JSON.stringify(r.body)}`);
        return json(res, r.status, r.body);
      }
    }
    json(res, 404, { error: { code: "not_found", message: `No route for ${req.method} ${url.pathname}.` } });
  }

  // A ping every 15 s keeps every stream alive (API.md §3.1).
  const pinger = setInterval(() => {
    for (const res of phones) sse(res, "ping", {});
    for (const res of pages) sse(res, "ping", {});
  }, 15_000);

  return new Promise((resolve) => {
    server.listen(port, host, () => {
      const actualPort = server.address().port;
      resolve({
        server,
        hub,
        port: actualPort,
        token,
        close: () =>
          new Promise((done) => {
            clearInterval(pinger);
            hub.clearTimers();
            for (const res of [...phones, ...pages]) res.end();
            server.close(() => done());
            server.closeAllConnections?.();
          }),
      });
    });
  });
}

// -------------------------------------------------------------- helpers

function cors(req, res) {
  res.setHeader("Access-Control-Allow-Origin", req.headers.origin ?? "*");
  res.setHeader("Vary", "Origin");
  res.setHeader("Access-Control-Allow-Methods", "GET, POST, OPTIONS");
  // react-native-sse also sends Cache-Control and X-Requested-With, so a browser asks for them too.
  res.setHeader("Access-Control-Allow-Headers", "Authorization, Content-Type, Cache-Control, Last-Event-ID, X-Requested-With, Accept");
  res.setHeader("Access-Control-Max-Age", "600");
}

function authorized(req, url, token) {
  const header = req.headers.authorization ?? "";
  const bearer = header.startsWith("Bearer ") ? header.slice(7).trim() : null;
  return bearer === token || url.searchParams.get("token") === token;
}

function openStream(req, res, set, onClose) {
  res.writeHead(200, {
    "Content-Type": "text/event-stream; charset=utf-8",
    "Cache-Control": "no-cache, no-transform",
    Connection: "keep-alive",
    "X-Accel-Buffering": "no",
  });
  res.write(": connected\n\n");
  set.add(res);
  req.on("close", () => {
    set.delete(res);
    onClose?.();
  });
}

function sse(res, event, data) {
  res.write(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`);
}

function json(res, status, body) {
  res.writeHead(status, { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" });
  res.end(JSON.stringify(body));
}

/** The parsed JSON body, {} when empty, or undefined when it is not JSON. */
function readJson(req) {
  return new Promise((resolve) => {
    let raw = "";
    req.setEncoding("utf8");
    req.on("data", (chunk) => {
      raw += chunk;
      if (raw.length > 65_536) req.destroy();
    });
    req.on("end", () => {
      if (!raw.trim()) return resolve({});
      try {
        resolve(JSON.parse(raw));
      } catch {
        resolve(undefined);
      }
    });
    req.on("error", () => resolve(undefined));
  });
}

function lanAddresses() {
  return Object.values(os.networkInterfaces())
    .flat()
    .filter((a) => a && a.family === "IPv4" && !a.internal && !a.address.startsWith("169.254."))
    .map((a) => a.address);
}

function pairing(port, token) {
  const lan = lanAddresses().map((ip) => `http://${ip}:${port}`);
  return { token, this_laptop: `http://localhost:${port}`, lan };
}

function summary(event, data) {
  if (event === "prompt") return `${data.prompt_id} "${data.say}" (listen ${data.listen_s} s)`;
  if (event === "say") return `"${data.say}"`;
  if (event === "state") return `${data.state}: ${data.label}`;
  if (event === "alarm") return data.reason;
  return "";
}

function arg(name, fallback) {
  const i = process.argv.indexOf(name);
  return i >= 0 ? process.argv[i + 1] : fallback;
}

// -------------------------------------------------------------- run from the command line

if (import.meta.url === pathToFileURL(process.argv[1] ?? "").href) {
  const port = Number(arg("--port", process.env.PORT ?? 8000));
  const token = arg("--token", process.env.PHONE_TOKEN ?? DEFAULT_TOKEN);
  const speed = process.argv.includes("--fast") ? "fast" : "real";
  const { hub } = await startServer({ port, token, speed });
  const p = pairing(port, token);
  console.log("");
  console.log("  Keplesafe phone test server");
  console.log(`  Control page (this laptop):  http://localhost:${port}/`);
  console.log(`  Server URL for the phone:    ${p.lan.length ? p.lan.join("  or  ") : "(no network address found)"}`);
  console.log(`  Server URL on this laptop:   ${p.this_laptop}`);
  console.log(`  Phone token:                 ${token}`);
  console.log(`  Timers:                      ${hub.speed} (change them on the control page)`);
  console.log("");
}
