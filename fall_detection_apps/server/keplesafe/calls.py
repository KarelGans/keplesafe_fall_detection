"""Who places the calls. The hub decides who to call and when; a caller only makes the call and
reports back through hub.call_update(call_id, status), with Twilio's status words.

Two kinds of call:
- a message call (the hospital line, and the family in the fixed-rules path): the message is read
  out twice and the call ends;
- a bridged call (the family, when the conversation agent decided): a short spoken introduction,
  then the family is put through to the phone in the elder's room so they can talk to each other.
  While they talk the call is "in-progress"; it is "completed" when they hang up.

PretendCaller stands in for Twilio until the Twilio keys are in .env: each call "rings" for a
few seconds, then is answered or not, as set on the simulator page ("Calls: answered / nobody
answers"). A bridged pretend call then "talks" for timers.pretend_talk_s. Nothing leaves this
laptop and nobody actually speaks.

With Twilio (docs/API.md §6), the bridge is a Twilio conference: the family's call plays the
introduction in the phone's voice, then joins the conference; the room phone joins the same
conference through the Twilio Voice SDK, and Twilio's transcription goes into the timeline."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from .hub import Hub


class PretendCaller:
    kind = "pretend"
    real = False

    def __init__(self) -> None:
        self.mode = "answer"  # or "nobody"
        self.hub: Hub | None = None
        self.pending: dict[int, list[tuple[datetime, str]]] = {}  # call_id -> the statuses still to come

    def attach(self, hub: "Hub") -> None:
        self.hub = hub

    def set_mode(self, mode: str) -> None:
        if mode not in ("answer", "nobody"):
            raise ValueError("mode must be 'answer' or 'nobody'")
        self.mode = mode

    def place(self, call_id: int, phone: str, message: str, bridge: bool = False) -> None:
        assert self.hub is not None
        self.hub.call_update(call_id, "ringing")
        t = self.hub.timers
        answered = self.hub.now() + timedelta(seconds=t.pretend_call_s)
        if self.mode != "answer":
            self.pending[call_id] = [(answered, "no-answer")]
        elif bridge:
            self.pending[call_id] = [(answered, "in-progress"),
                                     (answered + timedelta(seconds=t.pretend_talk_s), "completed")]
        else:
            self.pending[call_id] = [(answered, "completed")]

    def resume(self, call_id: int, phone: str, message: str, sid: str | None, bridge: bool = False) -> None:
        """After a restart: a pretend call that was still going rings again."""
        self.place(call_id, phone, message, bridge=bridge)

    def tick(self, now: datetime) -> None:
        assert self.hub is not None
        for call_id, steps in list(self.pending.items()):
            while steps and now >= steps[0][0]:
                _, status = steps.pop(0)
                if not steps:
                    self.pending.pop(call_id, None)
                self.hub.call_update(call_id, status)
