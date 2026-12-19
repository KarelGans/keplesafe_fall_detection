"""Recordings and staff decisions (decided 11 Dec): every recorded answer is kept on the server laptop, the
dashboard plays it, "not a fall" deletes them, and staff who listened can call for help themselves."""
from fastapi.testclient import TestClient

from keplesafe import messages as msg

from .conftest import PHONE_TOKEN
from .test_conversation import agent_rig, decision, prompt_of, wav_bytes  # noqa: F401  (agent_rig is a fixture)


def record(rig, seconds=4.0, speech=True, waited_s=1.5):
    p = prompt_of(rig)
    return rig.hub.audio_answer(rig.phone, p["incident_id"], p["prompt_id"], wav_bytes(seconds), seconds, "web",
                                speech=speech, waited_s=waited_s)


ASK_AGAIN = decision("continue", "unclear", "Did you fall? Please tell me what happened.", heard="mm")
CLOSE = decision("close", "ok", "Good. I will keep watching.", heard="I didn't fall, I'm not hurt", fell="no", hurt="no")


def test_every_recorded_answer_is_kept_and_the_dashboard_plays_it(agent_rig, app):
    rig = agent_rig(ASK_AGAIN)
    rig.fall()
    assert record(rig)[0] == 202
    inc = rig.incident()
    [rec] = inc["recordings"]
    assert rec["seconds"] == 4.0 and rec["speech"] is True and rec["url"] == f"/api/v1/recordings/{rec['id']}"
    answer = next(t for t in inc["timeline"] if t["kind"] == "answer")
    assert answer["text"] == "(recording, 4.0 s)" and answer["data"]["recording_id"] == rec["id"]
    assert answer["data"]["waited_s"] == 1.5
    assert (app.cfg.recordings_path / inc["id"]).is_dir()

    local = TestClient(app.local)
    r = local.get(rec["url"])
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav" and r.content == wav_bytes(4.0)
    assert local.get(f"/api/v1/incidents/{inc['id']}").json()["recordings"][0]["id"] == rec["id"]
    # never on the public port (the tunnel): the elder's voice stays on this laptop
    public = TestClient(app.public)
    assert public.get(rec["url"], params={"token": PHONE_TOKEN}).status_code == 404


def test_nobody_speaking_is_kept_too_and_marked(agent_rig):
    rig = agent_rig(ASK_AGAIN)
    rig.fall()
    record(rig, seconds=15.0, speech=False, waited_s=15.0)
    inc = rig.incident()
    assert inc["recordings"][0]["speech"] is False
    assert any(t["text"] == "(recording, 15.0 s, no voice heard)" for t in inc["timeline"])
    assert rig.hub.conversation.calls[0]["answer"]["speech"] is False


def test_not_a_fall_deletes_the_recordings_and_a_real_fall_keeps_them(agent_rig, app):
    rig = agent_rig(ASK_AGAIN, ASK_AGAIN, ASK_AGAIN)
    rig.fall()
    record(rig)
    record(rig)
    first = rig.incident()
    assert len(first["recordings"]) == 2
    assert app.hub.resolve(first["id"], "real_fall", "", "Amy") == 200
    assert len(rig.incident(first["id"])["recordings"]) == 2  # kept: a real fall

    rig.wait(30)
    rig.fall()
    record(rig)
    second = rig.incident()
    files = list((app.cfg.recordings_path / second["id"]).iterdir())
    assert len(files) == 1
    assert app.hub.resolve(second["id"], "not_a_fall", "", "Amy") == 200
    after = rig.incident(second["id"])
    assert after["recordings"] == [] and not (app.cfg.recordings_path / second["id"]).exists()
    assert any(t["text"] == "1 recording deleted: not a fall" for t in after["timeline"])
    assert TestClient(app.local).get(second["recordings"][0]["url"]).status_code == 404


def test_staff_can_label_an_incident_the_agent_closed(agent_rig, app):
    rig = agent_rig(CLOSE)
    rig.fall()
    record(rig)
    inc = rig.incident()
    assert inc["state"] == "closed" and len(inc["recordings"]) == 1
    r = TestClient(app.local).post(f"/api/v1/incidents/{inc['id']}/resolve",
                                   json={"resolution": "not_a_fall", "note": "sat down", "resolved_by": "Amy"})
    assert r.status_code == 200
    body = r.json()
    assert (body["state"], body["outcome"], body["resolution"]) == ("closed", "closed_ok", "not_a_fall")
    assert body["recordings"] == []
    assert any(t["text"] == "Labeled by Amy: not a fall. sat down" for t in body["timeline"])


def test_staff_who_listened_can_call_for_help_while_the_phone_is_still_asking(rig, app):
    rig.fall()
    r = TestClient(app.local).post(f"/api/v1/incidents/{rig.incident()['id']}/escalate",
                                   json={"escalated_by": "Amy", "note": "she sounds confused"})
    assert r.status_code == 200
    inc = r.json()
    assert (inc["state"], inc["outcome"]) == ("escalated", "escalated")
    assert {c["role"] for c in inc["calls"]} == {"hospital", "family"}
    assert rig.said()[-1] == msg.SAY["staff_escalate"]
    assert any(t["text"] == "Escalated: the care team (Amy) called for help: she sounds confused" for t in inc["timeline"])
    message = next(t["data"]["message"] for t in inc["timeline"] if t["kind"] == "call")
    assert "The care team (Amy) called for help: she sounds confused." in message


def test_in_agent_mode_staff_escalation_puts_the_family_through_and_the_agent_stays(agent_rig, app):
    app.cfg.conversation_companion = True  # off by default since 19 Dec; this test is about staying
    rig = agent_rig(ASK_AGAIN)
    rig.fall()
    status, _ = app.hub.escalate_by_staff(rig.incident()["id"], "Amy", "")
    assert status == 200
    run = rig.hub.open_run("e-01")
    assert run.state == "escalated" and run.companion
    family = next(t for t in rig.incident()["timeline"] if t["kind"] == "call" and t["data"]["role"] == "family")
    assert family["data"]["bridge"]


def test_staff_can_open_an_incident_the_agent_closed_and_call_for_help(agent_rig, app):
    rig = agent_rig(CLOSE)
    rig.fall()
    record(rig)
    inc = rig.incident()
    assert inc["state"] == "closed"
    rig.wait(30)  # the phone went back to watching
    status, _ = app.hub.escalate_by_staff(inc["id"], "Amy", "she said OK but sounds hurt")
    assert status == 200
    after = rig.incident(inc["id"])
    assert (after["state"], after["outcome"], after["closed_at"]) == ("escalated", "escalated", None)
    assert {c["role"] for c in after["calls"]} == {"hospital", "family"}
    assert any(t["text"] == "Opened again by Amy" for t in after["timeline"])
    assert rig.hub.open_run("e-01").incident_id == inc["id"]
    rig.drain()
    assert ("state", {"incident_id": inc["id"], "state": "escalated", "label": msg.LABEL["escalated"]}) in rig.events
    assert rig.said()[-1] == msg.SAY["staff_escalate"]


def test_what_staff_cannot_escalate(rig, app):
    rig.fall()
    first = rig.incident()["id"]
    rig.answer("help")
    assert app.hub.escalate_by_staff(first, "Amy", "")[0] == 409  # already escalated
    assert app.hub.escalate_by_staff("inc-9999", "Amy", "")[0] == 404
    local = TestClient(app.local)
    assert local.post(f"/api/v1/incidents/{first}/escalate", json={"escalated_by": " "}).status_code == 422
    app.hub.resolve(first, "real_fall", "", "Amy")
    assert app.hub.escalate_by_staff(first, "Amy", "")[0] == 409  # resolved


def test_an_answer_cut_short_is_still_kept_but_not_judged(agent_rig, app):
    rig = agent_rig(ASK_AGAIN)
    rig.fall()
    p = prompt_of(rig)
    app.hub.escalate_by_staff(p["incident_id"], "Amy", "")  # staff call for help while the phone records
    status, body = rig.hub.audio_answer(rig.phone, p["incident_id"], p["prompt_id"], wav_bytes(3.0), 3.0, "web",
                                        speech=True, waited_s=0.5)
    assert (status, body) == (202, {"received": True, "next_state": "escalated", "judged": False})
    inc = rig.incident()
    assert len(inc["recordings"]) == 1 and rig.hub.conversation.calls == []  # kept, never sent to the agent
    assert any(t["text"] == "(recording, 3.0 s; cut short by what happened next: kept, not judged)" for t in inc["timeline"])
    # a question that never asked for a recording, or an incident resolved as not a fall: refused
    assert rig.hub.audio_answer(rig.phone, p["incident_id"], "p-never", wav_bytes(), 1, "web")[0] == 409
    app.hub.resolve(p["incident_id"], "not_a_fall", "", "Amy")
    assert rig.hub.audio_answer(rig.phone, p["incident_id"], p["prompt_id"], wav_bytes(), 1, "web")[0] == 409
    assert rig.incident()["recordings"] == []
