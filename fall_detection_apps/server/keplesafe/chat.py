"""The data assistant (decided 18 Dec): staff ask questions about the elders' data on the dashboard, and a free
NVIDIA Nemotron model on OpenRouter answers them.

The model never gets the database. It gets read-only tools, and each tool is one of the dashboard's own GET
endpoints, called in-process: the assistant sees exactly the numbers the dashboard shows, and it can't change
anything. Before a tool's answer leaves the server, addresses, phone numbers, contacts, care notes and call
scripts are removed. Every answer lists the tools it used, so staff can check it against the pages.
"""
from __future__ import annotations

import json
import logging
import re
import time
import httpx

from datetime import date, timedelta

from . import clock as clk
from . import insights as ins
from .clock import iso

log = logging.getLogger("keplesafe.chat")
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
MAX_ROUNDS = 6           # model calls per question: tool rounds, then a final answer
MAX_TOOLS_PER_ROUND = 6
MAX_TOOL_CHARS = 14000   # a tool's answer, as the model sees it
MAX_HISTORY = 12         # earlier messages of the conversation sent along
MAX_QUESTION = 1000
PRIVATE_KEYS = {"address", "contacts", "message", "push_token", "file", "token", "key"}
PRIVATE_IN = {"/elders/{elder_id}": {"notes"}, "/elders/{elder_id}/visits": {"notes"}}  # care and visit notes

ID = {"elder_id": r"e-[a-z0-9-]{1,20}", "incident_id": r"inc-\d{1,8}", "date": r"\d{4}-\d{2}-\d{2}",
      "from": r"\d{4}-\d{2}-\d{2}", "to": r"\d{4}-\d{2}-\d{2}"}

ROOM = {"type": "string", "enum": ["all", "bedroom", "bathroom", "kitchen", "living_room"]}
OUTCOME = {"type": "string", "enum": ["all", "escalated", "family_only", "closed_ok", "open"]}
SOURCE = {"type": "string", "enum": ["all", "live", "simulated"]}
DAY = {"type": "string", "description": "YYYY-MM-DD"}
ELDER = {"type": "string", "description": "the elder's id, e.g. e-01 or e-s05 (from list_elders)"}

# name: (description, path, {parameter: schema}, required)
TOOLS: dict[str, tuple[str, str, dict, list[str]]] = {
    "list_elders": ("Every elder: id, name, age, live or simulated, status, last movement, detections today, next visit, "
                    "whether a visit suggestion waits for review. Start here to find an elder's id.",
                    "/elders", {}, []),
    "elder_details": ("One elder: status, rooms and whether their radars and phone are online, next visit, and the "
                      "latest visit suggestion with its reasons.", "/elders/{elder_id}", {"elder_id": ELDER}, ["elder_id"]),
    "elder_stats": ("One elder's statistics for a period: active minutes per day against the 14-day baseline, detections, "
                    "confirmed falls, false alarms, hospital calls, median answer time, each compared with the period before.",
                    "/elders/{elder_id}/stats",
                    {"elder_id": ELDER, "period": {"type": "string", "enum": ["today", "7d", "30d"]}}, ["elder_id"]),
    "elder_nights": ("One elder's nights: bedroom movement between 00:00 and 05:00, night bathroom visits and night "
                     "active minutes, per night.", "/elders/{elder_id}/nights",
                     {"elder_id": ELDER, "days": {"type": "integer", "minimum": 1, "maximum": 60}}, ["elder_id"]),
    "elder_movement": ("One elder's movement on one day: minutes with movement per hour and room.",
                       "/elders/{elder_id}/movement", {"elder_id": ELDER, "date": DAY, "room": ROOM}, ["elder_id"]),
    "elder_incidents": ("One elder's latest incidents (falls detected), newest first.", "/elders/{elder_id}/incidents",
                        {"elder_id": ELDER, "limit": {"type": "integer", "minimum": 1, "maximum": 50}}, ["elder_id"]),
    "elder_visits": ("One elder's visits: the next visit due and the visit history.", "/elders/{elder_id}/visits",
                     {"elder_id": ELDER}, ["elder_id"]),
    "incident": ("One incident in full: its timeline (what the radar saw, what the phone asked, what the elder said, "
                 "what the agent decided), the calls, flags and how staff resolved it.", "/incidents/{incident_id}",
                 {"incident_id": {"type": "string", "description": "e.g. inc-0042"}}, ["incident_id"]),
    "open_incidents": ("Incidents still in progress right now, most urgent first.", "/incidents/open", {}, []),
    "analytics": ("Key numbers over a date range, for all elders or one: total detections, confirmed falls, false alarms "
                  "and their rate, median times, incidents per day by outcome, by hour and by room. Without dates: the "
                  "last 30 days.", "/analytics",
                  {"from": DAY, "to": DAY, "elder": {"type": "string", "description": "an elder id, or all"},
                   "room": ROOM, "outcome": OUTCOME, "source": SOURCE}, []),
    "search_incidents": ("Incidents matching filters, as table rows (newest first unless sort says otherwise).", "/incidents",
                         {"from": DAY, "to": DAY, "elder": {"type": "string", "description": "an elder id, or all"},
                          "room": ROOM, "outcome": OUTCOME, "source": SOURCE,
                          "sort": {"type": "string", "enum": ["-opened_at", "opened_at", "elder_name", "room_name", "outcome"]},
                          "limit": {"type": "integer", "minimum": 1, "maximum": 100}}, []),
}

# Tools the server answers itself, because the model shouldn't count or judge from raw rows (it miscounted in a
# live test on 18 Dec): name -> (description, {parameter: schema}, required)
LOCAL_TOOLS: dict[str, tuple[str, dict, list[str]]] = {
    "counts_by_elder": ("Exact counts per elder over a date range (default: the last 7 days), by the dashboard's own "
                        "definitions: detections, false alarms, confirmed falls, hospital calls, falls without injury, "
                        "still open. Use it for any 'how many' or 'who had the most' question.",
                        {"from": DAY, "to": DAY, "room": ROOM, "source": SOURCE}, []),
    "warning_signals": ("Every elder's daily warning signals now (or one elder's): low-activity days, bedroom movement "
                        "between 00:00 and 05:00 (restless nights), night bathroom trips, false alarms, escalations and "
                        "long still periods since the last visit, devices offline. Each with its value, its baseline, when "
                        "it fires and whether it fires now. Use it for 'who needs attention' questions.",
                        {"elder_id": {"type": "string", "description": "one elder's id; leave out for everyone"}}, []),
}

SYSTEM = """You are the data assistant inside Keplesafe's staff dashboard. Keplesafe watches elders who live alone with a
radar that detects falls; a phone in their room asks if they are OK; the server decides whether to call for help; care
staff follow everything on this dashboard. You answer the staff's questions about the data.

Rules:
- Use the tools to look things up; never guess or invent a number. If the tools don't have it, say so.
- Never count rows yourself: use counts_by_elder for counts, and warning_signals for who needs attention.
- Quote the numbers you used, with their period ("bedroom movement after midnight on 5 of the last 7 nights").
- Most elders are simulated demo data (labelled "simulated"); mention it when it matters. Live elders come from the real radar.
- You can only read. You can't resolve incidents, call anyone, accept visit suggestions or change anything: tell staff
  which page to use (Monitoring, Elder, Incident, Analytics, Reports).
- No diagnosis or medical advice. Describe what the data shows, and suggest a visit or a check when the data supports it.
- Answer in short, plain sentences or a short list. Use the elder's name, not only the id.
- Format: plain text with short paragraphs and "- " lists; **bold** is fine. No tables, no headings, no code blocks.

Meanings: outcome "escalated" = the hospital was called; "closed_ok" = not a fall (a false alarm); "open" = still in
progress; "family_only" = {family_only}. Flags: "nobody_reached" = no call was answered;
"fell_not_hurt" = they fell but said they are not hurt; "ok_without_movement" = they said they were OK but the radar saw
no movement afterwards. A resolution is what staff found: real_fall, not_a_fall or unknown.
Today is {today} (Taiwan time, UTC+8)."""

FAMILY_ONLY = {True: "the elder fell but was not hurt and only the family was called",
               False: "the elder fell but was not hurt; nobody was called and the care team follows up"}


def scrub(value, extra: set[str] = frozenset()):
    """The tool's answer without addresses, phone numbers, contacts, call scripts and secrets."""
    if isinstance(value, dict):
        return {k: scrub(v, extra) for k, v in value.items()
                if k not in PRIVATE_KEYS and k not in extra and not (k == "phone" and isinstance(v, str))}
    if isinstance(value, list):
        return [scrub(v, extra) for v in value]
    if isinstance(value, str):
        return re.sub(r"\+?\d[\d\s()-]{7,}\d", "[number removed]", value)
    return value


class ChatAgent:
    def __init__(self, cfg, hub, transport: httpx.AsyncBaseTransport | None = None):
        self.cfg, self.hub = cfg, hub
        self._transport = transport  # OpenRouter (tests pass a fake)
        self._client: httpx.AsyncClient | None = None
        self._local: httpx.AsyncClient | None = None
        self.last_error: str | None = None

    @property
    def enabled(self) -> bool:
        return self.cfg.chat_configured

    @property
    def model(self) -> str:
        return self.cfg.openrouter_model_chat

    def attach(self, local_app) -> None:
        """The local app whose GET endpoints are the tools."""
        self._local = httpx.AsyncClient(transport=httpx.ASGITransport(app=local_app), base_url="http://local/api/v1",
                                        timeout=30)

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(self.cfg.chat_timeout_s), transport=self._transport)
        return self._client

    async def close(self) -> None:
        for c in (self._client, self._local):
            if c is not None:
                await c.aclose()

    @staticmethod
    def tool_specs() -> list[dict]:
        specs = [(name, desc, params, required) for name, (desc, _, params, required) in TOOLS.items()]
        specs += [(name, desc, params, required) for name, (desc, params, required) in LOCAL_TOOLS.items()]
        return [{"type": "function", "function": {
            "name": name, "description": desc,
            "parameters": {"type": "object", "properties": params, "required": required, "additionalProperties": False},
        }} for name, desc, params, required in specs]

    def _today(self) -> date:
        return ins.today_of(self.hub.now())

    def counts_by_elder(self, args: dict) -> dict:
        to = date.fromisoformat(args["to"]) if args.get("to") else self._today()
        from_ = date.fromisoformat(args["from"]) if args.get("from") else to - timedelta(days=6)
        if from_ > to:
            return {"error": "from must be on or before to"}
        where = ["i.opened_at >= ?", "i.opened_at < ?"]
        params: list = [iso(ins.day_start(from_)), iso(ins.day_start(to + timedelta(days=1)))]
        if args.get("room", "all") != "all":
            where.append("r.room_name = ?")
            params.append(args["room"])
        facts = ins.incident_facts(self.hub, " AND ".join(where), tuple(params))
        if args.get("source") in ("live", "simulated"):
            facts = [f for f in facts if ins.is_simulated(self.hub, f.elder_id) == (args["source"] == "simulated")]
        names = {r["id"]: r["name"] for r in self.hub.conn.execute("SELECT id, name FROM elders")}
        per: dict[str, list] = {}
        for f in facts:
            per.setdefault(f.elder_id, []).append(f)

        def numbers(fs):
            n = ins.incident_numbers(fs)
            return {"detections": n["detections"], "false_alarms": n["false_alarms"],
                    "confirmed_falls": n["confirmed_falls"], "hospital_calls": n["hospital_calls"],
                    "falls_without_injury": n["family_only_calls"], "still_open": sum(f.outcome == "open" for f in fs)}
        rows = [{"elder_id": e, "name": names.get(e, e), "simulated": ins.is_simulated(self.hub, e), **numbers(fs)}
                for e, fs in per.items()]
        rows.sort(key=lambda r: (-r["detections"], r["name"]))
        return {"from": from_.isoformat(), "to": to.isoformat(), "totals": numbers(facts), "elders": rows,
                "elders_without_detections": sorted(names[e] for e in names if e not in per),
                "definitions": {"false_alarms": "closed as not a fall, or resolved by staff as not a fall",
                                "confirmed_falls": "they said they fell, or staff resolved it as a real fall",
                                "hospital_calls": "escalated incidents"}}

    def warning_signals(self, args: dict) -> dict | list:
        ids = ins.all_elder_ids(self.hub)
        if args.get("elder_id"):
            if args["elder_id"] not in ids:
                return {"error": f"No elder {args['elder_id']}."}
            ids = [args["elder_id"]]
        now = self.hub.now()
        out = []
        for elder_id in ids:
            row = ins.elder_row(self.hub, elder_id)
            signals = []
            for sig in ins.compute_signals(self.hub, elder_id, now, store=False):
                meaning, fires_at, _ = ins.SIGNALS[sig["signal"]]
                days = ins.fired(sig)
                signals.append({**sig, "meaning": meaning, "fires_at": fires_at, "fires_now": days is not None,
                                **({"visit_within_days": days} if days is not None else {})})
            out.append({"elder_id": elder_id, "name": row["name"], "simulated": ins.is_simulated(self.hub, elder_id),
                        "firing": [s["signal"] for s in signals if s["fires_now"]], "signals": signals})
        out.sort(key=lambda e: (-len(e["firing"]), e["name"]))
        return out

    async def run_tool(self, name: str, args: dict) -> dict | list:
        """One tool call: the matching GET endpoint, scrubbed. Bad arguments come back as an error the model reads."""
        if name in LOCAL_TOOLS:
            _, params, _ = LOCAL_TOOLS[name]
            args = {k: v for k, v in (args or {}).items() if k in params and v not in (None, "")}
            for k, v in args.items():
                pattern = ID.get(k)
                if pattern and not re.fullmatch(pattern, str(v)):
                    return {"error": f"{k} has the wrong form: {v}"}
            try:
                return scrub(getattr(self, name)(args))
            except ValueError as e:
                return {"error": str(e)}
        if name not in TOOLS:
            return {"error": f"there is no tool called {name}"}
        _, path, params, required = TOOLS[name]
        args = {k: v for k, v in (args or {}).items() if k in params and v not in (None, "")}
        for k in required:
            if k not in args:
                return {"error": f"{k} is required"}
        for k, v in args.items():
            pattern = ID.get(k)
            if pattern and not re.fullmatch(pattern, str(v)):
                return {"error": f"{k} has the wrong form: {v}"}
        url = path.format(**{k: args.pop(k) for k in list(args) if "{" + k + "}" in path})
        r = await self._local.get(url, params=args)
        try:
            body = r.json()
        except ValueError:
            body = {"error": r.text[:300]}
        if r.status_code != 200:
            return {"error": (body.get("error") or {}).get("message") if isinstance(body, dict) else str(body)[:300]}
        return scrub(body, PRIVATE_IN.get(path, set()))

    async def _complete(self, messages: list[dict], tools: bool) -> dict:
        body = {"model": self.model, "temperature": 0.2, "max_tokens": 2500, "reasoning": {"exclude": True},
                "messages": messages}
        if tools:
            body["tools"] = self.tool_specs()
        headers = {"Authorization": f"Bearer {self.cfg.openrouter_api_key}", "HTTP-Referer": "http://localhost",
                   "X-Title": "Keplesafe"}
        r = await self._http().post(OPENROUTER_URL, json=body, headers=headers)
        if r.status_code != 200:
            raise RuntimeError(f"OpenRouter said HTTP {r.status_code}: {r.text[:200]}")
        try:
            return r.json()["choices"][0]["message"]
        except (ValueError, KeyError, IndexError, TypeError):
            raise RuntimeError(f"OpenRouter's answer could not be read: {r.text[:200]}") from None

    def system(self) -> str:
        now = self.hub.now().astimezone(clk.tz())
        return (SYSTEM.replace("{family_only}", FAMILY_ONLY[self.hub.family])
                .replace("{today}", f"{now:%A %d %B %Y, %H:%M}"))

    async def ask(self, history: list[dict]) -> dict:
        """history: [{"role": "user"|"assistant", "content": str}], the question last.
        -> {"reply", "used": [{"tool", "args"}], "model", "ms"}. Raises RuntimeError when OpenRouter fails."""
        start = time.perf_counter()
        msgs: list[dict] = [{"role": "system", "content": self.system()}]
        for m in history[-MAX_HISTORY:]:
            if m.get("role") in ("user", "assistant") and str(m.get("content") or "").strip():
                msgs.append({"role": m["role"], "content": str(m["content"])[:4000]})
        used: list[dict] = []
        try:
            for round_ in range(MAX_ROUNDS):
                last = round_ == MAX_ROUNDS - 1
                reply = await self._complete(msgs, tools=not last)
                calls = (reply.get("tool_calls") or [])[:MAX_TOOLS_PER_ROUND]
                if not calls or last:
                    text = (reply.get("content") or "").strip()
                    if not text:
                        raise RuntimeError("the model gave an empty answer")
                    self.last_error = None
                    ms = round((time.perf_counter() - start) * 1000)
                    log.info("Data assistant answered in %.1f s with %d lookup(s)", ms / 1000, len(used))
                    return {"reply": text, "used": used, "model": self.model, "ms": ms}
                msgs.append({"role": "assistant", "content": reply.get("content") or "", "tool_calls": calls})
                for call in calls:
                    fn = call.get("function") or {}
                    name = fn.get("name", "")
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                    except ValueError:
                        args = {}
                    result = await self.run_tool(name, args if isinstance(args, dict) else {})
                    used.append({"tool": name, "args": args if isinstance(args, dict) else {}})
                    text = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
                    if len(text) > MAX_TOOL_CHARS:
                        text = text[:MAX_TOOL_CHARS] + ' ... (cut: ask for a shorter period or fewer rows)'
                    msgs.append({"role": "tool", "tool_call_id": call.get("id") or name, "name": name, "content": text})
            raise RuntimeError("no answer after the lookups")
        except (httpx.HTTPError, RuntimeError) as e:
            self.last_error = f"{type(e).__name__}: {e}" if not isinstance(e, RuntimeError) else str(e)
            log.warning("Data assistant failed: %s", self.last_error)
            raise RuntimeError(self.last_error) from None

