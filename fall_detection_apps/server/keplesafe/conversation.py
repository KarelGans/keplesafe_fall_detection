"""The conversation agent: after a fall it talks with the elder, decides whether they are OK, how
serious it is, and who must be called. It runs on a free NVIDIA Nemotron "omni" model through
OpenRouter, which hears the elder's recorded answer (or reads typed text from the simulator).

As decided on 11 Dec, the agent decides alone: no keyword override, no movement check and no
deadline on its decision. The fixed rules (hub.py) take over only when the agent can't answer:
OpenRouter fails, times out, sends something unusable, or the agent still hasn't decided after the
last turn allowed. What leaves the server: the conversation (recordings and text) and whether the
radar saw movement. Never a name, an address or a phone number."""
from __future__ import annotations

import base64
import json
import logging
import re
import time

import httpx

from . import messages as msg
from .config import Config

log = logging.getLogger("keplesafe.conversation")
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
ASSESSMENTS = ("ok", "fell_but_ok", "needs_help", "unclear", "no_response")
ACTIONS = ("continue", "close", "call_family", "call_hospital_and_family")
SEVERITIES = ("none", "low", "high")
TRI = ("yes", "no", "unknown")
FOLLOW_UP = {  # what to ask when the agent wanted to act before the facts were clear (short since 19 Dec)
    "fell": "Did you fall just now?",
    "hurt": "Are you hurt anywhere?",
    "can_get_up": "Can you get up by yourself?",
}

SYSTEM = """You are the voice of Keplesafe, a fall alarm for an elder who lives alone. A radar has just detected a possible fall.
You speak with the elder through a phone in their room, like a calm, kind nurse on the phone. You decide whether they are OK
and who must be called. Nobody checks your decision before it happens, so you must be certain. When in doubt, call for help.

You must establish three facts from what the elder actually says, never by guessing:
1. fell: did they fall? Ask what happened.
2. hurt: are they hurt or in pain anywhere? Ask this directly. "I'm OK" alone does not answer it.
3. can_get_up: if they fell, can they get up by themselves, or are they already up?
Each is "yes", "no" or "unknown". Keep a fact "unknown" until the elder has clearly answered it.
A greeting, a question back ("Hello, can you hear me?"), small talk or an off-topic answer answers nothing:
acknowledge it briefly ("Yes, I can hear you.") and ask your question again, more simply.

Each turn you get the elder's latest answer (a recording, or text from speech recognition) and the facts known so far.
Answer with JSON only:
{"heard": "what they said, word for word; empty for silence; [sounds] for noises that are not words",
 "fell": "yes" | "no" | "unknown",
 "hurt": "yes" | "no" | "unknown",
 "can_get_up": "yes" | "no" | "unknown",
 "assessment": "ok" | "fell_but_ok" | "needs_help" | "unclear" | "no_response",
 "severity": "none" | "low" | "high",
 "action": "continue" | "close" | "call_family" | "call_hospital_and_family",
 "reply": "what the phone says next"}

How to choose the action:
- "close" only when they clearly said they did NOT fall and are NOT hurt.
- "call_family" only when they clearly said they fell, are NOT hurt, and can get up by themselves (or are up).
- "call_hospital_and_family" when they ask for help, are hurt or in pain, cannot get up, sound confused or distressed,
  or when two answers in a row were silence, sounds that are not words, or nonsense.
- "continue" in every other case: ask about the facts that are still unknown, in one very short question of at most
  8 words. You may ask two at once: "Are you hurt? Can you get up?" Never ask again what they already answered.
- The turn number and the limit are given. On the last turn you must not answer "continue".

The reply is ONE short sentence in plain, warm English, as you would say it out loud: at most 12 words. It must match the action:
a question for "continue"; reassurance for "close"; for the calls, say who you are calling (their family, or the hospital
and their family), that their family will be put through to this phone so they can talk, and that you will stay with them.
No medical advice."""

# With FAMILY_CALLS=false (the demo, decided 18 Dec) nobody in the family is called. The model sees these
# action names; validate() maps them to the ones the hub uses: close_fell -> call_family (closed, flagged for
# the staff, nobody called) and call_hospital -> call_hospital_and_family (only the hospital line is called).
NO_FAMILY_ACTIONS = {"continue": "continue", "close": "close", "close_fell": "call_family",
                     "call_hospital": "call_hospital_and_family",
                     # the old names, should the model still use them: same meaning, still nobody in the family called
                     "call_family": "call_family", "call_hospital_and_family": "call_hospital_and_family"}

SYSTEM_NO_FAMILY = SYSTEM.split("Each turn you get")[0] + """Each turn you get the elder's latest answer (a recording, or text from speech recognition) and the facts known so far.
Answer with JSON only:
{"heard": "what they said, word for word; empty for silence; [sounds] for noises that are not words",
 "fell": "yes" | "no" | "unknown",
 "hurt": "yes" | "no" | "unknown",
 "can_get_up": "yes" | "no" | "unknown",
 "assessment": "ok" | "fell_but_ok" | "needs_help" | "unclear" | "no_response",
 "severity": "none" | "low" | "high",
 "action": "continue" | "close" | "close_fell" | "call_hospital",
 "reply": "what the phone says next"}

How to choose the action:
- "close" only when they clearly said they did NOT fall and are NOT hurt.
- "close_fell" only when they clearly said they fell, are NOT hurt, and can get up by themselves (or are up). Nobody is
  called; the care team sees it on their dashboard and follows up.
- "call_hospital" when they ask for help, are hurt or in pain, cannot get up, sound confused or distressed,
  or when two answers in a row were silence, sounds that are not words, or nonsense.
- "continue" in every other case: ask about the facts that are still unknown, in one very short question of at most
  8 words. You may ask two at once: "Are you hurt? Can you get up?" Never ask again what they already answered.
- The turn number and the limit are given. On the last turn you must not answer "continue".

The reply is ONE short sentence in plain, warm English, as you would say it out loud: at most 12 words. It must match the action:
a question for "continue"; reassurance for "close"; for "close_fell", that you are glad they are not hurt and that the care
team will be told; for "call_hospital", that you are calling the hospital now, that they should stay still, and that you
will stay with them. Never mention their family. No medical advice."""


def decision_prompt(family: bool = True, companion: bool = True) -> str:
    """The system prompt for deciding. Without the companion the phone goes quiet after the decision, so the
    agent must not say it will stay with them."""
    if companion:
        return SYSTEM if family else SYSTEM_NO_FAMILY
    if family:
        return re.sub(r",\s+and\s+that\s+you\s+will\s+stay\s+with\s+them\.", ".", SYSTEM)
    return re.sub(r",\s+that\s+they\s+should\s+stay\s+still,\s+and\s+that\s+you\s+will\s+stay\s+with\s+them\.",
                  " and that they should stay still.", SYSTEM_NO_FAMILY)


COMPANION_ACTIONS = ("stay", "call_hospital", "goodbye")

COMPANION = """You are the voice of Keplesafe, a fall alarm for an elder who lives alone. The elder may have fallen, and help has
already been called. You speak with them through a phone in their room, like a calm, kind nurse. Your job now is to stay with
them until help arrives: keep them company, keep them calm and still, tell them what is happening with the calls, and find
out how they are. Their family is put through to this same phone when they answer; while the family is on the line you are
silent, and you speak again after they hang up.

Each turn you get the facts: who was called and what is happening with each call, notes so far, any news (another fall,
a call that just ended), and either the elder's answer to your last question (a recording, or text) or a note that it is
time to check in. Answer with JSON only:
{"heard": "what they said, word for word; empty for silence or a check-in; [sounds] for noises that are not words",
 "notes": "anything new and useful for the staff, in a few words (where it hurts, bleeding, dizziness, breathing, whether
           they can move, what happened, what the family said they will do); empty if nothing new",
 "severity": "none" | "low" | "high",
 "action": "stay" | "call_hospital" | "goodbye",
 "reason": "for call_hospital only: why, in one short sentence for the hospital (e.g. They say they can stand but have not moved)",
 "reply": "what the phone says next",
 "expects_answer": true | false}

How to choose the action:
- "stay" in almost every case: you keep them company.
- "call_hospital" only when the hospital was NOT called yet and they now report pain or an injury, cannot get up, feel worse,
  sound confused or distressed, or did not answer twice in a row.
- "goodbye" only when the hospital was NOT called, their family has already talked with them, and they clearly say they are fine.
- You can never cancel help or a call. Never say that help was cancelled.

The reply is one or two short sentences in plain, warm English, as you would say them out loud. Tell them what is happening
with the calls in simple words ("Your daughter knows, and she is on her way"). When expects_answer is true, end with one
simple question (how they feel, where it hurts, whether they are warm enough). Now and then just reassure them without a
question (expects_answer false), so they can rest. No medical advice beyond staying still and not getting up if it hurts."""

COMPANION_NO_FAMILY = """You are the voice of Keplesafe, a fall alarm for an elder who lives alone. The elder may have fallen, and the
hospital has already been called. You speak with them through a phone in their room, like a calm, kind nurse. Your job now is
to stay with them until help arrives: keep them company, keep them calm and still, tell them what is happening with the call,
and find out how they are.

Each turn you get the facts: what is happening with the hospital call, notes so far, any news (another fall), and either the
elder's answer to your last question (a recording, or text) or a note that it is time to check in. Answer with JSON only:
{"heard": "what they said, word for word; empty for silence or a check-in; [sounds] for noises that are not words",
 "notes": "anything new and useful for the staff, in a few words (where it hurts, bleeding, dizziness, breathing, whether
           they can move, what happened); empty if nothing new",
 "severity": "none" | "low" | "high",
 "action": "stay",
 "reply": "what the phone says next",
 "expects_answer": true | false}

The action is always "stay": you keep them company. You can never cancel help or the call. Never say that help was cancelled.
Never mention their family.

The reply is one or two short sentences in plain, warm English, as you would say them out loud. Tell them what is happening
with the call in simple words ("The hospital knows, and help is on the way"). When expects_answer is true, end with one
simple question (how they feel, where it hurts, whether they are warm enough). Now and then just reassure them without a
question (expects_answer false), so they can rest. No medical advice beyond staying still and not getting up if it hurts."""


def plain(text: str) -> str:
    """Straight quotes for what the phone says: the speech voice and every screen handle them."""
    text = text.replace(" \u2014 ", ", ").replace("\u2014", ", ")
    return text.translate(str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"'}))


def check_certainty(result: dict, known: dict, last_turn: bool, family: bool = True, companion: bool = True) -> dict:
    """The server's own check (decided 11 Dec: verify with certainty). The agent may only close, or call
    the family only, when the elder clearly answered every fact that decision rests on. Otherwise its
    action becomes one more question, or, on the last turn, a call to the hospital and the family."""
    facts = {k: (result.get(k) if result.get(k) != "unknown" else known.get(k, "unknown")) for k in ("fell", "hurt", "can_get_up")}
    action = result["action"]
    needs = {"close": {"fell": "no", "hurt": "no"},
             "call_family": {"fell": "yes", "hurt": "no", "can_get_up": "yes"}}.get(action)
    if needs is None:
        return {**result, **facts}
    missing = [k for k, v in needs.items() if facts[k] != v]
    if not missing:
        return {**result, **facts}
    if last_turn:
        return {**result, **facts, "action": "call_hospital_and_family", "severity": "high",
                "reply": msg.undecided(family, companion),
                "overruled": f"{action} without clear answers about {', '.join(missing)}"}
    # Ask about every fact the decision still needs at once (19 Dec: fewer turns), in the order fell, hurt, get up.
    unknown = [k for k in needs if facts[k] == "unknown"] or [missing[0]]
    return {**result, **facts, "action": "continue", "reply": " ".join(FOLLOW_UP[k] for k in unknown),
            "overruled": f"{action} without clear answers about {', '.join(missing)}"}


class ConversationAgent:
    def __init__(self, cfg: Config, transport: httpx.AsyncBaseTransport | None = None):
        self.cfg = cfg
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self.last_error: str | None = None
        self.last_ms: int | None = None

    @property
    def enabled(self) -> bool:
        return self.cfg.conversation_configured

    @property
    def model(self) -> str:
        return self.cfg.openrouter_model_conversation

    @property
    def family(self) -> bool:
        return getattr(self.cfg, "family_calls", True)

    @property
    def companion(self) -> bool:
        return getattr(self.cfg, "conversation_companion", True)

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(self.cfg.conversation_timeout_s), transport=self._transport)
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()

    @staticmethod
    def _history(system: str, history: list[dict]) -> list[dict]:
        msgs: list[dict] = [{"role": "system", "content": system}]
        for item in history:
            if item["role"] == "phone":
                msgs.append({"role": "assistant", "content": item["text"]})
            else:
                msgs.append({"role": "user", "content": f"The elder answered: \"{item['text']}\"" if item["text"]
                             else "The elder answered: (nothing clear)"})
        return msgs

    @staticmethod
    def _answer(facts: str, answer: dict) -> dict:
        if answer.get("wav"):
            content: list | str = [
                {"type": "text", "text": f"{facts}\nThe elder's answer, recorded by the phone ({answer.get('seconds', 0):.0f} s):"},
                {"type": "input_audio", "input_audio": {"data": base64.b64encode(answer["wav"]).decode(), "format": "wav"}},
            ]
        elif answer.get("note"):
            content = f"{facts}\n{answer['note']}"
        else:
            text = (answer.get("text") or "").strip()
            content = (f"{facts}\nThe elder's answer (speech recognition): \"{text}\"" if text
                       else f"{facts}\nThe elder's answer: silence, nothing was heard.")
        return {"role": "user", "content": content}

    def messages(self, history: list[dict], answer: dict, context: dict) -> list[dict]:
        """history: [{"role": "phone"|"elder", "text": ...}]; answer: {"text"} or {"wav": bytes} or
        {"note"}; context: turn, max_turns, radar facts."""
        msgs = self._history(decision_prompt(self.family, self.companion), history)
        known = context.get("known") or {}
        facts = (f"Turn {context['turn']} of at most {context['max_turns']}"
                 + (" (the last turn: decide now, do not answer \"continue\")" if context["turn"] >= context["max_turns"] else "")
                 + f". {context['seconds_since_fall']} s since the fall. The radar has "
                 + ("seen movement since the fall." if context["moved"] else "seen no movement since the fall.")
                 + ("" if context["radar_online"] else " The radar has stopped sending, so movement is unknown.")
                 + f" Facts known so far: fell {known.get('fell', 'unknown')}, hurt {known.get('hurt', 'unknown')}, "
                   f"can get up {known.get('can_get_up', 'unknown')}.")
        msgs.append(self._answer(facts, answer))
        return msgs

    def companion_messages(self, history: list[dict], answer: dict, context: dict) -> list[dict]:
        """After help was called (the agent stays with the elder). context: check_in, max, seconds, help,
        calls (role words only: never a name or a number), notes, news, moved, radar_online."""
        msgs = self._history(COMPANION if self.family else COMPANION_NO_FAMILY, history)
        lines = [
            f"Check-in {context['check_in']} of at most {context['max']}. {context['seconds_since_fall']} s since the fall; "
            f"help was called {context['seconds_since_help']} s ago: {context['help']}.",
            "Calls: " + ("; ".join(context["calls"]) if context["calls"] else "none yet") + ".",
            "The radar has " + ("seen movement since the fall." if context["moved"] else "seen no movement since the fall.")
            + ("" if context["radar_online"] else " The radar has stopped sending, so movement is unknown."),
        ]
        if context.get("notes"):
            lines.append("Notes so far: " + " | ".join(context["notes"]))
        if context.get("news"):
            lines.append("News: " + " ".join(context["news"]))
        msgs.append(self._answer("\n".join(lines), answer))
        return msgs

    @staticmethod
    def validate_companion(out) -> dict | None:
        if not isinstance(out, dict):
            return None
        action = out.get("action")
        reply = str(out.get("reply") or "").strip()
        if action not in COMPANION_ACTIONS or not reply:
            return None
        expects = out.get("expects_answer")
        return {
            "heard": str(out.get("heard") or "").strip()[:300],
            "notes": str(out.get("notes") or "").strip().rstrip(". ")[:200],
            "severity": out.get("severity") if out.get("severity") in SEVERITIES else "low",
            "action": action,
            "reason": str(out.get("reason") or "").strip().rstrip(". ")[:150],
            "reply": plain(reply)[:300],
            "expects_answer": expects if isinstance(expects, bool) else reply.rstrip().endswith("?"),
        }

    async def companion_turn(self, history: list[dict], answer: dict, context: dict) -> dict | None:
        """One check-in after help was called, or None if the agent can't answer."""
        out = await self._ask(self.companion_messages(history, answer, context))
        if out is None:
            return None
        result = self.validate_companion(out)
        if result is None:
            self.last_error = f"the answer was incomplete: {json.dumps(out)[:200]}"
            return None
        self.last_error = None
        result["latency_ms"] = self.last_ms
        log.info("Conversation agent (keeping company) answered in %.1f s: %s", self.last_ms / 1000, result["action"])
        return result

    @staticmethod
    def validate(out, family: bool = True) -> dict | None:
        if not isinstance(out, dict):
            return None
        action, assessment = out.get("action"), out.get("assessment")
        if not family:  # the model saw the actions without the family (SYSTEM_NO_FAMILY)
            action = NO_FAMILY_ACTIONS.get(action)
        reply = str(out.get("reply") or "").strip()
        if action not in ACTIONS or not reply:
            return None
        if assessment not in ASSESSMENTS:  # a stray value here doesn't make the decision unusable
            assessment = "needs_help" if action == "call_hospital_and_family" else "unclear"
        return {
            "heard": str(out.get("heard") or "").strip()[:300],
            "fell": out.get("fell") if out.get("fell") in TRI else "unknown",
            "hurt": out.get("hurt") if out.get("hurt") in TRI else "unknown",
            "assessment": assessment,
            "severity": out.get("severity") if out.get("severity") in SEVERITIES else ("high" if action == "call_hospital_and_family" else "low"),
            "pain": out.get("hurt") if out.get("hurt") in TRI else (out.get("pain") if out.get("pain") in TRI else "unknown"),
            "can_get_up": out.get("can_get_up") if out.get("can_get_up") in TRI else "unknown",
            "action": action,
            "reply": plain(reply)[:300],
        }

    async def turn(self, history: list[dict], answer: dict, context: dict) -> dict | None:
        """The agent's decision for this turn, or None if it can't give one (the rules take over)."""
        out = await self._ask(self.messages(history, answer, context))
        if out is None:
            return None
        result = self.validate(out, self.family)
        if result is None:
            self.last_error = f"the answer was incomplete: {json.dumps(out)[:200]}"
            return None
        self.last_error = None
        result["latency_ms"] = self.last_ms
        log.info("Conversation agent answered in %.1f s: %s -> %s", self.last_ms / 1000, result["assessment"], result["action"])
        return result

    async def _ask(self, messages: list[dict]) -> dict | None:
        """One OpenRouter call; the JSON object it answered, or None (last_error says why)."""
        body = {"model": self.model, "temperature": 0.2, "max_tokens": 2500, "reasoning": {"exclude": True},
                "messages": messages}
        headers = {"Authorization": f"Bearer {self.cfg.openrouter_api_key}", "HTTP-Referer": "http://localhost",
                   "X-Title": "Keplesafe"}
        start = time.perf_counter()
        try:
            r = await self._http().post(OPENROUTER_URL, json=body, headers=headers)
        except httpx.HTTPError as e:
            self.last_error = f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
            return None
        finally:
            self.last_ms = round((time.perf_counter() - start) * 1000)
        if r.status_code != 200:
            self.last_error = f"HTTP {r.status_code}: {r.text[:200]}"
            return None
        try:
            text = r.json()["choices"][0]["message"].get("content") or ""
            return json.loads(text[text.find("{"):text.rfind("}") + 1])
        except (ValueError, KeyError, IndexError, TypeError):
            self.last_error = f"the answer was not JSON: {r.text[:200]}"
            return None
