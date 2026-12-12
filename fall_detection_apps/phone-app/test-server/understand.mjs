// What did the elder answer? English keyword rules, ported from FallGuard's
// alerting/assistant.py (understand). The real hub will use the Python original;
// this copy lets the test server classify answers the same way (CNF-3).
//
// Order is deliberately pessimistic: anything that asks for help wins over
// anything that says "I'm fine", and negations are removed first
// ("I don't need help" is not a call for help, "not OK" is).

const rx = (flags, ...patterns) => new RegExp(patterns.map((p) => `(?:${p})`).join("|"), flags);

// Phrases that contain an alarming word but mean the opposite. Removed before matching.
const NEGATED = rx(
  "g",
  String.raw`\b(?:no|don'?t|do not|doesn'?t|won'?t)\s+(?:need\s+)?(?:any\s+)?help\b`,
  String.raw`\bno need (?:for|of) help\b`,
  String.raw`\bwithout (?:any )?help\b`,
  String.raw`\bno help (?:needed|required)\b`,
  String.raw`\bno\s+(?:pain|injur\w*|blood|bleeding)\b`,
  String.raw`\bnothing\s+(?:hurts|is broken)\b`,
  String.raw`\b(?:not|isn'?t|doesn'?t|don'?t)\s+(?:hurt\w*|bleed\w*|injur\w*|broken|in pain)\b`,
  String.raw`\bnot (?:an? )?emergency\b`,
  String.raw`\bno ambulance\b`,
);

const HELP = rx(
  "",
  String.raw`\bhelp\b`, String.raw`\bambulance\b`, String.raw`\bemergency\b`, String.raw`\b(?:911|112|119|999)\b`,
  String.raw`\bhurts?\b`, String.raw`\bhurting\b`, String.raw`\bpain(?:ful)?\b`, String.raw`\binjur\w*`,
  String.raw`\bbleed\w*`, String.raw`\bblood\b`, String.raw`\bbroken?\b`, String.raw`\bbroke\b`, String.raw`\bdizzy\b`,
  String.raw`\bfaint\w*`, String.raw`\bchest\b`, String.raw`\bbreath\w*`, String.raw`\bunconscious\b`,
  String.raw`\b(?:can'?t|cannot|can not) move\b`,
  String.raw`\bnot\s+(?:feeling\s+)?(?:ok|okay|fine|alright|all right|good|well|great)\b`,
  String.raw`\b(?:don'?t|do not)\s+feel\s+(?:ok|okay|good|well|right|fine)\b`,
  String.raw`\bcall\s+(?:my|the|an?|someone|somebody|for)\b`,
);

const CANT_GET_UP = rx(
  "",
  String.raw`\b(?:can'?t|cannot|can not|couldn'?t|could not|unable to|not able to)\s+(?:get|pull myself|push myself)\s+(?:back\s+)?up\b`,
  String.raw`\b(?:can'?t|cannot|can not|couldn'?t|could not|unable to|not able to)\s+stand\b`,
  String.raw`\bstuck\b`,
);

const UP = rx(
  "",
  String.raw`\b(?:i'?m|i am)\s+(?:back\s+)?(?:up|standing|on my feet)\b`,
  String.raw`\bgot\s+(?:myself\s+)?(?:back\s+)?up\b`,
  String.raw`\bback on my feet\b`,
  String.raw`\bi\s+(?:can|could)\s+(?:get|stand)\s+up\b`,
  String.raw`\b(?:i'?m|i am) sitting\b`,
);

const NOT_FELL = rx(
  "",
  String.raw`\b(?:didn'?t|did not|never|haven'?t|have not)\s+(?:fall|fallen)\b`,
  String.raw`\bno\s+fall\b`,
  String.raw`\bnot\s+(?:a\s+)?fall\b`,
  String.raw`\bfalse alarm\b`,
  String.raw`\bnothing happened\b`,
);

const FELL = rx("", String.raw`\b(?:fell|fallen|tripped|slipped)\b`, String.raw`\bi fall\b`);
const OK = rx("", String.raw`\b(?:ok|okay|o\.k\.|fine|alright|all right|good|great)\b`);
const YES = rx("", String.raw`^(?:yes|yeah|yep|yup|sure|of course)\b`);
const NO = rx("", String.raw`^(?:no|nope|not really)\b`, String.raw`^i (?:can'?t|cannot)$`);

export function normalise(text) {
  const s = String(text ?? "")
    .toLowerCase()
    .replace(/[’‘]/g, "'")
    .split(/\s+/)
    .filter(Boolean)
    .join(" ");
  return s.replace(/^[\s.!?,;:]+|[\s.!?,;:]+$/g, "");
}

/** FallGuard's answer for this step: "help", "cant_get_up", "fell_ok", "ok", "up", or null when unclear. */
export function understand(text, step = "ask") {
  let s = normalise(text);
  if (!s) return null;
  s = s.replace(NEGATED, " ").split(/\s+/).filter(Boolean).join(" ");
  if (HELP.test(s)) return "help";
  if (CANT_GET_UP.test(s)) return "cant_get_up";
  if (step === "follow_up" && NO.test(s)) return "cant_get_up";
  const up = UP.test(s) || (step === "follow_up" && YES.test(s));
  const notFell = NOT_FELL.test(s);
  const fell = FELL.test(s) && !notFell;
  const ok = OK.test(s) || notFell;
  if (step === "follow_up") return up || (ok && !fell) ? "up" : null;
  if (up) return "fell_ok";
  if (fell) return ok ? "fell_ok" : null;
  return ok ? "ok" : null;
}

/**
 * The class the API returns (API.md §3.2): ok, fell_ok, help, yes, no or unclear.
 * While asking "Are you OK?", "I can't get up" counts as help (CNF-3).
 * While asking "Can you get up?", the answers are yes, no or help.
 */
export function classify(text, state) {
  if (state === "get_up") {
    const r = understand(text, "follow_up");
    if (r === "help") return "help";
    if (r === "cant_get_up") return "no";
    if (r === "up") return "yes";
    return "unclear";
  }
  const r = understand(text, "ask");
  if (r === "help" || r === "cant_get_up") return "help";
  if (r === "fell_ok") return "fell_ok";
  if (r === "ok") return "ok";
  return "unclear";
}
