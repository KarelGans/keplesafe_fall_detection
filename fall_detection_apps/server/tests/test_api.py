"""Every endpoint over HTTP (FastAPI's test client): status codes, bodies and the error shape
(docs/API.md §1–§4). The event streams are tested with real servers in test_live.py."""
import json

import pytest
from fastapi.testclient import TestClient

from keplesafe.seed import SeedError, load_seed

from .conftest import PHONE_TOKEN, RADAR_KEY, SEED, write_seed

KEY = {"X-Device-Key": RADAR_KEY}
BEARER = {"Authorization": f"Bearer {PHONE_TOKEN}"}
AT = "2026-12-10T14:00:00.000+08:00"


@pytest.fixture
def public(app):
    return TestClient(app.public)


@pytest.fixture
def local(app):
    return TestClient(app.local)


def _error(r, status, code):
    assert r.status_code == status, r.text
    assert r.json()["error"]["code"] == code
    assert isinstance(r.json()["error"]["message"], str)


# ---------------------------------------------------------------- radar PC

def test_fall_event_needs_the_device_key(public):
    body = {"device_id": "radar-01", "event_id": "radar-01-1", "at": AT}
    _error(public.post("/api/v1/fall-events", json=body), 401, "unauthorized")
    _error(public.post("/api/v1/fall-events", json=body, headers={"X-Device-Key": "wrong"}), 401, "unauthorized")
    _error(public.post("/api/v1/fall-events", json={**body, "device_id": "phone-01"}, headers=KEY), 401, "unauthorized")


def test_fall_event_opens_an_incident_and_a_repeat_is_a_duplicate(public, local):
    body = {"device_id": "radar-01", "event_id": "radar-01-1", "at": AT, "score_mps": 1.4}  # extra fields are ignored
    r = public.post("/api/v1/fall-events", json=body, headers=KEY)
    assert r.status_code == 202
    assert r.json() == {"accepted": True, "duplicate": False, "incident_id": "inc-0001"}
    r = public.post("/api/v1/fall-events", json=body, headers=KEY)
    assert r.json() == {"accepted": True, "duplicate": True, "incident_id": "inc-0001"}
    rows = local.get("/api/v1/incidents/open").json()
    assert [(x["id"], x["state"], x["room_name"], x["source"], x["nobody_reached"]) for x in rows] == [
        ("inc-0001", "asking", "bedroom", "live", False)]


def test_fall_event_body_errors(public):
    _error(public.post("/api/v1/fall-events", json={"device_id": "radar-01", "event_id": "x"}, headers=KEY), 422, "invalid_body")
    _error(public.post("/api/v1/fall-events", json={"device_id": "radar-01", "event_id": "x", "at": "2026-12-10T14:00:00"},
                       headers=KEY), 422, "invalid_body")  # a time without its offset
    _error(public.post("/api/v1/fall-events", content=b"{not json", headers={**KEY, "Content-Type": "application/json"}),
           400, "invalid_json")


def test_activity_is_stored_per_sample_and_per_minute(public, app):
    r = public.post("/api/v1/activity", json={"device_id": "radar-01", "at": AT, "moving": True}, headers=KEY)
    assert (r.status_code, r.json()) == (202, {"accepted": True})
    r = public.post("/api/v1/activity", json={"device_id": "radar-01", "at": "2026-12-10T14:00:02.000+08:00", "moving": False},
                    headers=KEY)
    assert r.status_code == 202
    conn = app.hub.conn
    assert conn.execute("SELECT count(*) FROM activity_samples").fetchone()[0] == 2
    minute = conn.execute("SELECT * FROM activity_minutes").fetchall()
    assert [(m["room_id"], m["minute_start"], m["elder_id"], m["moving"]) for m in minute] == [
        ("r-01", "2026-12-10T14:00:00+08:00", "e-01", 1)]
    assert app.hub.radar_online["radar-01"] is True
    assert conn.execute("SELECT last_seen_at FROM devices WHERE id = 'radar-01'").fetchone()[0] is not None


def test_activity_batch(public, app):
    samples = [{"at": f"2026-12-10T13:{m:02d}:00.000+08:00", "moving": m % 2 == 0} for m in range(10)]
    r = public.post("/api/v1/activity/batch", json={"device_id": "radar-01", "samples": samples}, headers=KEY)
    assert (r.status_code, r.json()) == (202, {"accepted": 10})
    assert app.hub.conn.execute("SELECT count(*) FROM activity_minutes WHERE moving = 1").fetchone()[0] == 5
    too_many = {"device_id": "radar-01", "samples": [{"at": AT, "moving": True}] * 501}
    _error(public.post("/api/v1/activity/batch", json=too_many, headers=KEY), 422, "invalid_body")


# ---------------------------------------------------------------- phone

def test_phone_calls_need_the_token(public):
    _error(public.post("/api/v1/phone/heartbeat"), 401, "unauthorized")
    _error(public.post("/api/v1/phone/heartbeat", headers={"Authorization": "Bearer nope"}), 401, "unauthorized")
    _error(public.post("/api/v1/phone/heartbeat", headers={"Authorization": f"Bearer {RADAR_KEY}"}), 401, "unauthorized")
    assert public.post("/api/v1/phone/heartbeat", headers=BEARER).status_code == 204
    assert public.post(f"/api/v1/phone/heartbeat?token={PHONE_TOKEN}").status_code == 204  # the web page's way


def test_heartbeat_and_push_token(public, app):
    assert public.post("/api/v1/phone/heartbeat", headers=BEARER, content=b"{}").status_code == 204
    assert app.hub.phone_online["phone-01"] is True
    r = public.post("/api/v1/phone/push-token", json={"expo_push_token": "ExponentPushToken[abc]"}, headers=BEARER)
    assert r.status_code == 204
    assert app.hub.conn.execute("SELECT push_token FROM devices WHERE id = 'phone-01'").fetchone()[0] == "ExponentPushToken[abc]"


def test_answer_flow_and_its_errors(public, app):
    public.post("/api/v1/fall-events", json={"device_id": "radar-01", "event_id": "radar-01-1", "at": AT}, headers=KEY)
    prompt_id = app.hub.open_run("e-01").prompt["prompt_id"]
    _error(public.post("/api/v1/incidents/inc-0001/answer", json={"prompt_id": prompt_id, "text": "I'm OK"}), 401, "unauthorized")
    _error(public.post("/api/v1/incidents/inc-0042/answer", json={"prompt_id": prompt_id, "text": "I'm OK"}, headers=BEARER),
           404, "not_found")
    _error(public.post("/api/v1/incidents/inc-0001/answer", json={"prompt_id": "p-old", "text": "I'm OK"}, headers=BEARER),
           409, "stale_prompt")
    _error(public.post("/api/v1/incidents/inc-0001/answer", json={"text": "I'm OK"}, headers=BEARER), 422, "invalid_body")
    r = public.post("/api/v1/incidents/inc-0001/answer",
                    json={"prompt_id": prompt_id, "text": "help me", "confidence": 0.88, "alternatives": ["help"], "source": "app"},
                    headers=BEARER)
    assert (r.status_code, r.json()) == (200, {"class": "help", "next_state": "escalated"})
    _error(public.post("/api/v1/incidents/inc-0001/answer", json={"prompt_id": prompt_id, "text": "I'm OK"}, headers=BEARER),
           409, "stale_prompt")


def test_health_and_home(public):
    r = public.get("/api/v1/health")
    assert r.status_code == 200 and r.json()["ok"] is True
    assert "Keplesafe server is running" in public.get("/").text
    assert public.get("/phone/").status_code == 503  # not built in the tests
    assert public.get("/phone?token=abc", follow_redirects=False).headers["location"] == "/phone/?token=abc"


def test_the_dashboard_routes_are_not_on_the_public_port(public):
    _error(public.get("/api/v1/incidents/open"), 404, "not_found")
    _error(public.get("/sim/"), 404, "not_found")
    assert public.get("/docs").status_code == 404
    assert public.get("/openapi.json").status_code == 404


def test_cors_lets_the_browser_app_call_the_public_port(public):
    r = public.options("/api/v1/phone/heartbeat", headers={
        "Origin": "http://localhost:8081", "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "authorization,content-type,x-requested-with"})
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] in ("*", "http://localhost:8081")


# ---------------------------------------------------------------- dashboard (local port)

def test_incident_view_and_resolve(public, local):
    public.post("/api/v1/fall-events", json={"device_id": "radar-01", "event_id": "radar-01-1", "at": AT}, headers=KEY)
    view = local.get("/api/v1/incidents/inc-0001").json()
    assert view["elder_name"] == "Mei Lin" and view["fall_at"] == AT and view["agent"] is None
    assert [t["kind"] for t in view["timeline"]] == ["detection", "question"]
    assert view["timeline"][0]["text"] == "Fall detected in the bedroom"
    _error(local.get("/api/v1/incidents/inc-0404"), 404, "not_found")
    _error(local.post("/api/v1/incidents/inc-0001/resolve", json={"resolution": "real_fall"}), 422, "invalid_body")
    _error(local.post("/api/v1/incidents/inc-0001/resolve", json={"resolution": "real_fall", "resolved_by": "  "}), 422,
           "invalid_body")
    _error(local.post("/api/v1/incidents/inc-0001/resolve", json={"resolution": "maybe", "resolved_by": "Amy"}), 422,
           "invalid_body")
    r = local.post("/api/v1/incidents/inc-0001/resolve", json={"resolution": "not_a_fall", "note": "Sat down hard.",
                                                                "resolved_by": "Amy"})
    assert r.status_code == 200
    assert (r.json()["state"], r.json()["outcome"], r.json()["resolution"]) == ("resolved", "open", "not_a_fall")
    assert r.json()["timeline"][-1]["text"] == "Resolved by Amy: not a fall. Sat down hard."
    _error(local.post("/api/v1/incidents/inc-0001/resolve", json={"resolution": "real_fall", "resolved_by": "Amy"}), 409,
           "not_open")
    assert local.get("/api/v1/incidents/open").json() == []


def test_try_it_pages(local):
    assert local.get("/docs").status_code == 200
    assert local.get("/docs/public").status_code == 200
    schema = local.get("/openapi-public.json").json()
    assert "/api/v1/fall-events" in schema["paths"] and "/api/v1/phone/stream" in schema["paths"]
    assert schema["servers"][0]["url"] == "http://127.0.0.1:8000"
    own = local.get("/openapi.json").json()
    assert "/api/v1/incidents/{incident_id}" in own["paths"]
    assert local.get("/", follow_redirects=False).headers["location"] == "/sim/"
    assert "API call simulator" in local.get("/sim/").text


# ---------------------------------------------------------------- the seed file

@pytest.mark.parametrize("change,needle", [
    (lambda s: s["elders"][0]["contacts"][0].update(phone="119"), "119 is never called"),
    (lambda s: s["elders"][0]["contacts"][0].update(phone="+886 119"), "119 is never called"),
    (lambda s: s["elders"][0]["devices"][1].update(token="CHANGE-ME"), "still has CHANGE-ME"),
    (lambda s: s["elders"][0]["devices"][0].update(room_id="r-99"), "room_id must be one of"),
    (lambda s: s["elders"][0]["rooms"][0].update(room_name="garage"), "room_name must be one of"),
    (lambda s: s["elders"][0]["contacts"].pop(0), "needs at least one contact with the role 'hospital'"),
    (lambda s: s["elders"][0]["devices"][1].update(token=RADAR_KEY), "same token as another device"),
    (lambda s: s.update(timers={"ask_timeout_s": 60, "ask_reminder_s": 90}), "ask_reminder_s must be"),
    (lambda s: s.update(timers={"nonsense_s": 1}), "unknown timer"),
])
def test_seed_mistakes_are_explained(tmp_path, change, needle):
    seed = json.loads(json.dumps(SEED))
    change(seed)
    with pytest.raises(SeedError, match=needle):
        load_seed(write_seed(tmp_path, seed))
