"""Request and response bodies (docs/API.md). They also make the "try it" pages (/docs) and the
OpenAPI file the dashboard's TypeScript types are generated from."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

AT_EXAMPLE = "2026-12-10T14:03:10.470+08:00"
State = Literal["asking", "get_up", "move_check", "escalated", "closed", "resolved"]
Outcome = Literal["escalated", "family_only", "closed_ok", "open"]
Resolution = Literal["real_fall", "not_a_fall", "unknown"]
RoomName = Literal["bedroom", "bathroom", "kitchen", "living_room"]


class _In(BaseModel):
    model_config = ConfigDict(extra="ignore")  # older radar PC builds may send more fields


# ---------------------------------------------------------------- radar PC (§2)

class FallEventIn(_In):
    device_id: str = Field(min_length=1, max_length=64, examples=["radar-01"])
    event_id: str = Field(min_length=1, max_length=128, examples=["radar-01-000123"],
                          description="Unique per device. A repeated event_id is ignored, so retries are safe.")
    at: AwareDatetime = Field(examples=[AT_EXAMPLE], description="When the fall happened, by the radar PC's clock")


class FallEventOut(BaseModel):
    accepted: bool
    duplicate: bool
    incident_id: str = Field(description="The incident this event opened or joined")


class ActivityIn(_In):
    device_id: str = Field(min_length=1, max_length=64, examples=["radar-01"])
    at: AwareDatetime = Field(examples=[AT_EXAMPLE])
    moving: bool


class ActivityOut(BaseModel):
    accepted: bool


class Sample(_In):
    at: AwareDatetime = Field(examples=[AT_EXAMPLE])
    moving: bool


class ActivityBatchIn(_In):
    device_id: str = Field(min_length=1, max_length=64, examples=["radar-01"])
    samples: list[Sample] = Field(min_length=1, max_length=500, description="Oldest first, at most 500")


class ActivityBatchOut(BaseModel):
    accepted: int


# ---------------------------------------------------------------- phone (§3)

class AnswerIn(_In):
    prompt_id: str = Field(min_length=1, max_length=64, examples=["p-0001-1"])
    text: str = Field(default="", max_length=500, examples=["I'm OK"], description="Empty when nothing was heard")
    confidence: float | None = Field(default=None, ge=-1, le=1, examples=[0.92],
                                     description="0 or less means the phone did not say")
    alternatives: list[str] = Field(default_factory=list, max_length=10)
    source: Literal["app", "web", "simulator"] = "app"


class AudioAnswerIn(_In):
    prompt_id: str = Field(min_length=1, max_length=64, examples=["p-0001-1"])
    wav_base64: str = Field(min_length=8, max_length=6_000_000, description="The recording as a WAV file, base64")
    seconds: float = Field(default=0, ge=0, le=120)
    source: Literal["app", "web", "simulator"] = "app"
    speech: bool | None = Field(default=None, description="The phone heard a voice (false: nobody spoke while it waited)")
    waited_s: float | None = Field(default=None, ge=0, le=120, description="How long it waited for the voice to start")


class AudioAnswerOut(BaseModel):
    received: bool
    next_state: State
    judged: bool = Field(default=True, description="false: the question had moved on; the recording is kept, not judged")


class AnswerOut(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    class_: Literal["ok", "fell_ok", "help", "yes", "no", "unclear"] = Field(alias="class")
    next_state: State


class PushTokenIn(_In):
    expo_push_token: str = Field(min_length=1, max_length=300, examples=["ExponentPushToken[xxxxxxxx]"])


class Health(BaseModel):
    ok: bool
    server_time: str
    version: str


# ---------------------------------------------------------------- dashboard (§4)

class TimelineItem(BaseModel):
    at: str
    kind: Literal["detection", "question", "say", "answer", "decision", "call", "agent", "state", "resolve"]
    text: str
    data: dict[str, Any] | None = None


class CallSummary(BaseModel):
    role: Literal["family", "hospital"]
    name: str
    relation: str | None
    phone: str
    purpose: Literal["escalation", "family_only"]
    attempts: int
    status: str


class RecordingItem(BaseModel):
    id: int
    at: str
    prompt_id: str | None
    seconds: float
    speech: bool | None
    url: str = Field(description="GET it (local port) for the WAV file")


class IncidentView(BaseModel):
    id: str
    elder_id: str
    elder_name: str
    room_name: RoomName
    source: Literal["live", "simulated"]
    state: State
    outcome: Outcome
    resolution: Resolution | None
    resolution_note: str | None
    resolved_by: str | None
    flags: list[str]
    fall_at: str | None
    opened_at: str
    closed_at: str | None
    deadline_at: str | None
    timeline: list[TimelineItem]
    calls: list[CallSummary]
    agent: dict[str, Any] | None
    recordings: list[RecordingItem] = []


class IncidentRow(BaseModel):
    id: str
    opened_at: str
    elder_id: str
    elder_name: str
    room_name: RoomName
    source: Literal["live", "simulated"]
    state: State
    outcome: Outcome
    resolution: Resolution | None
    answer: str | None
    calls: str


class OpenIncidentRow(IncidentRow):
    nobody_reached: bool


class ChatMessage(_In):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class ChatIn(_In):
    messages: list[ChatMessage] = Field(min_length=1, max_length=40)


class EscalateIn(_In):
    escalated_by: str = Field(min_length=1, max_length=100, examples=["Amy"])
    note: str = Field(default="", max_length=2000, examples=["She sounds confused on the recording"])


class ResolveIn(_In):
    resolution: Resolution
    note: str = Field(default="", max_length=2000)
    resolved_by: str = Field(min_length=1, max_length=100, examples=["Amy"])
