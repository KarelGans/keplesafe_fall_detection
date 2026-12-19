"""Settings. Secrets and ports come from .env at the repository root (docs/API.md §6); the live
elders, their devices and the timers come from config/seed.json."""
from __future__ import annotations

import os
from dataclasses import dataclass, field, fields
from pathlib import Path

from dotenv import load_dotenv

from . import clock

SERVER_DIR = Path(__file__).resolve().parent.parent  # server/
REPO_DIR = SERVER_DIR.parent  # fall_detection_apps/


@dataclass
class Timers:
    """docs/REQUIREMENTS.md §5.2. Values in seconds unless the name says otherwise."""

    ask_timeout_s: float = 60
    ask_reminder_s: float = 30
    get_up_timeout_s: float = 60
    move_check_still_s: float = 60  # no movement since the fall
    move_check_moved_s: float = 300  # the radar saw movement since the fall
    move_check_failures_for_family: int = 2
    radar_offline_s: float = 10
    phone_offline_s: float = 90
    call_attempts: int = 3
    call_backoff_s: float = 2  # then 4 s
    call_timeout_s: float = 10  # one Twilio request
    pretend_call_s: float = 5  # how long a pretend call rings
    pretend_talk_s: float = 40  # how long the family talks with the elder on a pretend bridged call
    companion_every_s: float = 40  # after help is called, how often the agent checks in on the elder
    clear_after_s: float = 8  # a closed incident: the phone goes back to idle
    settle_s: float = 3  # movement this soon after the fall is the fall itself

    @classmethod
    def from_dict(cls, data: dict | None) -> "Timers":
        known = {f.name for f in fields(cls)}
        unknown = sorted(set(data or {}) - known)
        if unknown:
            raise ValueError(f"unknown timer(s) in the seed file: {', '.join(unknown)}")
        return cls(**{k: v for k, v in (data or {}).items()})


# "Fast" timers for trying the flows quickly (the simulator's Timers switch, or --fast).
FAST_TIMERS = {
    "ask_timeout_s": 30,
    "ask_reminder_s": 15,
    "get_up_timeout_s": 30,
    "move_check_still_s": 15,
    "move_check_moved_s": 30,
    "pretend_call_s": 3,
    "pretend_talk_s": 12,
    "companion_every_s": 15,
    "clear_after_s": 5,
}


def _bool(value: str | None, default: bool = False) -> bool:
    if value is None or not value.strip():
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Config:
    public_host: str = "0.0.0.0"
    public_port: int = 8000
    local_port: int = 8001
    db_path: Path = field(default_factory=lambda: SERVER_DIR / "data" / "keplesafe.db")
    seed_path: Path = field(default_factory=lambda: REPO_DIR / "config" / "seed.json")
    seed_example_path: Path = field(default_factory=lambda: REPO_DIR / "config" / "seed.example.json")
    phone_web_dir: Path = field(default_factory=lambda: REPO_DIR / "phone-app" / "dist")
    dashboard_dir: Path = field(default_factory=lambda: REPO_DIR / "dashboard" / "dist")
    public_url: str = ""  # the tunnel URL, shown on the simulator page
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_from: str = ""
    drill_mode: bool = False
    # False (the demo, decided 18 Dec): nobody in the family is called or put through to the room phone. A fall
    # either closes (not a fall, or fell but not hurt: flagged for staff) or calls the hospital line.
    family_calls: bool = True
    min_answer_confidence: float = 0.35
    openrouter_api_key: str = ""
    openrouter_model_analyst: str = ""
    analyst_daily_run_at: str = "07:00"
    analyst_timeout_s: float = 60  # free models took 15-45 s in tests
    # The conversation agent: talks with the elder after a fall and decides who to call.
    conversation_agent_enabled: bool = False
    openrouter_model_conversation: str = "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"
    conversation_timeout_s: float = 45
    # How the phone records each answer (decided 11 Dec): it waits up to listen_s for a voice, then records
    # until the elder has been quiet for end_silence_s, or has talked for talk_s.
    # Shorter since 19 Dec: 10 s to start answering (was 15), 1.5 s of quiet ends the answer (was 2.0), and at most
    # 3 answers before it decides (was 6).
    conversation_listen_s: int = 10
    conversation_talk_s: int = 15
    conversation_end_silence_s: float = 1.5
    conversation_max_turns: int = 3
    # Off since 19 Dec (branch phone_revision): no "One moment, please." while the agent thinks, and no staying with
    # the elder after the decision (no check-ins); the phone says the decision and is quiet.
    conversation_filler: bool = False
    conversation_companion: bool = False
    conversation_companion_max_turns: int = 12  # check-ins after help was called, then the phone stays quiet
    # The data assistant on the dashboard (decided 18 Dec): answers staff questions with read-only lookups.
    chat_enabled: bool = True
    openrouter_model_chat: str = "nvidia/nemotron-3.5-super-vl:free"
    chat_timeout_s: float = 60
    # The phone's voice: Kokoro on this laptop (keplesafe/voice.py). Off: the phone uses its own voice.
    voice_enabled: bool = True
    voice_name: str = "af_heart"
    voice_speed: float = 0.95
    # Every recorded answer is kept here (decided 11 Dec); by default next to the database.
    recordings_dir: Path | None = None

    @property
    def recordings_path(self) -> Path:
        return self.recordings_dir or self.db_path.parent / "recordings"

    @property
    def twilio_configured(self) -> bool:
        return bool(self.twilio_account_sid and self.twilio_auth_token and self.twilio_from)

    @property
    def analyst_configured(self) -> bool:
        return bool(self.openrouter_api_key and is_free_model(self.openrouter_model_analyst))

    @property
    def chat_configured(self) -> bool:
        return bool(self.chat_enabled and self.openrouter_api_key and is_free_model(self.openrouter_model_chat))

    @property
    def conversation_configured(self) -> bool:
        return bool(self.conversation_agent_enabled and self.openrouter_api_key
                    and is_free_model(self.openrouter_model_conversation))


def is_free_model(model_id: str) -> bool:
    """Only free OpenRouter models may be used (decided 11 Dec): their IDs end in ":free".
    A paid model ID in .env leaves that agent off, and the fixed rules answer instead."""
    return bool(model_id) and model_id.strip().endswith(":free")


def _path(value: str | None, default: Path) -> Path:
    if not value:
        return default
    p = Path(value)
    return p if p.is_absolute() else (REPO_DIR / p).resolve()


def load_config() -> Config:
    load_dotenv(REPO_DIR / ".env")  # real environment variables win
    env = os.environ.get
    if env("TZ_OFFSET"):
        clock.set_offset(env("TZ_OFFSET", "+08:00"))
    d = Config()
    return Config(
        public_host=env("PUBLIC_HOST") or d.public_host,
        public_port=int(env("PUBLIC_PORT") or d.public_port),
        local_port=int(env("LOCAL_PORT") or d.local_port),
        db_path=_path(env("DB_PATH"), d.db_path),
        seed_path=_path(env("SEED_PATH"), d.seed_path),
        seed_example_path=d.seed_example_path,
        phone_web_dir=_path(env("PHONE_WEB_DIR"), d.phone_web_dir),
        public_url=(env("PUBLIC_URL") or "").rstrip("/"),
        twilio_account_sid=env("TWILIO_ACCOUNT_SID") or "",
        twilio_auth_token=env("TWILIO_AUTH_TOKEN") or "",
        twilio_from=env("TWILIO_FROM") or "",
        drill_mode=_bool(env("DRILL_MODE")),
        family_calls=_bool(env("FAMILY_CALLS"), default=True),
        min_answer_confidence=float(env("MIN_ANSWER_CONFIDENCE") or d.min_answer_confidence),
        openrouter_api_key=env("OPENROUTER_API_KEY") or "",
        openrouter_model_analyst=env("OPENROUTER_MODEL_ANALYST") or "",
        analyst_daily_run_at=env("ANALYST_DAILY_RUN_AT") or d.analyst_daily_run_at,
        analyst_timeout_s=float(env("ANALYST_TIMEOUT_S") or d.analyst_timeout_s),
        conversation_agent_enabled=_bool(env("CONVERSATION_AGENT_ENABLED")),
        openrouter_model_conversation=env("OPENROUTER_MODEL_CONVERSATION") or d.openrouter_model_conversation,
        conversation_timeout_s=float(env("CONVERSATION_TIMEOUT_S") or d.conversation_timeout_s),
        conversation_listen_s=int(env("CONVERSATION_LISTEN_S") or d.conversation_listen_s),
        conversation_talk_s=int(env("CONVERSATION_TALK_S") or d.conversation_talk_s),
        conversation_end_silence_s=float(env("CONVERSATION_END_SILENCE_S") or d.conversation_end_silence_s),
        recordings_dir=_path(env("RECORDINGS_DIR"), None) if env("RECORDINGS_DIR") else None,
        conversation_max_turns=int(env("CONVERSATION_MAX_TURNS") or d.conversation_max_turns),
        conversation_companion_max_turns=int(env("CONVERSATION_COMPANION_MAX_TURNS") or d.conversation_companion_max_turns),
        conversation_filler=_bool(env("CONVERSATION_FILLER"), default=d.conversation_filler),
        conversation_companion=_bool(env("CONVERSATION_COMPANION"), default=d.conversation_companion),
        chat_enabled=_bool(env("CHAT_ENABLED"), default=True),
        openrouter_model_chat=env("OPENROUTER_MODEL_CHAT") or d.openrouter_model_chat,
        chat_timeout_s=float(env("CHAT_TIMEOUT_S") or d.chat_timeout_s),
        voice_enabled=_bool(env("VOICE_ENABLED"), default=True),
        voice_name=env("VOICE_NAME") or d.voice_name,
        voice_speed=float(env("VOICE_SPEED") or d.voice_speed),
    )
