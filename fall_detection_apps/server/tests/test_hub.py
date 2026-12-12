"""The incident flow (docs/REQUIREMENTS.md §5), driven with a clock the test controls. Each test is
one of the CP2 scenarios, or a rule around them."""
from keplesafe import messages as msg
from keplesafe.__main__ import build


def test_ok_then_movement_closes_as_not_a_fall(rig):
    r = rig.fall()
    assert r == {"accepted": True, "duplicate": False, "incident_id": "inc-0001"}
    assert rig.state() == "asking"
    assert rig.said() == [msg.SAY["ask_first"]]

    status, body = rig.answer("I'm OK")
    assert (status, body) == (200, {"class": "ok", "next_state": "move_check"})
    rig.wait(5)
    assert rig.state() == "move_check"
    rig.moving = True
    rig.wait(4)
    inc = rig.incident()
    assert (inc["state"], inc["outcome"]) == ("closed", "closed_ok")
    assert msg.SAY["closed_ok"] in rig.said()
    assert inc["calls"] == []  # nobody is called
    rig.wait(10)
    assert ("clear", {"incident_id": "inc-0001"}) in rig.drain() + rig.events


def test_help_escalates_at_once_and_calls_hospital_and_family(rig):
    rig.fall()
    status, body = rig.answer("help me")
    assert body == {"class": "help", "next_state": "escalated"}
    inc = rig.incident()
    assert (inc["state"], inc["outcome"]) == ("escalated", "escalated")
    assert {c["role"] for c in inc["calls"]} == {"hospital", "family"}
    assert any(t["text"] == "Escalated: they asked for help" for t in inc["timeline"])
    assert rig.said()[-1] == msg.SAY["escalate"]
    rig.wait(6)  # pretend calls ring for 5 s, then connect
    inc = rig.incident()
    assert {c["status"] for c in inc["calls"]} == {"completed"}
    assert msg.SAY["help_connected"] in rig.said()
    assert inc["flags"] == []


def test_silence_asks_again_at_30_s_then_escalates_at_60_s(rig):
    rig.fall()
    rig.wait(29)
    assert rig.said() == [msg.SAY["ask_first"]]
    rig.wait(2)
    assert rig.said()[-1] == msg.SAY["ask_again"]
    assert rig.state() == "asking"
    rig.wait(30)
    inc = rig.incident()
    assert inc["state"] == "escalated"
    assert any(t["text"] == "Escalated: they did not answer for 1 minute" for t in inc["timeline"])


def test_an_empty_answer_changes_nothing_and_the_timers_keep_running(rig):
    rig.fall()
    status, body = rig.answer("", confidence=0)
    assert body == {"class": "unclear", "next_state": "asking"}
    assert rig.said() == [msg.SAY["ask_first"]]  # not asked again just for silence
    rig.wait(61)
    assert rig.state() == "escalated"


def test_fell_but_ok_then_yes_then_movement_calls_only_the_family(rig):
    rig.fall()
    assert rig.answer("I fell but I'm OK")[1] == {"class": "fell_ok", "next_state": "get_up"}
    assert rig.said()[-1] == msg.SAY["get_up"]
    assert rig.answer("yes")[1] == {"class": "yes", "next_state": "move_check"}
    assert rig.incident()["deadline_at"] is not None
    rig.moving = True
    rig.wait(4)
    inc = rig.incident()
    assert (inc["state"], inc["outcome"]) == ("closed", "family_only")
    assert [c["role"] for c in inc["calls"]] == ["family"]
    assert inc["calls"][0]["purpose"] == "family_only"
    message = next(t["data"]["message"] for t in inc["timeline"] if t["kind"] == "call" and t["data"].get("message"))
    assert "got up by themselves" in message and "The hospital was not called" in message


def test_get_up_no_escalates(rig):
    rig.fall()
    rig.answer("I fell, I'm fine")
    assert rig.answer("no")[1] == {"class": "no", "next_state": "escalated"}
    assert any(t["text"] == "Escalated: they said they cannot get up" for t in rig.incident()["timeline"])


def test_get_up_silence_escalates_after_60_s(rig):
    rig.fall()
    rig.answer("I fell but I'm OK")
    rig.wait(59)
    assert rig.state() == "get_up"
    rig.wait(2)
    assert rig.state() == "escalated"


def test_ok_while_lying_still_is_asked_again_then_family_only_with_a_flag(rig):
    rig.fall()
    rig.answer("I'm OK")
    rig.wait(61)  # 1 min: the radar saw no movement since the fall
    assert rig.state() == "asking"
    assert rig.said()[-1] == msg.SAY["ask_no_movement"]
    rig.answer("I'm fine")
    rig.wait(61)
    inc = rig.incident()
    assert (inc["state"], inc["outcome"]) == ("closed", "family_only")
    assert inc["flags"] == ["ok_without_movement"]
    assert [c["role"] for c in inc["calls"]] == ["family"]
    message = next(t["data"]["message"] for t in inc["timeline"] if t["kind"] == "call" and t["data"].get("message"))
    assert "has not seen them move" in message


def test_movement_since_the_fall_gives_a_5_minute_window(rig):
    rig.fall()
    rig.moving = True
    rig.wait(6)  # past the 3 s settle time
    rig.moving = False
    rig.wait(2)
    rig.answer("I'm OK")
    assert any("waiting up to 5 min" in t["text"] for t in rig.incident()["timeline"])
    rig.wait(240)
    assert rig.state() == "move_check"
    rig.moving = True
    rig.wait(4)
    assert rig.incident()["outcome"] == "closed_ok"


def test_an_unclear_answer_is_asked_again_and_the_old_question_gets_409(rig):
    rig.fall()
    first = rig.hub.open_run("e-01").prompt["prompt_id"]
    assert rig.answer("banana")[1] == {"class": "unclear", "next_state": "asking"}
    assert rig.said()[-1] == msg.SAY["ask_sorry"]
    status, body = rig.answer("I'm OK", prompt_id=first)
    assert status == 409 and body["error"]["code"] == "stale_prompt"


def test_a_doubtful_ok_is_not_accepted_but_a_doubtful_help_is(rig):
    rig.fall()
    assert rig.answer("I'm OK", confidence=0.2)[1]["class"] == "unclear"
    assert rig.answer("help", confidence=0.2)[1] == {"class": "help", "next_state": "escalated"}


def test_nobody_reached_sounds_the_alarm_on_the_phone(rig):
    rig.hub.caller.set_mode("nobody")
    rig.fall()
    rig.answer("help")
    rig.wait(40)  # 3 attempts each: 5 s ring + 2 s, 5 s + 4 s, 5 s
    inc = rig.incident()
    assert inc["flags"] == ["nobody_reached"]
    assert {(c["role"], c["attempts"], c["status"]) for c in inc["calls"]} == {
        ("hospital", 3, "no-answer"), ("family", 3, "no-answer")}
    rig.drain()
    assert ("alarm", {"incident_id": "inc-0001", "reason": "nobody_reached"}) in rig.events
    assert rig.hub.elder_status("e-01") == "nobody_reached"


def test_one_answered_call_means_somebody_was_reached(rig):
    rig.fall()
    rig.answer("help")
    rig.hub.caller.set_mode("nobody")  # the first attempts were placed while calls were answered
    rig.wait(40)
    assert rig.incident()["flags"] == []


def test_the_radar_going_quiet_during_the_question_escalates(rig):
    rig.fall()
    rig.radar_on = False
    rig.wait(9)
    assert rig.state() == "asking"
    rig.wait(3)
    inc = rig.incident()
    assert inc["state"] == "escalated"
    assert any(t["text"] == "Escalated: the sensor stopped working" for t in inc["timeline"])
    assert rig.hub.elder_status("e-01") == "emergency"


def test_a_second_fall_joins_the_open_incident(rig):
    a = rig.fall()
    rig.wait(3)
    b = rig.fall()
    assert a["incident_id"] == b["incident_id"]
    count = rig.hub.conn.execute("SELECT count(*) FROM fall_events WHERE incident_id = ?", (a["incident_id"],)).fetchone()[0]
    assert count == 2
    assert rig.hub.conn.execute("SELECT count(*) FROM incidents").fetchone()[0] == 1


def test_a_second_fall_while_waiting_for_movement_asks_again(rig):
    rig.fall()
    rig.answer("I'm OK")
    rig.wait(3)
    rig.fall()
    assert rig.state() == "asking"
    assert rig.said()[-1] == msg.SAY["ask_fell_again"]


def test_a_repeated_event_id_is_ignored(rig):
    first = rig.hub.fall(rig.radar, "radar-01-777", rig.clock.now())
    again = rig.hub.fall(rig.radar, "radar-01-777", rig.clock.now())
    assert again == {"accepted": True, "duplicate": True, "incident_id": first["incident_id"]}


def test_staff_resolve_clears_the_phone_and_only_once(rig):
    rig.fall()
    rig.answer("help")
    assert rig.hub.resolve("inc-0001", "real_fall", "Found on the floor, no injury.", "Amy") == 200
    inc = rig.incident()
    assert (inc["state"], inc["outcome"], inc["resolution"], inc["resolved_by"]) == ("resolved", "escalated", "real_fall", "Amy")
    rig.drain()
    assert ("clear", {"incident_id": "inc-0001"}) in rig.events
    assert rig.hub.resolve("inc-0001", "real_fall", "", "Amy") == 409
    assert rig.hub.resolve("inc-9999", "real_fall", "", "Amy") == 404


def test_resolving_stops_further_call_attempts(rig):
    rig.hub.caller.set_mode("nobody")
    rig.fall()
    rig.answer("help")
    rig.wait(6)  # first attempts ended: retries are waiting
    rig.hub.resolve("inc-0001", "not_a_fall", "", "Amy")
    rig.wait(30)
    assert max(c["attempts"] for c in rig.incident()["calls"]) == 1
    assert rig.incident()["flags"] == []


def test_a_reconnecting_phone_catches_up(rig):
    rig.fall()
    rig.wait(5)
    events = rig.hub.catch_up("e-01")
    assert [e for e, _ in events] == ["state", "prompt"]
    assert events[1][1]["listen_s"] == 25  # what is left until the 30 s reminder


def test_the_answer_of_another_elders_phone_is_not_found(rig):
    rig.fall()
    other = type(rig.phone)("phone-99", "phone", "e-99", None, None, "x")
    status, _ = rig.hub.answer(other, "inc-0001", "p-0001-1", "I'm OK", 0.9, [], "app")
    assert status == 404


def test_an_incident_resumes_after_a_restart(cfg, clock, rig):
    rig.fall()
    rig.answer("I'm OK")
    rig.wait(10)
    rig.hub.conn.close()

    again = build(cfg, clock=clock)  # the server starts again on the same database
    again.hub.start()
    rig2 = type(rig)(again, clock)
    inc = rig2.incident()
    assert inc["state"] == "move_check"
    assert any(t["text"] == "The server restarted; this incident continues" for t in inc["timeline"])
    rig2.wait(52)  # the 60 s window counts from before the restart
    assert rig2.state() == "asking"
    assert rig2.said()[-1] == msg.SAY["ask_no_movement"]
    again.hub.conn.close()


def test_calls_carry_the_spoken_message_with_the_reason(rig):
    rig.fall()
    rig.answer("help")
    message = next(t["data"]["message"] for t in rig.incident()["timeline"] if t["kind"] == "call")
    assert message.startswith("This is an automated alert from Keplesafe. Mei Lin at 12 Daxue Rd")
    assert "may have fallen in the bedroom at 2:00 PM" in message
    assert "They asked for help." in message
    assert "The sensor has not seen movement since." in message
