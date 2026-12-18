// What the server does (GET /api/v1/settings), read once before the first render so every label matches
// it. It changes only when the server restarts with another .env; reload the page then.
import { OUTCOME_LABEL } from "@/lib/colors";

export type Settings = {
  /** false (FAMILY_CALLS=false, the demo): the family is never called; only the hospital line is. */
  family_calls: boolean;
  real_calls: boolean;
  chat: { enabled: boolean; model: string | null };
};

export const settings: Settings = { family_calls: true, real_calls: false, chat: { enabled: false, model: null } };

/** Who an escalation calls, in words: "the hospital and the family", or "the hospital". */
export const helpWords = () => (settings.family_calls ? "the hospital and the family" : "the hospital");

/** The label of the family_only outcome and its counts. */
export const familyOnlyLabel = () => (settings.family_calls ? "Family-only calls" : "Falls without injury");

export async function loadSettings(): Promise<void> {
  try {
    const res = await fetch("/api/v1/settings", { signal: AbortSignal.timeout(3000) });
    if (res.ok) Object.assign(settings, await res.json());
  } catch {
    // the server isn't answering yet: keep the defaults; the pages show the connection error themselves
  }
  // family_only stays the outcome's name in the data: a fall handled without the hospital
  if (!settings.family_calls) OUTCOME_LABEL.family_only = "Fell, not hurt";
}
