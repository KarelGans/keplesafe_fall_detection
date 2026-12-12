"""The simulated elders, the daily signals, the dashboard API (docs/API.md §4) and the analyst
agent, with OpenRouter replaced by a fake that the test controls."""
import asyncio
import dataclasses
import json
from datetime import datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from keplesafe import insights as ins
from keplesafe.__main__ import build
from keplesafe.analyst import Analyst
from keplesafe.clock import FakeClock, tz
from keplesafe.config import Config

from .conftest import write_seed

NOW = datetime(2026, 12, 11, 15, 0, tzinfo=tz())


@pytest.fixture(scope="module")
def sim(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("sim")
    seed = write_seed(tmp)
    cfg = Config(db_path=tmp / "sim.db", seed_path=seed, seed_example_path=seed, phone_web_dir=tmp / "w",
                 dashboard_dir=tmp / "d")
    app = build(cfg, clock=FakeClock(NOW), simulate=True)
    yield app
    app.hub.conn.close()


@pytest.fixture(scope="module")
def api(sim):
    return TestClient(sim.local)


def signals(sim, elder_id):
    return {s["signal"]: s for s in ins.compute_signals(sim.hub, elder_id, NOW, store=False)}


# ---------------------------------------------------------------- the simulated elders (SIM-1)

def test_fifteen_simulated_elders_and_the_live_one(sim):
    ids = ins.all_elder_ids(sim.hub)
    assert len(ids) == 16 and "e-01" in ids
    assert sum(ins.is_simulated(sim.hub, i) for i in ids) == 15
    for elder_id in ids:
        if ins.is_simulated(sim.hub, elder_id):
            assert [r["room_name"] for r in ins.rooms(sim.hub, elder_id)] == list(ins.ROOM_ORDER)


def test_the_planted_cases_show_in_the_signals(sim):
    assert signals(sim, "e-s03")["low_activity_days"]["value"] >= 3  # declining activity
    deep = signals(sim, "e-s05")["deep_night_bedroom_nights"]  # restless nights
    assert deep["value"] >= 3 and deep["baseline"] <= 1
    assert signals(sim, "e-s07")["night_bathroom_high_nights"]["value"] >= 3
    assert signals(sim, "e-s11")["false_alarms_7d"]["value"] >= 3
    assert signals(sim, "e-s02")["escalations_since_visit"]["value"] >= 1
    assert signals(sim, "e-s13")["device_offline_hours"]["value"] > 24
    assert signals(sim, "e-s09")["inactivity_alerts_since_visit"]["value"] >= 1


def test_ordinary_elders_need_no_visit(sim):
    for elder_id in ("e-s01", "e-s04", "e-s08", "e-s10", "e-s15"):
        assert ins.rules_suggestion(list(signals(sim, elder_id).values()), NOW)["visit_needed"] is False, elder_id


def test_movement_after_now_is_never_shown(sim):
    tile = ins.movement_today_tile(sim.hub, "e-s01", NOW)  # 15:00: the 15:00 hour has just begun
    assert tile[16:] == [None] * 8 and tile[15] == 0 and all(isinstance(v, int) for v in tile[:15])


# ---------------------------------------------------------------- tiles and the Elder page (§4.1, §4.2)

def test_tiles_are_sorted_by_urgency(api):
    tiles = api.get("/api/v1/elders").json()
    assert len(tiles) == 16
    ranks = [ins.STATUS_RANK[t["status"]] for t in tiles]
    assert ranks == sorted(ranks)
    by_id = {t["id"]: t for t in tiles}
    assert by_id["e-s13"]["status"] == "sensor_offline"
    assert by_id["e-s09"]["status"] == "inactive"
    assert by_id["e-01"]["simulated"] is False and by_id["e-s01"]["simulated"] is True
    assert by_id["e-s14"]["next_visit"]["badge"] == "overdue"
    assert by_id["e-s05"]["visit_suggestion_pending"] is True
    assert len(by_id["e-s01"]["movement_today"]) == 24


def test_elder_page(api):
    e = api.get("/api/v1/elders/e-s05").json()
    assert e["name"] == "Li Ya-ting" and e["simulated"] is True
    assert [r["room_name"] for r in e["rooms"]] == ["bedroom", "bathroom", "kitchen", "living_room"]
    assert {c["role"] for c in e["contacts"]} == {"family", "hospital"}
    assert e["phone"]["online"] is True
    s = e["visit_suggestion"]
    assert s["status"] == "pending" and s["source"] == "rules"
    assert s["reasons"][0]["evidence"]["signal"] == "deep_night_bedroom_nights"
    assert api.get("/api/v1/elders/e-404").status_code == 404
    accepted = api.get("/api/v1/elders/e-s06").json()["next_visit"]
    assert accepted["based_on"] == "accepted_suggestion" and accepted["badge"] == "due_2_days"


def test_movement_nights_stats_and_incidents(api):
    m = api.get("/api/v1/elders/e-s05/movement", params={"date": "2026-12-10"}).json()
    assert len(m["hours"]) == 24 and len(m["rooms"]) == 4
    assert sum(sum(h["minutes"].values()) for h in m["hours"]) > 100
    room = m["rooms"][0]["id"]
    one = api.get("/api/v1/elders/e-s05/movement", params={"date": "2026-12-10", "room": room}).json()
    assert list(one["hours"][10]["minutes"]) == [room]
    n = api.get("/api/v1/elders/e-s05/nights", params={"days": 14}).json()
    assert len(n["nights"]) == 14
    bedroom = next(r["id"] for r in n["rooms"] if r["room_name"] == "bedroom")
    assert sum(1 for x in n["nights"][-7:] if x["deep_night_min"][bedroom] > 0) >= 3
    for period in ("today", "7d", "30d"):
        st = api.get("/api/v1/elders/e-s11/stats", params={"period": period}).json()
        assert set(st) >= {"detections", "false_alarms", "active_min_per_day", "median_answer_s"}
    assert api.get("/api/v1/elders/e-s11/stats", params={"period": "7d"}).json()["false_alarms"]["value"] >= 3
    rows = api.get("/api/v1/elders/e-s11/incidents", params={"limit": 3}).json()
    assert len(rows) == 3 and rows[0]["opened_at"] >= rows[1]["opened_at"]


# ---------------------------------------------------------------- visits and suggestions (§4.6, §4.6b)

def test_reviewing_a_suggestion(api):
    s = api.get("/api/v1/elders/e-s03").json()["visit_suggestion"]
    r = api.post(f"/api/v1/visit-suggestions/{s['id']}/review", json={"action": "change", "note": "", "reviewer": "Amy"})
    assert r.status_code == 422  # change needs a date
    r = api.post(f"/api/v1/visit-suggestions/{s['id']}/review", json={"action": "accept", "note": "OK", "reviewer": "Amy"})
    assert r.status_code == 200
    nv = r.json()["next_visit"]
    assert nv["based_on"] == "accepted_suggestion" and nv["date"] == s["visit_by"]
    again = api.post(f"/api/v1/visit-suggestions/{s['id']}/review", json={"action": "accept", "note": "", "reviewer": "Amy"})
    assert again.status_code == 409


def test_recording_a_visit_answers_the_suggestion(api):
    before = api.get("/api/v1/elders/e-s07").json()
    assert before["visit_suggestion"]["status"] == "pending"
    r = api.post("/api/v1/elders/e-s07/visits", json={"date": "2026-12-11", "visitor": "Jason", "type": "care", "notes": ""})
    assert r.status_code == 201
    after = r.json()
    assert after["visit_suggestion"]["status"] == "dismissed"
    assert after["visit_suggestion"]["review_note"] == "Visited on 2026-12-11"
    assert after["next_visit"] == {"date": "2027-01-10", "badge": "scheduled", "based_on": "routine", "last_visit": "2026-12-11"}
    history = api.get("/api/v1/elders/e-s07/visits").json()["history"]
    assert history[0]["visitor"] == "Jason"
    assert api.post("/api/v1/elders/e-s07/visits", json={"date": "2027-01-01", "visitor": "X"}).status_code == 422


def test_check_again_without_a_key_uses_the_rules(api):
    r = api.post("/api/v1/elders/e-s05/visit-suggestion/check")
    assert r.status_code == 200
    s = r.json()
    assert (s["source"], s["status"]) == ("rules", "pending")


# ---------------------------------------------------------------- analytics and reports (§4.9, §4.10)

def test_analytics_and_its_filters(api):
    a = api.get("/api/v1/analytics").json()
    assert a["kpis"]["total"] > 20 and len(a["per_day"]) == 30 and len(a["by_hour"]) == 24
    assert a["by_room"] == sorted(a["by_room"], key=lambda x: -x["count"])
    assert sum(sum(v for k, v in d.items() if k != "date") for d in a["per_day"]) == a["kpis"]["total"]
    sim_only = api.get("/api/v1/analytics", params={"source": "simulated"}).json()["kpis"]["total"]
    live = api.get("/api/v1/analytics", params={"source": "live"}).json()["kpis"]["total"]
    assert sim_only == a["kpis"]["total"] and live == 0
    bath = api.get("/api/v1/analytics", params={"room": "bathroom"}).json()
    assert [r["room_name"] for r in bath["by_room"]] in ([], ["bathroom"])
    assert api.get("/api/v1/analytics", params={"room": "garage"}).status_code == 422


def test_incident_table(api):
    page = api.get("/api/v1/incidents", params={"sort": "-opened_at", "limit": 5}).json()
    assert len(page["rows"]) == 5 and page["total"] >= 5
    times = [r["opened_at"] for r in page["rows"]]
    assert times == sorted(times, reverse=True)
    names = [r["elder_name"] for r in api.get("/api/v1/incidents", params={"sort": "elder_name", "limit": 50}).json()["rows"]]
    assert names == sorted(names)
    assert api.get("/api/v1/incidents", params={"sort": "nonsense"}).status_code == 422


def test_reports(api):
    one = api.post("/api/v1/reports", json={"elder_id": "e-s05", "period": "week", "date": "2026-12-10"}).json()
    assert one["fleet"] is None and one["simulated"] is True and one["from"] == "2026-12-04"
    sec = one["sections"][0]
    assert len(sec["daily_active"]) == 7 and sec["movement"] is None
    assert sec["summary"]["written_by"] == "template" and "Ya-ting was active" in sec["summary"]["text"]
    day = api.post("/api/v1/reports", json={"elder_id": "e-s05", "period": "day", "date": "2026-12-10"}).json()
    assert day["sections"][0]["movement"]["date"] == "2026-12-10" and day["sections"][0]["daily_active"] == []
    everyone = api.post("/api/v1/reports", json={"elder_id": None, "period": "month", "date": "2026-12-10"}).json()
    assert everyone["fleet"]["elders"] == 16 and len(everyone["sections"]) == 16


# ---------------------------------------------------------------- the analyst agent (fake OpenRouter)

class FakeOpenRouter:
    def __init__(self, reply=None, status=200):
        self.reply, self.status, self.requests = reply, status, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(json.loads(request.content))
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": "rate limited"}})
        content = self.reply if isinstance(self.reply, str) else json.dumps(self.reply)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def analyst_for(sim, fake) -> Analyst:
    cfg = dataclasses.replace(sim.cfg, openrouter_api_key="test-key", openrouter_model_analyst="nvidia/test:free")
    return Analyst(sim.hub, cfg, transport=httpx.MockTransport(fake))


def run(coro):
    return asyncio.run(coro)


def test_the_agent_suggestion_is_stored_with_checked_evidence(sim):
    deep = signals(sim, "e-s05")["deep_night_bedroom_nights"]
    fake = FakeOpenRouter({"visit_needed": True, "visit_by": "2026-12-13", "urgency": "medium", "confidence": 0.8, "reasons": [
        {"finding": "Bedroom movement at night on 5 of 7 nights", "evidence": {**{k: deep[k] for k in ("signal", "value", "baseline", "window_days")}}},
        {"finding": "Invented", "evidence": {"signal": "low_activity_days", "value": 4, "baseline": 0, "window_days": 5}},
    ]})
    s = run(analyst_for(sim, fake).check("e-s05"))
    assert (s["source"], s["status"], s["model"], s["visit_by"]) == ("analyst_agent", "pending", "nvidia/test:free", "2026-12-13")
    assert [r["evidence"]["signal"] for r in s["reasons"]] == ["deep_night_bedroom_nights"]  # the invented one is dropped
    sent = json.dumps(fake.requests[0])
    for private in ("Daxue", "Zhongzheng", "+8869", "memory", "Li Ya-ting"):
        assert private not in sent  # only the given name and numbers leave the server
    assert "Ya-ting" in sent and fake.requests[0]["response_format"]["type"] == "json_schema"


def test_an_unusable_answer_falls_back_to_the_rules(sim):
    for fake in (FakeOpenRouter("not json at all"), FakeOpenRouter(status=429),
                 FakeOpenRouter({"visit_needed": True, "visit_by": "2026-12-13", "urgency": "high", "confidence": 1,
                                 "reasons": [{"finding": "x", "evidence": {"signal": "made_up", "value": 1, "baseline": 0, "window_days": 7}}]})):
        a = analyst_for(sim, fake)
        s = run(a.check("e-s11"))
        assert s["source"] == "rules", fake.reply
        assert a.last_error


def test_the_agent_cannot_wave_away_an_escalation(sim):
    fake = FakeOpenRouter({"visit_needed": False, "visit_by": None, "urgency": None, "confidence": 0.9, "reasons": []})
    s = run(analyst_for(sim, fake).check("e-s02"))  # escalated fall since the last visit: visit within 2 days
    assert s["source"] == "rules" and s["visit_needed"] is True


def test_a_quiet_elder_gets_no_visit_needed(sim):
    fake = FakeOpenRouter({"visit_needed": False, "visit_by": None, "urgency": None, "confidence": 0.7, "reasons": []})
    s = run(analyst_for(sim, fake).check("e-s10"))
    assert (s["source"], s["status"], s["visit_needed"]) == ("analyst_agent", "not_needed", False)


def test_summaries_may_only_use_numbers_they_were_given(sim):
    good = FakeOpenRouter("Ya-ting had 2 detections this week.")
    out = run(analyst_for(sim, good).summarize({"first_name": "Ya-ting", "numbers": {"detections": 2}}, "template text"))
    assert out == {"text": "Ya-ting had 2 detections this week.", "written_by": "analyst_agent", "model": "nvidia/test:free"}
    bad = FakeOpenRouter("Ya-ting had 7 detections this week.")
    out = run(analyst_for(sim, bad).summarize({"first_name": "Ya-ting", "numbers": {"detections": 2}}, "template text"))
    assert out["written_by"] == "template" and out["text"] == "template text"
