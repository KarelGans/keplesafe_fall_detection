"""FAMILY_CALLS=false (the demo, decided 18 Dec): nobody in the family is called or put through to the room
phone. A fall closes (not a fall; or fell but not hurt, flagged for the care team) or calls the hospital line."""
import dataclasses

import pytest
from fastapi.testclient import TestClient

from keplesafe import messages as msg
from keplesafe.__main__ import build
from keplesafe.conversation import ConversationAgent, check_certainty

from .conftest import Rig
from .test_companion import CompanionAgent, visit
from .test_conversation import ScriptedAgent, audio, decision


@pytest.fixture
def nofam(cfg, clock):
    a = build(dataclasses.replace(cfg, family_calls=False), clock=clock)
    a.hub.start()
    yield a
    a.hub.conn.close()


@pytest.fixture
def rig(nofam, clock):
    return Rig(nofam, clock)


def no_family_words(rig):
    for sentence in rig.said():
        assert "family" not in sentence.lower() and "daughter" not in sentence.lower(), sentence


def labels(rig):
    rig.drain()
    return [d["label"] for e, d in rig.events if e == "state"]


# ---------------------------------------------------------------- the fixed rules


def test_help_calls_only_the_hospital(rig):
    rig.fall()
    rig.answer("help me")
    inc = rig.incident()
    assert (inc["state"], inc["outcome"]) == ("escalated", "escalated")
    assert [c["role"] for c in inc["calls"]] == ["hospital"]
    assert rig.said()[-1] == msg.SAY_NO_FAMILY["escalate"]
    assert labels(rig)[-1] == "Calling the hospital"
    rig.wait(6)
    assert rig.incident()["calls"][0]["status"] == "completed"
    assert msg.SAY["help_connected"] in rig.said()
    no_family_words(rig)


def test_fell_but_got_up_closes_without_a_call_and_is_flagged(rig):
    rig.fall()
    rig.answer("I fell but I'm OK")
    rig.answer("yes")
    rig.moving = True
    rig.wait(4)
    inc = rig.incident()
    assert (inc["state"], inc["outcome"]) == ("closed", "family_only")  # a fall handled without the hospital
    assert inc["flags"] == ["fell_not_hurt"]
    assert inc["calls"] == []
    assert rig.said()[-1] == msg.SAY_NO_FAMILY["family_only"]
    assert any("closed without a call" in t["text"] for t in inc["timeline"])
    no_family_words(rig)


def test_ok_without_movement_twice_closes_flagged_without_a_call(rig):
    rig.fall()
    rig.answer("I'm OK")
    rig.wait(61)  # no movement: asked again
    assert rig.said()[-1] == msg.SAY["ask_no_movement"]
    rig.answer("I'm OK")
    rig.wait(61)
    inc = rig.incident()
    assert (inc["state"], inc["outcome"]) == ("closed", "family_only")
    assert inc["flags"] == ["ok_without_movement"] and inc["calls"] == []
    no_family_words(rig)


def test_staff_calling_for_help_calls_only_the_hospital(rig):
    rig.fall()
    status, _ = rig.hub.escalate_by_staff("inc-0001", "Amy", "sounds hurt")
    assert status == 200
    inc = rig.incident()
    assert [c["role"] for c in inc["calls"]] == ["hospital"]
    assert rig.said()[-1] == msg.SAY_NO_FAMILY["staff_escalate"]


# ---------------------------------------------------------------- the conversation agent


@pytest.fixture
def agent_rig(nofam, clock):
    def make(*decisions, visits=None):
        nofam.hub.conversation = (CompanionAgent(nofam.cfg, decisions, visits) if visits is not None
                                  else ScriptedAgent(nofam.cfg, *decisions))
        nofam.hub.agent_mode = True
        return Rig(nofam, clock)
    return make


def test_the_agent_closes_a_fall_without_injury_without_calling_anyone(agent_rig):
    rig = agent_rig(decision("call_family", "fell_but_ok", "I am glad you are not hurt. The care team will be told.",
                             heard="I fell but I'm fine, I'm up", fell="yes", hurt="no", can_get_up="yes"))
    rig.fall()
    audio(rig)
    inc = rig.incident()
    assert (inc["state"], inc["outcome"]) == ("closed", "family_only")
    assert inc["flags"] == ["fell_not_hurt"] and inc["calls"] == []
    assert "I am glad you are not hurt. The care team will be told." in rig.said()
    assert rig.hub.open_run("e-01") is None  # nobody to wait for: the agent does not stay
    assert any("they fell but are not hurt" in t["text"] for t in inc["timeline"])


def test_the_agent_calling_for_help_calls_only_the_hospital_and_stays(agent_rig):
    rig = agent_rig(decision("call_hospital_and_family", "needs_help", "I am calling the hospital now. I am staying with you.",
                             heard="help my hip hurts", severity="high", fell="yes", hurt="yes"),
                    visits=[visit(reply="The hospital knows. How do you feel?")])
    rig.hub.cfg.conversation_companion = True  # off by default since 19 Dec; this test is about its check-ins
    rig.fall()
    audio(rig)
    inc = rig.incident()
    assert inc["state"] == "escalated"
    assert [c["role"] for c in inc["calls"]] == ["hospital"]
    rig.wait(12)  # the call connects; the agent checks in, and nobody is ever put through to the phone
    rig.drain()
    assert not [d for e, d in rig.events if e == "talk"]
    context = rig.hub.conversation.visit_calls[0]["context"]
    assert context["help"] == "the hospital line"
    assert all("hospital" in c for c in context["calls"])


def test_the_last_turn_calls_the_hospital_without_the_family(agent_rig):
    r = check_certainty({"action": "close", "fell": "unknown", "hurt": "unknown", "can_get_up": "unknown"},
                        {}, last_turn=True, family=False)
    assert r["action"] == "call_hospital_and_family" and r["reply"] == msg.SAY_NO_FAMILY["undecided"]


def test_the_model_gets_the_actions_without_the_family(nofam):
    agent = ConversationAgent(nofam.cfg)
    system = agent.messages([], {"text": "help"}, {"turn": 1, "max_turns": 6, "seconds_since_fall": 5, "moved": False,
                                                   "radar_online": True, "known": {}})[0]["content"]
    assert '"close_fell"' in system and '"call_hospital"' in system and "call_family" not in system
    companion = agent.companion_messages([], {"note": "check in"}, {
        "check_in": 1, "max": 12, "seconds_since_fall": 30, "seconds_since_help": 10, "help": "the hospital line",
        "calls": [], "moved": False, "radar_online": True})[0]["content"]
    assert "put through" not in companion and "Never mention their family" in companion
    # its answers are mapped to what the hub knows; old names still work
    base = {"assessment": "fell_but_ok", "reply": "OK."}
    assert ConversationAgent.validate({**base, "action": "close_fell"}, family=False)["action"] == "call_family"
    assert ConversationAgent.validate({**base, "action": "call_hospital"}, family=False)["action"] == "call_hospital_and_family"
    assert ConversationAgent.validate({**base, "action": "call_family"}, family=False)["action"] == "call_family"
    assert ConversationAgent.validate({**base, "action": "close_fell"}) is None  # unknown with the family on


def test_the_dashboard_can_read_the_setting(nofam, cfg, clock):
    assert TestClient(nofam.local).get("/api/v1/settings").json()["family_calls"] is False
    with_family = build(cfg, clock=clock)
    try:
        assert TestClient(with_family.local).get("/api/v1/settings").json()["family_calls"] is True
    finally:
        with_family.hub.conn.close()
