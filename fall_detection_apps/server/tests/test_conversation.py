"""The conversation agent mode: the agent talks with the elder and decides (decided 11 Dec). The agent is
replaced by a scripted stand-in, so each test says exactly what it "concludes"."""
import base64
import dataclasses
import io
import json
import wave

import httpx
import pytest
from fastapi.testclient import TestClient

from keplesafe import messages as msg
from keplesafe.config import Config, is_free_model
from keplesafe.conversation import ConversationAgent

from .conftest import PHONE_TOKEN, Rig


def wav_bytes(seconds=1.0) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * int(16000 * seconds))
    return buf.getvalue()


def decision(action, assessment="ok", reply="OK.", heard="", severity="none", pain="unknown", can_get_up="unknown",
             fell="unknown", hurt=None):
    hurt = hurt or pain
    return {"heard": heard, "assessment": assessment, "severity": severity, "pain": hurt, "hurt": hurt, "fell": fell,
            "can_get_up": can_get_up, "action": action, "reply": reply, "latency_ms": 1234}


class ScriptedAgent:
    """Answers each turn with the next scripted decision (None = OpenRouter failed)."""

    def __init__(self, cfg, *decisions):
        self.cfg, self.decisions, self.calls = cfg, list(decisions), []
        self.enabled, self.model, self.last_error, self.last_ms = True, "nvidia/test:free", None, None

    async def turn(self, history, answer, context):
        self.calls.append({"history": list(history), "answer": answer, "context": context})
        result = self.decisions.pop(0) if self.decisions else None
        if result is None:
            self.last_error = "HTTP 503: down"
        return result


@pytest.fixture
def agent_rig(app, clock):
    def make(*decisions):
        app.hub.conversation = ScriptedAgent(app.cfg, *decisions)
        app.hub.agent_mode = True
        return Rig(app, clock)
    return make


def prompt_of(rig):
    return rig.hub.open_run("e-01").prompt


def audio(rig, seconds=4.0):
    p = prompt_of(rig)
    return rig.hub.audio_answer(rig.phone, p["incident_id"], p["prompt_id"], wav_bytes(), seconds, "app")


def test_a_fall_asks_for_a_recorded_answer(agent_rig):
    rig = agent_rig()
    rig.fall()
    p = prompt_of(rig)
    assert p["answer_with"] == "audio" and p["say"] == msg.SAY["ask_first"]
    # wait up to 15 s for a voice, then record until 2 s of quiet, at most 15 s of talking (decided 11 Dec)
    assert (p["listen_s"], p["talk_s"], p["end_silence_s"]) == (15, 15, 2.0)
    assert list(rig.hub.open_run("e-01").timers) == ["reply_wait"]


def test_help_in_the_recording_calls_hospital_and_family(agent_rig):
    rig = agent_rig(decision("call_hospital_and_family", "needs_help", "I am calling the hospital and your family. Stay still.",
                             heard="help me my hip hurts", severity="high", pain="yes", can_get_up="no"))
    rig.fall()
    assert audio(rig) == (202, {"received": True, "next_state": "escalated", "judged": True})
    inc = rig.incident()
    assert (inc["state"], inc["outcome"]) == ("escalated", "escalated")
    assert {c["role"] for c in inc["calls"]} == {"hospital", "family"}
    assert "I am calling the hospital and your family. Stay still." in rig.said()
    assert inc["agent"]["pain"] == "yes" and inc["agent"]["can_get_up"] == "no"
    kinds = [t["kind"] for t in inc["timeline"]]
    assert kinds[:4] == ["detection", "question", "answer", "agent"]
    message = next(t["data"]["message"] for t in inc["timeline"] if t["kind"] == "call")
    assert "They told the phone they need help or are hurt." in message
    sent = rig.hub.conversation.calls[0]
    assert sent["answer"]["wav"][:4] == b"RIFF" and sent["context"]["turn"] == 1


def test_ok_closes_without_a_movement_check(agent_rig):
    rig = agent_rig(decision("close", "ok", "I'm glad you're OK. I will keep watching over you.", heard="I didn't fall, I'm not hurt",
                             fell="no", hurt="no"))
    rig.fall()
    audio(rig)
    inc = rig.incident()
    assert (inc["state"], inc["outcome"]) == ("closed", "closed_ok") and inc["calls"] == []
    assert rig.said()[-1] == "I'm glad you're OK. I will keep watching over you."


def test_fell_but_fine_calls_only_the_family(agent_rig):
    rig = agent_rig(decision("call_family", "fell_but_ok", "I will let your family know.", severity="low", pain="no",
                             can_get_up="yes", heard="I fell but I'm fine", fell="yes"))
    rig.fall()
    audio(rig)
    inc = rig.incident()
    assert (inc["state"], inc["outcome"]) == ("closed", "family_only")
    assert [c["role"] for c in inc["calls"]] == ["family"]
    message = next(t["data"]["message"] for t in inc["timeline"] if t["kind"] == "call")
    assert "They told the phone they are not hurt" in message and "The hospital was not called" in message


def test_the_agent_asks_a_follow_up_with_the_conversation_so_far(agent_rig):
    rig = agent_rig(decision("continue", "unclear", "Did you fall? Please say yes or no.", heard="mm what"),
                    decision("close", "ok", "Good. I will keep watching.", heard="no I did not fall, not hurt", fell="no", hurt="no"))
    rig.fall()
    audio(rig)
    p = prompt_of(rig)
    assert p["say"] == "Did you fall? Please say yes or no." and p["answer_with"] == "audio"
    audio(rig)
    second = rig.hub.conversation.calls[1]
    assert [h["role"] for h in second["history"]] == ["phone", "elder", "phone"]
    assert second["history"][1]["text"] == "mm what" and second["context"]["turn"] == 2
    assert rig.state() == "closed"


def test_typed_answers_go_to_the_agent_too(agent_rig):
    rig = agent_rig(decision("call_hospital_and_family", "needs_help", "Calling for help now.", severity="high"))
    rig.fall()
    status, body = rig.answer("help")
    assert status == 200 and body["next_state"] == "escalated"
    assert rig.hub.conversation.calls[0]["answer"] == {"text": "help"}


def test_no_recording_from_the_phone_is_a_turn_the_agent_decides(agent_rig):
    rig = agent_rig(decision("call_hospital_and_family", "no_response", "I am calling for help.", severity="high"))
    rig.fall()
    rig.wait(64)
    assert rig.state() == "asking"  # still waiting: up to 15 s for a voice and 15 s of talking
    rig.wait(2)  # 8 s speaking + 15 s waiting + 15 s talking + 2 s quiet + 25 s grace
    assert rig.state() == "escalated"
    assert "No recording arrived" in rig.hub.conversation.calls[0]["answer"]["note"]
    assert any(t["text"] == "(no recording arrived from the phone)" for t in rig.incident()["timeline"])


def test_when_openrouter_fails_the_fixed_rules_take_over(agent_rig):
    rig = agent_rig(None)
    rig.fall()
    audio(rig)
    run = rig.hub.open_run("e-01")
    assert run.mode == "rules" and run.state == "asking" and "answer_with" not in run.prompt
    assert sorted(run.timers) == ["reminder", "timeout"]
    assert any("the fixed rules take over" in t["text"] for t in rig.incident()["timeline"])
    rig.answer("help")  # the keyword rules now decide
    assert rig.state() == "escalated"


def test_an_agent_that_never_decides_calls_for_help_after_the_last_turn(agent_rig, app):
    rig = agent_rig(*[decision("continue", "unclear", "Can you say that again?")] * 6)
    rig.fall()
    for _ in range(app.cfg.conversation_max_turns):
        audio(rig)
    assert rig.state() == "escalated"
    turns = app.cfg.conversation_max_turns
    assert any(t["text"].startswith(f"The agent had not decided after {turns} turns") for t in rig.incident()["timeline"])


def test_the_radar_going_quiet_is_left_to_the_agent(agent_rig):
    rig = agent_rig()
    rig.fall()
    rig.radar_on = False
    rig.wait(12)
    assert rig.state() == "asking"  # no automatic escalation in agent mode
    assert any("stopped sending" in t["text"] for t in rig.incident()["timeline"])


def test_audio_errors(agent_rig, app):
    rig = agent_rig(decision("close", "ok", "OK."))
    rig.fall()
    p = prompt_of(rig)
    assert rig.hub.audio_answer(rig.phone, p["incident_id"], "p-old", wav_bytes(), 1, "app")[0] == 409
    api = TestClient(app.public)
    bearer = {"Authorization": f"Bearer {PHONE_TOKEN}"}
    url = f"/api/v1/incidents/{p['incident_id']}/audio"
    r = api.post(url, json={"prompt_id": p["prompt_id"], "wav_base64": base64.b64encode(b"not a wav file").decode()}, headers=bearer)
    assert r.status_code == 422 and "WAV" in r.json()["error"]["message"]
    r = api.post(url, json={"prompt_id": p["prompt_id"], "wav_base64": "@@@@not-base64"}, headers=bearer)
    assert r.status_code == 422
    r = api.post(url, json={"prompt_id": p["prompt_id"], "wav_base64": base64.b64encode(wav_bytes()).decode(), "seconds": 3},
                 headers=bearer)
    # Over HTTP the agent judges it in the background; the decision reaches the phone as events.
    assert (r.status_code, r.json()) == (202, {"received": True, "next_state": "asking", "judged": True})
    assert api.post(url, json={"prompt_id": p["prompt_id"], "wav_base64": base64.b64encode(wav_bytes()).decode()}).status_code == 401


def test_rules_mode_refuses_recordings(app, clock):
    rig = Rig(app, clock)
    rig.fall()
    p = prompt_of(rig)
    assert "answer_with" not in p
    assert rig.hub.audio_answer(rig.phone, p["incident_id"], p["prompt_id"], wav_bytes(), 1, "app")[0] == 409


# ---------------------------------------------------------------- the real agent class, with a fake OpenRouter

def test_what_the_agent_sends_and_how_it_reads_the_reply(cfg):
    seen = []

    def openrouter(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        reply = {"heard": "help", "assessment": "needs_help", "severity": "high", "pain": "yes", "can_get_up": "no",
                 "action": "call_hospital_and_family", "reply": "Calling for help."}
        return httpx.Response(200, json={"choices": [{"message": {"content": "```json\n" + json.dumps(reply) + "\n```"}}]})

    c = dataclasses.replace(cfg, conversation_agent_enabled=True, openrouter_api_key="k",
                            openrouter_model_conversation="nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free")
    agent = ConversationAgent(c, transport=httpx.MockTransport(openrouter))
    import asyncio
    out = asyncio.run(agent.turn([{"role": "phone", "text": "Are you OK?"}], {"wav": wav_bytes(), "seconds": 4},
                                 {"turn": 5, "max_turns": 5, "seconds_since_fall": 20, "moved": False, "radar_online": True}))
    assert out["action"] == "call_hospital_and_family" and out["pain"] == "yes"
    body = seen[0]
    assert body["model"].endswith(":free")
    last = body["messages"][-1]["content"]
    assert last[1]["type"] == "input_audio" and last[1]["input_audio"]["format"] == "wav"
    assert "the last turn: decide now" in last[0]["text"]
    assert body["messages"][1] == {"role": "assistant", "content": "Are you OK?"}
    assert "Mei Lin" not in json.dumps(body) and "Daxue" not in json.dumps(body)


def test_only_free_models_are_used():
    assert is_free_model("nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free")
    assert not is_free_model("nvidia/nemotron-3-super") and not is_free_model("")
    paid = Config(conversation_agent_enabled=True, openrouter_api_key="k", openrouter_model_conversation="openai/gpt-x",
                  openrouter_model_analyst="nvidia/big")
    assert paid.conversation_configured is False and paid.analyst_configured is False


# ---------------------------------------------------------------- verifying with certainty (11 Dec)

def test_hello_can_you_hear_me_does_not_close_it(agent_rig):
    """The agent wanted to close after a greeting: the server makes it ask what happened first."""
    rig = agent_rig(decision("close", "ok", "You're okay.", heard="Hello, can you hear me?"))
    rig.fall()
    audio(rig)
    run = rig.hub.open_run("e-01")
    assert run.state == "asking" and run.prompt["say"].startswith("I want to be sure you are safe. Did you fall")
    assert any(t["text"].startswith("Not certain yet") for t in rig.incident()["timeline"])


def test_facts_add_up_over_the_turns(agent_rig):
    rig = agent_rig(decision("continue", "ok", "Are you hurt anywhere?", heard="No, I didn't fall", fell="no"),
                    decision("close", "ok", "Good. I will keep watching over you.", heard="No, I'm not hurt", hurt="no"))
    rig.fall()
    audio(rig)
    audio(rig)
    assert rig.hub.conversation.calls[1]["context"]["known"] == {"fell": "no", "hurt": "unknown", "can_get_up": "unknown"}
    assert rig.incident()["outcome"] == "closed_ok"


def test_family_only_needs_all_three_answers(agent_rig):
    rig = agent_rig(decision("call_family", "fell_but_ok", "I'll tell your family.", fell="yes", hurt="no"))
    rig.fall()
    audio(rig)
    assert rig.state() == "asking" and rig.hub.open_run("e-01").prompt["say"] == "Can you get up by yourself?"


def test_still_uncertain_on_the_last_turn_calls_for_help(agent_rig, app):
    turns = app.cfg.conversation_max_turns
    rig = agent_rig(*[decision("continue", "unclear", "Did you fall?")] * (turns - 1), decision("close", "ok", "Bye."))
    rig.fall()
    for _ in range(turns):
        audio(rig)
    inc = rig.incident()
    assert inc["state"] == "escalated"
    assert any(t["text"] == "Still not certain on the last turn: calling for help" for t in inc["timeline"])
