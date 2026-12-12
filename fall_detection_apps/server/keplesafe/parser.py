"""What did the elder answer? (docs/REQUIREMENTS.md §5.5, CNF-3)

The English keyword rules of FallGuard's alerting/assistant.py `understand()`, unchanged, plus
`classify()`, which turns them into the classes the API returns.

The order is deliberately pessimistic: anything that asks for help wins over anything that says
"I'm fine", and negations are removed first ("I don't need help" is not a call for help, "not
OK" is). A doubtful transcript may raise the alarm but never lower it."""
from __future__ import annotations

import re


def _rx(*patterns: str) -> re.Pattern:
    return re.compile("|".join(f"(?:{p})" for p in patterns))


# Phrases that contain an alarming word but mean the opposite. Removed before anything else.
NEGATED = _rx(
    r"\b(?:no|don'?t|do not|doesn'?t|won'?t)\s+(?:need\s+)?(?:any\s+)?help\b",
    r"\bno need (?:for|of) help\b",
    r"\bwithout (?:any )?help\b",
    r"\bno help (?:needed|required)\b",
    r"\bno\s+(?:pain|injur\w*|blood|bleeding)\b",
    r"\bnothing\s+(?:hurts|is broken)\b",
    r"\b(?:not|isn'?t|doesn'?t|don'?t)\s+(?:hurt\w*|bleed\w*|injur\w*|broken|in pain)\b",
    r"\bnot (?:an? )?emergency\b",
    r"\bno ambulance\b",
)
HELP = _rx(
    r"\bhelp\b", r"\bambulance\b", r"\bemergency\b", r"\b(?:911|112|119|999)\b", r"\bhurts?\b", r"\bhurting\b",
    r"\bpain(?:ful)?\b", r"\binjur\w*", r"\bbleed\w*", r"\bblood\b", r"\bbroken?\b", r"\bbroke\b", r"\bdizzy\b",
    r"\bfaint\w*", r"\bchest\b", r"\bbreath\w*", r"\bunconscious\b", r"\b(?:can'?t|cannot|can not) move\b",
    r"\bnot\s+(?:feeling\s+)?(?:ok|okay|fine|alright|all right|good|well|great)\b",
    r"\b(?:don'?t|do not)\s+feel\s+(?:ok|okay|good|well|right|fine)\b",
    r"\bcall\s+(?:my|the|an?|someone|somebody|for)\b",
)
CANT_GET_UP = _rx(
    r"\b(?:can'?t|cannot|can not|couldn'?t|could not|unable to|not able to)\s+(?:get|pull myself|push myself)\s+(?:back\s+)?up\b",
    r"\b(?:can'?t|cannot|can not|couldn'?t|could not|unable to|not able to)\s+stand\b",
    r"\bstuck\b",
)
UP = _rx(
    r"\b(?:i'?m|i am)\s+(?:back\s+)?(?:up|standing|on my feet)\b",
    r"\bgot\s+(?:myself\s+)?(?:back\s+)?up\b",
    r"\bback on my feet\b",
    r"\bi\s+(?:can|could)\s+(?:get|stand)\s+up\b",
    r"\b(?:i'?m|i am) sitting\b",
)
NOT_FELL = _rx(
    r"\b(?:didn'?t|did not|never|haven'?t|have not)\s+(?:fall|fallen)\b",
    r"\bno\s+fall\b",
    r"\bnot\s+(?:a\s+)?fall\b",
    r"\bfalse alarm\b",
    r"\bnothing happened\b",
)
FELL = _rx(r"\b(?:fell|fallen|tripped|slipped)\b", r"\bi fall\b")
OK = _rx(r"\b(?:ok|okay|o\.k\.|fine|alright|all right|good|great)\b")
# Keplesafe addition: "I can" (in GET_UP) is YES, as in §5.5.
YES = _rx(r"^(?:yes|yeah|yep|yup|sure|of course)\b", r"^(?:i think )?i (?:can|could)(?: do it)?$")
NO = _rx(r"^(?:no|nope|not really)\b", r"^i (?:can'?t|cannot)$")


def normalise(text: str) -> str:
    s = " ".join(str(text or "").lower().replace("’", "'").replace("‘", "'").split())
    return s.strip(" .!?,;:")


def understand(text: str, step: str = "ask") -> str | None:
    """FallGuard's answer for this step: help, cant_get_up, fell_ok, ok or up; None when unclear.
    `step` is "ask" (Are you OK?) or "follow_up" (Can you get up?)."""
    s = normalise(text)
    if not s:
        return None
    s = " ".join(NEGATED.sub(" ", s).split())
    if HELP.search(s):
        return "help"
    if CANT_GET_UP.search(s):
        return "cant_get_up"
    if step == "follow_up" and NO.search(s):
        return "cant_get_up"
    up = bool(UP.search(s)) or (step == "follow_up" and bool(YES.search(s)))
    not_fell = bool(NOT_FELL.search(s))
    fell = bool(FELL.search(s)) and not not_fell
    ok = bool(OK.search(s)) or not_fell
    if step == "follow_up":
        return "up" if (up or (ok and not fell)) else None
    if up:
        return "fell_ok"  # "I fell but I'm up again"
    if fell:
        return "fell_ok" if ok else None  # "I fell" alone says nothing about being OK: ask again
    return "ok" if ok else None


LOWERING = ("ok", "fell_ok", "yes")


def classify(text: str, state: str, confidence: float | None = None, min_confidence: float = 0.35) -> str:
    """The class the API returns (docs/API.md §3.2): ok, fell_ok, help, yes, no or unclear.

    While asking "Are you OK?", "I can't get up" counts as help. While asking "Can you get up?"
    (state get_up), the answers are yes, no or help. A transcript the phone was unsure about
    (0 < confidence < min_confidence) can still raise help, but an OK in it counts as unclear.
    Confidence 0 means the phone did not say, and is not held against the answer."""
    if state == "get_up":
        cls = {"help": "help", "cant_get_up": "no", "up": "yes"}.get(understand(text, "follow_up") or "", "unclear")
    else:
        cls = {"help": "help", "cant_get_up": "help", "fell_ok": "fell_ok", "ok": "ok"}.get(
            understand(text, "ask") or "", "unclear"
        )
    if cls in LOWERING and confidence is not None and 0 < confidence < min_confidence:
        return "unclear"
    return cls
