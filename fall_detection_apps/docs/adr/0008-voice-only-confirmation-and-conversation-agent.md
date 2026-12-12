# ADR 0008: Voice-only confirmation with a radar movement check, and an LLM conversation agent that can raise help but not lower it

* **Status:** accepted, 2026-12-09
* **Supersedes (in part):** FallGuard [ADR 0007](../../../fallguard_backup_before_phone_removal_20261209.zip) ("A scripted check-in assistant on the fog node; voice can raise help, only a tap can lower it"). ADR 0007 exists only inside the backup zip.
* **Related:** [REQUIREMENTS.md](../REQUIREMENTS.md) D1–D5 and §5, CNF, AGT, ESC

## Context

ADR 0007 made four rules for FallGuard v1.1.0:
1. The check-in assistant is **scripted, not generated**.
2. **Voice can raise help, but only a tap on the phone can lower it.** The reason given was that "a television saying 'I'm fine' next to an unconscious person would call off the help".
3. After "I fell, but I'm OK", the phone asks **"Can you get up by yourself?"**. The reason was that most very old people who fall cannot get up alone: 80% in Fleming & Brayne, BMJ 2008.
4. A large language model is **rejected for the safety path**. It cannot be reproduced or tested exhaustively, it can invent medical advice, it needs the internet, it sends health talk to a cloud provider, and it adds latency.

The new system changes the situation:
- **No button** (D1). The team decided the elder confirms by voice only, on a dedicated phone in the room. There is nothing to tap.
- **The radar PC only detects and posts** (D6). The hub now runs on a server, and it receives the radar's movement state every 2 s.
- **English only** (D7), and a **React Native (Expo) app** (D12) with on-device speech recognition.
- **The team wants an LLM agent** in the conversation, through OpenRouter on NVIDIA Nemotron (D5).
- **The escalation target changed** (D2). Escalation now calls a hospital line and the family at the same time, instead of FallGuard's family-first rule from ADR 0006.

## Decision

1. **Voice may lower help, but only with the radar's agreement (D4).** A spoken "I'm OK" moves the incident to MOVE_CHECK instead of closing it.
   - The radar must see movement within **1 minute** if it has seen none since the fall, or within **5 minutes** otherwise.
   - If no movement comes, the phone asks again.
   - After two failed checks, the **family** is called and the incident is flagged.
   - Silence escalates as before.
   - A TV can say "I'm fine", but it cannot move like a person in front of the radar. This answers ADR 0007's objection without a button.
2. **ADR 0007's get-up follow-up is kept, with tighter timing (D3).** "I fell, but I'm OK" leads to GET_UP: "Can you get up by yourself?".
   - "Yes", plus radar movement within 1 minute, calls the family only.
   - "No", or silence for 60 s, calls the hospital and the family.

   ADR 0007 allowed 5 minutes here, with a reminder at 2 minutes. 60 s matches the rest of the flow and the recall-first rule.
3. **The keyword parser stays the decision baseline.** It covers English only, handles negations, and lets help words win. It must work alone, and every test in CP2 runs with the agent switched off.
4. **The LLM conversation agent is allowed, with one-way power (D5, AGT).**
   - **It can raise help.** HELP from either the agent or the parser escalates.
   - **It cannot lower help on its own.** OK or FELL_OK counts only when the parser agrees. Otherwise the phone asks the elder to confirm with the fixed phrase.
   - **It never delays a decision.** The timers never wait for it. After a 3 s timeout, invalid JSON, or an outage, the parser decides alone.
   - **Its sentences are limited.**
     - The first question and the escalation announcement stay fixed.
     - The agent words only the follow-ups and the comfort.
     - It gives no medical advice and never tells the elder they are fine.
   - **It sees little.** It receives only the transcript and the room.
5. **Escalation calls the hospital line and the family together (D2).** The call message carries the radar context ("the sensor has / has not seen movement since"), which keeps ADR 0006's idea of using the radar's view. ADR 0006's "still moving → family first, emergency after 180 s" timing is not used. **119 is never called automatically.**

## Alternatives considered

| Alternative | Why not |
|---|---|
| Keep tap-to-cancel | There is no button by decision (D1), and a person on the floor may not reach the phone. |
| Voice cancel without a radar check | This is ADR 0007's TV case: a false "I'm fine" would call off real help. |
| Let the LLM decide on its own | It is unpredictable, needs the internet, and can be wrong in the dangerous direction. ADR 0007's reasons still hold. |
| No LLM, keywords only | It works, and it remains the fallback. But keywords miss free-form answers like "my leg won't move", and the team wants a conversation that can follow up and comfort. |
| "I fell but I'm OK" → call the hospital at once | It is simpler, but it calls the hospital for falls without injury. Asking whether they can get up first separates the two cases, and silence still escalates. |

## Consequences

- **More family-only calls.** Elders who say "I'm OK" but then sit very still will get extra family calls. This is accepted under recall first (ADR 0001).
- **New tests are required:**
  - parser negation tests;
  - the CP2 scenario tests, including the TV case;
  - a set of about 40 phrases for the agent, which must show that no help phrase ever cancels;
  - a measured agent reply time.
- **Privacy changes:**
  - With the agent on, the elder's words go to OpenRouter and the model provider. They are kept to the transcript and the room, on paid model variants, with providers that train on prompts excluded.
  - With on-device recognition in the Expo app, audio never leaves the phone.
- **Internet dependence.** The agent and online speech recognition need the internet, and so do the calls. When the agent is unavailable, the parser takes over. The timers on the server escalate even if the phone goes silent.
- **Not clinically reviewed.** The wording is still not reviewed by a clinician, as in ADR 0007. A review remains an open issue before any real use.
