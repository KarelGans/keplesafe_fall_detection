"""Shorter conversations on the phone (19 Dec, branch phone_revision): no "One moment, please." while the agent
thinks, short questions that ask two facts at once, at most 3 answers, and no staying with the elder once the agent
has decided: the phone says the decision and goes quiet."""
from keplesafe import messages as msg
from keplesafe.config import Config
from keplesafe.conversation import check_certainty, decision_prompt

from .test_conversation import agent_rig, audio, decision  # noqa: F401  (agent_rig is a fixture)

HELP = decision("call_hospital_and_family", "needs_help", "I am calling the hospital now. Please stay still.",
                heard="help my hip hurts", severity="high", fell="yes", hurt="yes")


def test_the_new_defaults():
    c = Config()
    assert (c.conversation_filler, c.conversation_companion) == (False, False)
    assert (c.conversation_max_turns, c.conversation_listen_s, c.conversation_end_silence_s) == (3, 10, 1.5)


def test_the_first_question_is_short_and_asks_two_facts(agent_rig):
    rig = agent_rig(HELP)
    rig.fall()
    assert rig.said() == ["Possible fall detected. Did you fall? Are you hurt?"]


def test_the_phone_waits_quietly_while_the_agent_thinks(agent_rig):
    rig = agent_rig(HELP)
    rig.fall()
    audio(rig)
    assert "One moment, please." not in rig.said()


def test_after_calling_the_hospital_the_phone_goes_quiet(agent_rig):
    rig = agent_rig(HELP)
    rig.fall()
    audio(rig)
    assert rig.state() == "escalated"
    run = rig.hub.open_run("e-01")
    assert not run.companion and "companion" not in run.timers
    said = rig.said()
    assert said[-1] == "I am calling the hospital now. Please stay still."
    rig.wait(120)  # no check-ins: only "help is on the way" once, when the hospital answers, and no questions
    assert rig.said()[len(said):] == [msg.SAY["help_connected"]]
    rig.drain()
    assert not [d for e, d in rig.events if e == "prompt" and d["say"] != msg.SAY["agent_first"]]
    assert rig.hub.open_run("e-01").prompt is None


def test_a_fall_without_injury_closes_without_more_questions(agent_rig):
    rig = agent_rig(decision("call_family", "fell_but_ok", "I'm glad you're not hurt; the care team will know.",
                             fell="yes", hurt="no", can_get_up="yes"))
    rig.hub.cfg.family_calls = False
    rig.fall()
    audio(rig)
    assert rig.state() == "closed"
    said = rig.said()
    rig.wait(60)
    assert rig.said() == said


def test_the_follow_up_asks_every_missing_fact_at_once():
    r = check_certainty({"action": "call_family", "fell": "yes", "hurt": "unknown", "can_get_up": "unknown"},
                        {}, last_turn=False, family=False, companion=False)
    assert r["action"] == "continue" and r["reply"] == "Are you hurt anywhere? Can you get up by yourself?"
    r = check_certainty({"action": "close", "fell": "unknown", "hurt": "unknown", "can_get_up": "unknown"},
                        {}, last_turn=False, family=False, companion=False)
    assert r["reply"] == "Did you fall just now? Are you hurt anywhere?"


def test_without_the_companion_nothing_promises_to_stay():
    r = check_certainty({"action": "close", "fell": "unknown", "hurt": "unknown", "can_get_up": "unknown"},
                        {}, last_turn=True, family=False, companion=False)
    assert r["reply"] == "I could not be sure you are safe, so I am calling the hospital now. Please stay still."
    assert msg.undecided(False, True) == msg.SAY_NO_FAMILY["undecided"]
    for family in (True, False):
        assert "stay with them" not in decision_prompt(family, companion=False)
        assert "stay with them" in decision_prompt(family, companion=True)
        assert "at most 12 words" in decision_prompt(family, companion=False)
