"""After the agent calls for help it stays with the elder (decided 11 Dec): the family is put through to the
room phone so they can talk, the agent keeps quiet while they do, checks in before and after, tells the
elder how the calls are going and notes what it learns in the timeline. The agent is a scripted stand-in."""
import asyncio
import json
import time

import numpy as np
import pytest

from keplesafe import messages as msg
from keplesafe.voice import Voice

from .conftest import Rig
from .test_conversation import ScriptedAgent, audio, decision, prompt_of


@pytest.fixture(autouse=True)
def companion_on(cfg):
    """These tests are about the companion, which is off by default since 19 Dec (CONVERSATION_COMPANION)."""
    cfg.conversation_companion = True
    cfg.conversation_filler = True


class CompanionAgent(ScriptedAgent):
    """Decides with `decisions`, then keeps company with `visits` (None = OpenRouter failed)."""

    def __init__(self, cfg, decisions, visits):
        super().__init__(cfg, *decisions)
        self.visits, self.visit_calls = list(visits), []

    async def companion_turn(self, history, answer, context):
        self.visit_calls.append({"history": list(history), "answer": answer, "context": context})
        result = self.visits.pop(0) if self.visits else None
        if result is None:
            self.last_error = "HTTP 503: down"
        return result


def visit(action="stay", reply="I am here with you. How do you feel now?", heard="", notes="", severity="high",
          expects=True):
    return {"heard": heard, "notes": notes, "severity": severity, "action": action, "reply": reply,
            "expects_answer": expects, "latency_ms": 900}


HELP = decision("call_hospital_and_family", "needs_help", "I am calling the hospital and your daughter. I am staying with you.",
                heard="help my back hurts", severity="high", pain="yes", fell="yes")
FINE = decision("call_family", "fell_but_ok", "I am calling your daughter so you can talk to her. I will stay with you.",
                heard="I fell but I'm fine and I'm up", severity="low", fell="yes", hurt="no", can_get_up="yes")


@pytest.fixture
def companion_rig(app, clock):
    def make(decisions, visits=(), answer_calls=True):
        app.hub.conversation = CompanionAgent(app.cfg, decisions, visits)
        app.hub.agent_mode = True
        app.hub.caller.set_mode("answer" if answer_calls else "nobody")
        return Rig(app, clock)
    return make


def sent(rig, event):
    rig.drain()
    return [d for e, d in rig.events if e == event]


def texts(rig):
    return [t["text"] for t in rig.incident()["timeline"]]


def test_help_puts_the_family_through_and_the_agent_waits_its_turn(companion_rig):
    rig = companion_rig([HELP], [visit(), visit(heard="it hurts in my lower back", notes="pain in the lower back",
                                            reply="Thank you. Help is coming. Stay still.", expects=False)])
    rig.fall()
    audio(rig)
    inc = rig.incident()
    assert inc["state"] == "escalated" and {c["role"] for c in inc["calls"]} == {"hospital", "family"}
    family = next(t for t in inc["timeline"] if t["kind"] == "call" and t["data"]["role"] == "family")
    assert family["data"]["bridge"] and family["text"].endswith("to put them through to the room phone")
    assert "I am putting you through to the phone in their room" in family["data"]["message"]
    hospital = next(t for t in inc["timeline"] if t["kind"] == "call" and t["data"]["role"] == "hospital")
    assert not hospital["data"]["bridge"] and "Please check on them now" in hospital["data"]["message"]
    run = rig.hub.open_run("e-01")
    assert run.companion and list(run.timers) == ["companion"]

    rig.wait(5)  # both calls are answered; the family is put through
    talk = sent(rig, "talk")[-1]
    assert talk["state"] == "talking" and talk["with"] == "Lin Hui (daughter)" and talk["simulated"]
    assert talk["say"] == "Your daughter, Lin Hui, is on the line now. You can talk to each other through this phone."
    assert msg.SAY["help_connected"] not in rig.said()  # the agent tells them itself, later
    assert any("is put through to the room phone and talks with Mei Lin" in t for t in texts(rig))

    rig.wait(30)  # past the first check-in: the agent stays quiet while the family talks
    assert rig.hub.conversation.visit_calls == []
    rig.wait(10)  # the family hangs up after 40 s
    assert sent(rig, "talk")[-1]["state"] == "ended"
    assert any(t.startswith("Lin Hui (daughter) hung up after talking for 40 seconds") for t in texts(rig))
    rig.wait(3)
    first = rig.hub.conversation.visit_calls[0]
    assert first["answer"]["check_in"]
    calls = " | ".join(first["context"]["calls"])
    assert "their daughter: talked with the elder for 40 seconds and has hung up" in calls
    assert "the hospital line: answered and has the alert" in calls
    assert "just finished talking" in first["context"]["news"][0]
    assert first["context"]["help"] == "the hospital and the family"
    p = prompt_of(rig)
    assert p["answer_with"] == "audio" and p["say"] == "I am here with you. How do you feel now?" and p["state"] == "escalated"

    audio(rig)  # the elder answers the check-in
    second = rig.hub.conversation.visit_calls[1]
    assert second["answer"]["wav"][:4] == b"RIFF" and not second["answer"].get("check_in")
    assert rig.said()[-1] == "Thank you. Help is coming. Stay still."
    assert any(t.startswith('Heard "it hurts in my lower back". Noted: pain in the lower back') for t in texts(rig))
    run = rig.hub.open_run("e-01")
    assert run.prompt is None and list(run.timers) == ["companion"] and run.notes == ["pain in the lower back"]
    assert rig.incident()["agent"]["notes"] == ["pain in the lower back"]


def test_family_only_the_agent_says_goodbye_after_the_family_talked(companion_rig):
    rig = companion_rig([FINE], [visit(action="goodbye", heard="", reply="I'm glad. Rest now.", expects=False)])
    rig.fall()
    audio(rig)
    inc = rig.incident()
    assert (inc["state"], inc["outcome"]) == ("closed", "family_only") and [c["role"] for c in inc["calls"]] == ["family"]
    assert "The hospital was not called" in next(t["data"]["message"] for t in inc["timeline"] if t["kind"] == "call")
    assert rig.hub.open_run("e-01").companion  # the incident is decided, but the agent stays
    assert rig.hub.elder_status("e-01") == "ok"  # not an emergency on the dashboard
    rig.wait(48)
    assert rig.hub.open_run("e-01") is None
    assert rig.said()[-1] == "I'm glad. Rest now."
    assert any(t == "The agent stops keeping them company: their family has talked with them and they say they are fine"
               for t in texts(rig))
    rig.wait(20)
    assert sent(rig, "clear")


def test_no_goodbye_before_the_family_has_talked_with_them(companion_rig):
    rig = companion_rig([FINE], [visit(action="goodbye", reply="Goodbye.", expects=False)], answer_calls=False)
    rig.fall()
    audio(rig)
    rig.wait(11)
    assert rig.hub.open_run("e-01").companion
    assert any(t == "The server changed the agent's choice: goodbye before the family had talked with them" for t in texts(rig))


def test_two_unanswered_check_ins_call_the_hospital_when_only_the_family_was_called(companion_rig):
    rig = companion_rig([FINE], [visit(), visit(), visit()], answer_calls=False)
    rig.fall()
    audio(rig)
    rig.wait(11)  # first check-in: a question
    assert prompt_of(rig)["answer_with"] == "audio"
    rig.wait(66)  # no recording arrives: silence
    assert rig.state() == "closed"
    rig.wait(66)  # silence again
    inc = rig.incident()
    assert (inc["state"], inc["outcome"]) == ("escalated", "escalated")
    assert any(c["role"] == "hospital" for c in inc["calls"])
    assert "I am calling the hospital now, to be safe. Please stay still. I am here with you." in rig.said()
    assert rig.hub.open_run("e-01").companion  # still with them


def test_another_fall_while_help_is_coming_is_never_silent(rig):
    rig.fall()
    rig.answer("help")
    assert rig.state() == "escalated"
    rig.wait(1)
    rig.fall()
    assert rig.said()[-1] == msg.SAY["fell_again_help_coming"]


def test_another_fall_makes_the_agent_ask_about_it_at_once(companion_rig):
    rig = companion_rig([HELP], [visit(reply="Did you fall again? Are you hurt?")], answer_calls=False)
    rig.fall()
    audio(rig)
    rig.wait(2)
    rig.fall()
    rig.wait(0.5)
    context = rig.hub.conversation.visit_calls[0]["context"]
    assert "another fall" in context["news"][0]
    assert prompt_of(rig)["say"] == "Did you fall again? Are you hurt?"


def test_typed_answers_reach_the_agent_while_it_keeps_company(companion_rig):
    rig = companion_rig([HELP], [visit(), visit(expects=False)], answer_calls=False)
    rig.fall()
    audio(rig)
    rig.wait(11)
    status, _ = rig.answer("my back hurts")
    assert status == 200
    assert rig.hub.conversation.visit_calls[-1]["answer"] == {"text": "my back hurts"}


def test_when_the_agent_fails_the_phone_says_a_fixed_sentence_and_it_stops_after_three(companion_rig):
    rig = companion_rig([HELP], [None, None, None])
    rig.fall()
    audio(rig)
    rig.wait(48)  # the family talks for 40 s, then the first check-in fails
    assert msg.SAY["help_connected"] in rig.said()
    rig.wait(85)
    run = rig.hub.open_run("e-01")
    assert run is not None and not run.companion and run.state == "escalated"  # staff still resolve it
    assert any(t == "The agent stops keeping them company: the conversation agent failed 3 times" for t in texts(rig))


def test_when_nobody_is_reached_the_alarm_takes_over_from_the_agent(companion_rig):
    rig = companion_rig([HELP], [visit()] * 5, answer_calls=False)
    rig.fall()
    audio(rig)
    rig.wait(30)  # 3 tries per number, 5 s each, with 2 s and 4 s between
    assert sent(rig, "alarm")
    run = rig.hub.open_run("e-01")
    assert not run.companion and run.prompt is None and not run.timers
    assert any(t == "The agent stops keeping them company: nobody could be reached, so the phone sounds its alarm"
               for t in texts(rig))


def test_resolving_ends_it_even_while_the_family_talks(companion_rig, app):
    rig = companion_rig([HELP], [visit()])
    rig.fall()
    audio(rig)
    rig.wait(6)
    assert ("talk", {"incident_id": rig.incident()["id"], "state": "talking", "simulated": True,
                     "with": "Lin Hui (daughter)"}) in rig.hub.catch_up("e-01")
    assert app.hub.resolve(rig.incident()["id"], "real_fall", "", "staff") == 200
    rig.wait(60)
    assert rig.hub.open_run("e-01") is None and rig.hub.conversation.visit_calls == []
    assert any(t.startswith("Lin Hui (daughter) hung up after talking for") for t in texts(rig))


def test_the_agent_is_never_sent_a_name_or_a_number(companion_rig):
    rig = companion_rig([HELP], [visit()], answer_calls=False)
    rig.fall()
    audio(rig)
    rig.wait(11)
    context = json.dumps(rig.hub.conversation.visit_calls[0]["context"])
    for secret in ("Lin Hui", "Mei Lin", "+886", "Daxue"):
        assert secret not in context
    assert "their daughter" in context


def test_a_sentence_the_phone_waits_for_goes_before_the_prepared_ones():
    order = []

    class FakeKokoro:
        def create(self, text, voice, speed, lang):
            time.sleep(0.05)
            order.append(text)
            return np.zeros(2400, dtype=np.float32), 24000

    v = Voice()
    v._kokoro = FakeKokoro()

    async def main():
        for i in range(8):
            v.prefetch(f"fixed sentence {i}")
        await asyncio.sleep(0)  # the eight are queued
        return await v.wav("the agent's question")

    assert asyncio.run(main())[:4] == b"RIFF"
    assert order.index("the agent's question") <= 2  # not ninth


def test_when_the_agent_calls_the_hospital_its_reason_goes_into_the_call(companion_rig):
    worse = {**visit(action="call_hospital", reply="I am calling the hospital now. Please stay still.", expects=False),
             "reason": "they say they can stand but have not moved"}
    rig = companion_rig([FINE], [worse], answer_calls=False)
    rig.fall()
    audio(rig)
    rig.wait(11)
    inc = rig.incident()
    assert inc["state"] == "escalated"
    message = next(t["data"]["message"] for t in inc["timeline"]
                   if t["kind"] == "call" and t["data"]["role"] == "hospital" and t["data"].get("message"))
    assert "They say they can stand but have not moved." in message
    assert any(t.startswith("Escalated: they say they can stand but have not moved; the hospital is called now") for t in texts(rig))


def test_the_agents_words_use_straight_quotes():
    from keplesafe.conversation import ConversationAgent
    out = ConversationAgent.validate_companion({"action": "stay", "reply": "I’m here — help is coming.",
                                                "notes": "hip pain.", "expects_answer": False})
    assert out["reply"] == "I'm here, help is coming."
    assert out["notes"] == "hip pain"
