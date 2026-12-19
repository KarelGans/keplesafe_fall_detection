"""Every sentence the system says: on the phone (docs/REQUIREMENTS.md §5.1, §5.3), on the phone's
screen (the state labels) and in the calls (§5.4). The first question and the escalation
announcement are fixed sentences (AGT-4)."""
from __future__ import annotations

from datetime import datetime

from . import clock

SAY = {
    "ask_first": "Possible fall detected. Are you OK? Say 'I'm OK', or say 'Help'.",
    # The conversation agent's first question (19 Dec): short, and it asks two of the three facts at once.
    "agent_first": "Possible fall detected. Did you fall? Are you hurt?",
    "ask_again": "I did not hear you. If you are OK, say 'I'm OK'. If you need help, say 'Help'.",
    "ask_sorry": "Sorry, I did not catch that. Say 'I'm OK', or say 'Help'.",
    "ask_no_movement": "I have not seen you move. Are you OK? Say 'I'm OK', or say 'Help'.",
    "ask_fell_again": "Another fall was detected. Are you OK? Say 'I'm OK', or say 'Help'.",
    "get_up": "Can you get up by yourself? Say 'Yes' or 'No'.",
    "get_up_sorry": "Sorry, I did not catch that. Can you get up by yourself? Say 'Yes' or 'No'.",
    "move_check": "OK. I will keep watching for a few minutes.",
    "closed_ok": "Thank you. I will keep watching over you.",
    "family_only": "OK. I will let your family know.",
    "escalate": "I am calling the hospital and your family now. Please stay still.",
    "help_connected": "Help is on the way. Please stay still.",
    "fell_again_help_coming": "I noticed another fall. Help is already on the way. Please stay still.",
    "companion_family": "Your family has been called. I am here with you.",
    "staff_escalate": "The care team is calling the hospital and your family now. Please stay still.",
}

# The short label the phone shows for each state (APP-4).
LABEL = {
    "asking": "Waiting for your answer",
    "get_up": "Waiting for your answer",
    "move_check": "Checking for movement",
    "escalated": "Calling your family and the hospital",
    "closed": "All clear",
    "family_only": "Calling your family",
    "resolved": "All clear",
}

# With FAMILY_CALLS=false (the demo, decided 18 Dec) nobody in the family is called: these replace the
# sentences and labels above that mention the family.
SAY_NO_FAMILY = {
    "family_only": "OK. I am glad you are not hurt. I will let the care team know.",
    "escalate": "I am calling the hospital now. Please stay still.",
    "staff_escalate": "The care team is calling the hospital now. Please stay still.",
    "companion_family": "The care team knows. I am here with you.",
    "undecided": "I could not be sure you are safe, so I am calling the hospital now. Please stay still. "
                 "I am staying here with you.",
}
SAY["undecided"] = ("I could not be sure you are safe, so I am calling the hospital and your family now. "
                    "Please stay still. I am staying here with you.")
LABEL_NO_FAMILY = {
    "escalated": "Calling the hospital",
    "family_only": "All clear",
}


def undecided(family: bool = True, companion: bool = True) -> str:
    """The agent could not decide on its last turn. Without the companion, it doesn't promise to stay."""
    text = say("undecided", family)
    return text if companion else text.replace(" I am staying here with you.", "")


def say(key: str, family: bool = True) -> str:
    """The sentence for `key`, without the family when family calls are off."""
    return SAY[key] if family else SAY_NO_FAMILY.get(key, SAY[key])


def label(key: str, family: bool = True) -> str:
    return LABEL[key] if family else LABEL_NO_FAMILY.get(key, LABEL[key])


# Why an incident escalated (§5.4 {reason}).
REASON_HELP = "They asked for help"
REASON_CANT_GET_UP = "They said they cannot get up"
REASON_SENSOR = "The sensor stopped working"


def reason_no_answer(seconds: float) -> str:
    return f"They did not answer for {spoken_duration(seconds)}"


def room_words(room_name: str | None) -> str:
    return (room_name or "room").replace("_", " ")


def spoken_time(dt: datetime) -> str:
    """2:03 PM"""
    local = dt.astimezone(clock.tz())
    return f"{local.hour % 12 or 12}:{local.minute:02d} {'AM' if local.hour < 12 else 'PM'}"


def spoken_duration(seconds: float) -> str:
    s = int(round(seconds))
    if s >= 60 and s % 60 == 0:
        m = s // 60
        return "1 minute" if m == 1 else f"{m} minutes"
    return "1 second" if s == 1 else f"{s} seconds"


def short_duration(seconds: float) -> str:
    """For the timeline: 60 s, 5 min."""
    s = int(round(seconds))
    return f"{s // 60} min" if s >= 120 and s % 60 == 0 else f"{s} s"


def lower_first(text: str) -> str:
    return text[:1].lower() + text[1:] if text else text


def _drill(text: str, drill: bool) -> str:
    return f"This is a test. {text}" if drill else text


def escalation_call(name: str, address: str | None, room: str | None, fall_at: datetime, reason: str,
                    moved: bool, drill: bool = False) -> str:
    at = f" at {address}" if address else ""
    text = (
        f"This is an automated alert from Keplesafe. {name}{at} may have fallen in the {room_words(room)} "
        f"at {spoken_time(fall_at)}. {reason}. The sensor {'has' if moved else 'has not'} seen movement since. "
        f"Please check on them now."
    )
    return _drill(text, drill)


def family_got_up_call(name: str, room: str | None, fall_at: datetime, drill: bool = False) -> str:
    text = (
        f"This is an automated message from Keplesafe. {name} had a fall in the {room_words(room)} at "
        f"{spoken_time(fall_at)}. They said they are OK and got up by themselves. The hospital was not called."
    )
    return _drill(text, drill)


def family_no_movement_call(name: str, room: str | None, fall_at: datetime, drill: bool = False) -> str:
    text = (
        f"This is an automated message from Keplesafe. {name} said they were OK after a possible fall in the "
        f"{room_words(room)} at {spoken_time(fall_at)}, but the sensor has not seen them move since. "
        f"Please check on them."
    )
    return _drill(text, drill)


def family_agent_call(name: str, room: str | None, fall_at: datetime, drill: bool = False) -> str:
    text = (
        f"This is an automated message from Keplesafe. {name} may have fallen in the {room_words(room)} at "
        f"{spoken_time(fall_at)}. They told the phone they are not hurt. Please check on them. "
        f"The hospital was not called."
    )
    return _drill(text, drill)


def family_bridge_call(name: str, room: str | None, fall_at: datetime, condition: str, hospital_called: bool,
                       drill: bool = False) -> str:
    """The family's call when the conversation agent decided: a short introduction, then the family is
    put through to the phone in the elder's room."""
    text = (
        f"This is Keplesafe. {name} may have fallen in the {room_words(room)} at {spoken_time(fall_at)}. "
        f"{condition}. {'The hospital line has been called too. ' if hospital_called else 'The hospital was not called. '}"
        f"I am putting you through to the phone in their room now, so you can talk to them."
    )
    return _drill(text, drill)


def on_the_line(relation: str | None, name: str) -> str:
    """What the room phone says when the family has been put through."""
    who = f"Your {relation.lower()}, {name}," if relation else name
    return f"{who} is on the line now. You can talk to each other through this phone."


def agent_reason(assessment: str) -> str:
    """{reason} in the escalation call, when the conversation agent decided (§5.4)."""
    return {
        "needs_help": "They told the phone they need help or are hurt",
        "no_response": "They did not answer the phone",
        "unclear": "Their answers did not make sense",
        "fell_but_ok": "They said they fell, and they may be hurt",
        "ok": "The phone's assistant judged it serious",
    }.get(assessment, "The phone's assistant judged it serious")


CALL_STATUS_WORDS = {
    "queued": "dialing",
    "ringing": "ringing",
    "in-progress": "connected",
    "completed": "connected",
    "busy": "busy",
    "no-answer": "no answer",
    "failed": "failed",
    "canceled": "canceled",
}
