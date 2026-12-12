"""The analyst agent (AGT-6 to AGT-8): reads one elder's numbers and concludes whether a care
worker should visit, by when and why. It also writes the report summaries (RPT-2). It runs on a
free NVIDIA Nemotron model through OpenRouter (OPENROUTER_MODEL_ANALYST in .env).

- What leaves the server: the elder's given name and aggregated numbers. Never an address, a
  phone number or the care notes.
- Every number the agent cites is checked against what it was sent; a reason that doesn't match
  is dropped and logged (VIS-3). The summaries may only use numbers from their input.
- When the agent is off, slow, wrong or unavailable, the fixed rules (VIS-6) and the report
  template answer instead, and say so ("rules", "template").
- It only advises: staff review every suggestion (VIS-4), and nothing about a fall waits for it
  (HUB-5)."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import httpx

from . import insights as ins

if TYPE_CHECKING:  # pragma: no cover
    from .config import Config
    from .hub import Hub

log = logging.getLogger("keplesafe.analyst")
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
SAFETY_FLOOR_DAYS = 2  # rules that want a visit within 2 days overrule an agent that says "no visit"

VISIT_SYSTEM = """You are the analyst for a fall-detection service for elders who live alone.
You read one elder's activity numbers and decide whether a care worker should visit, by when, and why.
Rules:
- Use only the numbers given. Every reason must cite exactly one signal from the input, with its value, baseline and window_days copied exactly.
- "fires_at" tells you when a signal is usually worth a visit, but use judgement: look at the daily and nightly numbers too.
- No medical advice and no diagnosis. Describe what the numbers show, in plain words, in one sentence per reason.
- visit_by is a date from today to 30 days ahead. Sooner when something may be wrong now.
- If nothing stands out, answer visit_needed false with no reasons.
Answer with JSON only:
{"visit_needed": bool, "visit_by": "YYYY-MM-DD" or null, "urgency": "low"|"medium"|"high" or null,
 "reasons": [{"finding": str, "evidence": {"signal": str, "value": number, "baseline": number, "window_days": int}}],
 "confidence": number between 0 and 1}"""

VISIT_SCHEMA = {"type": "json_schema", "json_schema": {"name": "visit_suggestion", "strict": True, "schema": {
    "type": "object", "additionalProperties": False,
    "required": ["visit_needed", "visit_by", "urgency", "reasons", "confidence"],
    "properties": {
        "visit_needed": {"type": "boolean"},
        "visit_by": {"type": ["string", "null"]},
        "urgency": {"type": ["string", "null"], "enum": ["low", "medium", "high", None]},
        "confidence": {"type": "number"},
        "reasons": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["finding", "evidence"],
            "properties": {
                "finding": {"type": "string"},
                "evidence": {"type": "object", "additionalProperties": False,
                             "required": ["signal", "value", "baseline", "window_days"],
                             "properties": {"signal": {"type": "string"}, "value": {"type": "number"},
                                            "baseline": {"type": "number"}, "window_days": {"type": "integer"}}}}}},
    }}}}

SUMMARY_SYSTEM = """You write short summaries for care staff about one elder who lives alone.
Write 2 to 4 plain sentences about the period. Use only the numbers in the input, written exactly
as given, and no other numbers. No medical advice and no diagnosis. No greeting, no headings, no lists."""


def given_name(name: str) -> str:
    """The part of the name the agent may see: "Chen Wei-ming" -> "Wei-ming"."""
    parts = name.split()
    return parts[-1] if parts else name


def parse_json(text: str) -> dict | None:
    t = (text or "").strip()
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        out = json.loads(t[start:end + 1])
    except ValueError:
        return None
    return out if isinstance(out, dict) else None


class Analyst:
    def __init__(self, hub: "Hub", cfg: "Config", transport: httpx.AsyncBaseTransport | None = None,
                 state_file: Path | None = None):
        self.hub, self.cfg = hub, cfg
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._locks: dict[str, asyncio.Lock] = {}
        self.state_file = state_file or cfg.db_path.with_name("analyst.json")
        self.last_error: str | None = None
        self.last_ms: float | None = None
        self.running_daily = False

    @property
    def enabled(self) -> bool:
        return self.cfg.analyst_configured

    @property
    def model(self) -> str:
        return self.cfg.openrouter_model_analyst

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(self.cfg.analyst_timeout_s), transport=self._transport)
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()

    # ------------------------------------------------------------ OpenRouter

    async def _complete(self, system: str, user: dict, response_format: dict | None) -> str | None:
        body = {
            "model": self.model, "temperature": 0.2, "max_tokens": 3000,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": json.dumps(user, ensure_ascii=False)}],
            "reasoning": {"exclude": True},
        }
        if response_format:
            body["response_format"] = response_format
        headers = {"Authorization": f"Bearer {self.cfg.openrouter_api_key}", "HTTP-Referer": "http://localhost",
                   "X-Title": "Keplesafe"}
        start = time.perf_counter()
        try:
            r = await self._http().post(OPENROUTER_URL, json=body, headers=headers)
        except httpx.HTTPError as e:
            self.last_error = f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
            log.warning("Analyst agent: no answer from OpenRouter (%s); the rules answer instead", self.last_error)
            return None
        finally:
            self.last_ms = round((time.perf_counter() - start) * 1000)
        if r.status_code != 200:
            self.last_error = f"HTTP {r.status_code}: {r.text[:200]}"
            log.warning("Analyst agent: OpenRouter said %s; the rules answer instead", self.last_error)
            return None
        try:
            data = r.json()
            text = data["choices"][0]["message"].get("content") or ""
        except (ValueError, KeyError, IndexError, TypeError):
            self.last_error = f"unexpected reply: {r.text[:200]}"
            log.warning("Analyst agent: %s", self.last_error)
            return None
        self.last_error = None
        log.info("Analyst agent answered in %.1f s", self.last_ms / 1000)
        return text

    # ------------------------------------------------------------ visit suggestions (VIS-2 to VIS-6)

    def visit_input(self, elder_id: str, signals: list[dict], now: datetime) -> dict:
        hub, today = self.hub, ins.today_of(now)
        e = ins.elder_row(hub, elder_id)
        lv = ins.last_visit(hub, elder_id)
        routine = (date.fromisoformat(lv) if lv else today) + timedelta(days=e["visit_interval_days"])
        daily = ins.active_by_day(hub, elder_id, today - timedelta(days=21), today - timedelta(days=1), now)
        nights = ins.nights_series(hub, elder_id, today - timedelta(days=14), today - timedelta(days=1), now)
        return {
            "first_name": given_name(e["name"]),
            "today": today.isoformat(),
            "last_visit": lv,
            "routine_visit_due": routine.isoformat(),
            "signals": [{**s, "meaning": ins.SIGNALS[s["signal"]][0], "fires_at": ins.SIGNALS[s["signal"]][1]}
                        for s in signals],
            "daily_active_minutes_last_21_days": [{"date": d.isoformat(), "minutes": m} for d, m in daily.items()],
            "nights_last_14": [{"night_of": n["date"].isoformat(), "bedroom_minutes_00_to_05": n["bedroom_deep_min"],
                                "night_bathroom_visits": n["bathroom_visits"], "night_active_minutes": n["night_active_min"]}
                               for n in nights],
        }

    def validate(self, out: dict | None, signals: list[dict], now: datetime) -> dict | None:
        """The agent's answer, with every cited number checked (VIS-3), or None if it can't be used."""
        if not isinstance(out, dict) or not isinstance(out.get("visit_needed"), bool):
            return None
        by_name = {s["signal"]: s for s in signals}
        reasons = []
        for r in out.get("reasons") or []:
            evidence = (r or {}).get("evidence") if isinstance(r, dict) else None
            s = by_name.get((evidence or {}).get("signal"))
            try:
                value = float((evidence or {}).get("value"))
            except (TypeError, ValueError):
                value = None
            finding = str((r or {}).get("finding") or "").strip()[:300] if isinstance(r, dict) else ""
            if s is None or value is None or abs(value - float(s["value"])) > 1e-6 or not finding:
                log.warning("Analyst agent: dropped a reason whose evidence doesn't match the data: %s", json.dumps(r)[:300])
                continue
            reasons.append({"finding": finding, "evidence": {k: s[k] for k in ("signal", "value", "baseline", "window_days")}})
        try:
            confidence = min(1.0, max(0.0, float(out.get("confidence"))))
        except (TypeError, ValueError):
            confidence = None
        if not out["visit_needed"]:
            return {"visit_needed": False, "visit_by": None, "urgency": None, "reasons": [], "confidence": confidence}
        if not reasons:
            return None
        today = ins.today_of(now)
        try:
            by = date.fromisoformat(str(out.get("visit_by")))
        except ValueError:
            return None
        by = min(max(by, today), today + timedelta(days=30))
        urgency = out.get("urgency") if out.get("urgency") in ("low", "medium", "high") else "medium"
        return {"visit_needed": True, "visit_by": by.isoformat(), "urgency": urgency, "reasons": reasons,
                "confidence": confidence}

    async def check(self, elder_id: str, trigger: str = "check_again") -> dict | None:
        """Runs the agent (or the rules) for one elder and stores the conclusion. Returns the
        elder's current suggestion."""
        lock = self._locks.setdefault(elder_id, asyncio.Lock())
        async with lock:
            hub = self.hub
            now = hub.now()
            signals = ins.compute_signals(hub, elder_id, now)
            rules = ins.rules_suggestion(signals, now)
            result, source, model = None, "rules", None
            if self.enabled:
                text = await self._complete(VISIT_SYSTEM, self.visit_input(elder_id, signals, now), VISIT_SCHEMA)
                result = self.validate(parse_json(text) if text else None, signals, now)
                if text and result is None:
                    self.last_error = "the answer could not be used (bad JSON, or no reason matched the data)"
                    log.warning("Analyst agent: %s; the rules answer instead", self.last_error)
                if result is not None:
                    source, model = "analyst_agent", self.model
                    floor = [s for s in signals if (ins.fired(s) or 99) <= SAFETY_FLOOR_DAYS]
                    if not result["visit_needed"] and floor:
                        log.warning("Analyst agent said no visit, but %s needs one within %d days: the rules decide",
                                    ", ".join(s["signal"] for s in floor), SAFETY_FLOOR_DAYS)
                        result, source, model = None, "rules", None
            if result is None:
                result = rules
            sid = ins.store_suggestion(hub, elder_id, result, source, model, hub.now())
            row = (hub.conn.execute("SELECT * FROM visit_suggestions WHERE id = ?", (sid,)).fetchone() if sid
                   else ins.latest_suggestion(hub, elder_id))
            if row is not None:
                hub._emit("visit_suggestion", {"elder_id": elder_id, "id": row["id"], "urgency": row["urgency"],
                                               "status": row["status"]})
            hub._changed()
            log.info("Visit suggestion for %s (%s, %s): %s", elder_id, trigger, source,
                     f"visit by {result['visit_by']}" if result["visit_needed"] else "no visit needed")
            return ins.suggestion_view(row)

    async def run_all(self, pause_s: float = 4.0) -> None:
        """The daily review of every elder (AGT-8). Free models allow about 20 requests a minute."""
        self.running_daily = True
        try:
            for elder_id in ins.all_elder_ids(self.hub):
                try:
                    await self.check(elder_id, "daily")
                except Exception:  # noqa: BLE001  one elder's failure doesn't stop the others
                    log.exception("The daily review of %s failed", elder_id)
                if self.enabled:
                    await asyncio.sleep(pause_s)
        finally:
            self.running_daily = False

    def _last_daily(self) -> str | None:
        try:
            return json.loads(self.state_file.read_text(encoding="utf-8")).get("last_daily_run")
        except (OSError, ValueError):
            return None

    async def daily_loop(self) -> None:
        """Every day at ANALYST_DAILY_RUN_AT (07:00). If the server starts later than that, the day's
        review runs once at start."""
        hh, _, mm = self.cfg.analyst_daily_run_at.partition(":")
        while True:
            now = self.hub.now()
            today = ins.today_of(now)
            if now >= ins.at(today, int(hh), int(mm or 0)) and self._last_daily() != today.isoformat():
                try:
                    self.state_file.write_text(json.dumps({"last_daily_run": today.isoformat()}), encoding="utf-8")
                except OSError:
                    pass
                await self.run_all()
            await asyncio.sleep(60)

    # ------------------------------------------------------------ report summaries (RPT-2)

    async def summarize(self, payload: dict, template: str) -> dict:
        """A short summary from the numbers only. The template answers when the agent can't, and
        when the agent's text contains a number that isn't in its input."""
        if self.enabled:
            text = await self._complete(SUMMARY_SYSTEM, payload, None)
            text = (text or "").strip()
            allowed = set(re.findall(r"\d+(?:\.\d+)?", json.dumps(payload)))
            used = set(re.findall(r"\d+(?:\.\d+)?", text))
            if text and len(text) <= 1200 and used <= allowed:
                return {"text": text, "written_by": "analyst_agent", "model": self.model}
            if text:
                log.warning("Analyst agent: summary used numbers not in its input (%s); the template writes it",
                            ", ".join(sorted(used - allowed)) or "too long")
        return {"text": template, "written_by": "template", "model": None}
