// Speaking (expo-speech) and listening (expo-speech-recognition), en-US only (D7).
// The phone never listens while it speaks (CNF-2): the controller always awaits
// speak() before it calls listen().

import * as Speech from "expo-speech";
import { Platform } from "react-native";
import { playUrl, stopUrl } from "./speech-player";

// ------------------------------------------------------------------ speaking

// One voice for everything the phone says (decided 11 Dec): the server's human-sounding female
// voice (Kokoro "af_heart", docs/API.md §3.6), for the fixed sentences and the agent's alike. Every
// sentence asks the server first; only a sentence the server can't give is said by the phone's own
// voice, and then by the most natural female English voice the phone has.
let speechSource: { serverUrl: string; token: string } | null = null;

export function setServerVoice(serverUrl: string, token: string): void {
  speechSource = { serverUrl, token };
}

/** Speaks the text and resolves when it has been said, or stopped. */
export async function speak(text: string): Promise<void> {
  if (speechSource) {
    const url = `${speechSource.serverUrl}/api/v1/phone/speech?text=${encodeURIComponent(text)}&token=${encodeURIComponent(speechSource.token)}`;
    if (await playUrl(url)) return;
  }
  await speakWithPhoneVoice(text);
}

// The fallback voice: undefined = the phone's default; null = not chosen yet.
let fallbackVoice: string | undefined | null = null;

/** Prefers natural or enhanced female en-US voices (Edge "Aria"/"Jenny", "Google US English",
 *  Android's female Google voices), and avoids the male ones some systems use by default. */
async function chooseFallbackVoice(): Promise<string | undefined> {
  if (fallbackVoice !== null) return fallbackVoice;
  try {
    const voices = await Promise.race([
      Speech.getAvailableVoicesAsync(),
      new Promise<Speech.Voice[]>((resolve) => setTimeout(() => resolve([]), 2000)),
    ]);
    const english = voices.filter((v) => (v.language ?? "").toLowerCase().replace("_", "-").startsWith("en-us"));
    const score = (v: Speech.Voice) => {
      const n = `${v.name} ${v.identifier}`.toLowerCase();
      let s = 0;
      if (/natural|neural|online/.test(n)) s += 4;
      if (v.quality === Speech.VoiceQuality.Enhanced) s += 3;
      if (/aria|jenny|ava|emma|michelle|samantha|zira|google us english|female|-sfg-|-tpf-|-tpc-|-iob-|-iog-/.test(n)) s += 2;
      if (/\b(david|mark|guy|male|christopher|eric)\b|-iol-|-iom-|-tpd-/.test(n)) s -= 5;
      return s;
    };
    fallbackVoice = english.sort((a, b) => score(b) - score(a))[0]?.identifier;
  } catch {
    fallbackVoice = undefined;
  }
  return fallbackVoice;
}

async function speakWithPhoneVoice(text: string): Promise<void> {
  const voice = await chooseFallbackVoice();
  return new Promise((resolve) => {
    let finished = false;
    // Some engines never report the end (a browser without voices, for example): don't wait forever.
    const words = text.split(/\s+/).filter(Boolean).length;
    const fallback = setTimeout(() => done(), Math.max(4000, words * 650 + 3000));
    function done() {
      if (finished) return;
      finished = true;
      clearTimeout(fallback);
      resolve();
    }
    try {
      Speech.speak(text, { language: "en-US", voice, rate: 0.9, pitch: 1.0, volume: 1.0, onDone: done, onStopped: done, onError: done });
    } catch {
      done();
    }
  });
}

export function stopSpeaking(): void {
  stopUrl();
  Speech.stop().catch(() => undefined);
}

// ------------------------------------------------------------------ listening

type RecognitionPackage = typeof import("expo-speech-recognition");

// The recognizer is a native module: Expo Go doesn't include it, so loading it can fail.
// Without it the app still runs, and the answers are typed instead (testing only).
let recognition: RecognitionPackage | null = null;
try {
  // A plain import would crash the whole app in Expo Go; require() lets it fail here instead.
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  recognition = require("expo-speech-recognition") as RecognitionPackage;
} catch {
  recognition = null;
}

export function recognitionAvailable(): boolean {
  if (!recognition) return false;
  try {
    return recognition.ExpoSpeechRecognitionModule.isRecognitionAvailable();
  } catch {
    return false;
  }
}

/** Asks for the microphone (and, on iOS, speech recognition). True when allowed. */
export async function requestMicrophone(): Promise<boolean> {
  if (Platform.OS === "web") {
    // The browser asks the first time the microphone is used; ask now, while the user is here.
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      stream.getTracks().forEach((track) => track.stop());
      return true;
    } catch {
      return false;
    }
  }
  if (!recognition) return false;
  try {
    const result = await recognition.ExpoSpeechRecognitionModule.requestPermissionsAsync();
    return result.granted;
  } catch {
    return false;
  }
}

export type Heard = {
  text: string;
  confidence: number;
  alternatives: string[];
  /** Set when listening can't work at all, e.g. the microphone was refused. */
  problem?: "microphone-refused" | "unavailable";
};

export type Listening = { result: Promise<Heard>; cancel: () => void };

const NOTHING: Heard = { text: "", confidence: 0, alternatives: [] };

// Words the elder is asked to say: a hint that improves recognition where supported.
const EXPECTED = ["I'm OK", "I'm fine", "help", "help me", "yes", "no", "I fell but I'm OK", "I can't get up"];

/**
 * Listens until a sentence is heard or the window ends. The recognizer stops after
 * a short silence, so it is restarted until the window ends. Resolves with an empty
 * text when nothing was heard.
 */
export function listen(windowMs: number, onPartial: (text: string) => void): Listening {
  if (!recognition) return { result: Promise.resolve({ ...NOTHING, problem: "unavailable" }), cancel: () => undefined };
  const mod = recognition.ExpoSpeechRecognitionModule;
  const until = Date.now() + windowMs;
  const subscriptions: { remove: () => void }[] = [];
  let settled = false;
  let lastPartial = "";
  let errorsInARow = 0;
  let restartTimer: ReturnType<typeof setTimeout> | null = null;
  let windowTimer: ReturnType<typeof setTimeout> | null = null;
  let resolveResult: (heard: Heard) => void = () => undefined;
  const result = new Promise<Heard>((resolve) => (resolveResult = resolve));

  function finish(heard: Heard) {
    if (settled) return;
    settled = true;
    if (windowTimer) clearTimeout(windowTimer);
    if (restartTimer) clearTimeout(restartTimer);
    subscriptions.forEach((s) => s.remove());
    try {
      mod.abort();
    } catch {
      // Already stopped.
    }
    resolveResult(heard);
  }

  function startSession() {
    if (settled) return;
    if (Date.now() >= until) return finish(NOTHING);
    try {
      mod.start({
        lang: "en-US",
        interimResults: true,
        maxAlternatives: 3,
        continuous: false,
        contextualStrings: EXPECTED,
      });
    } catch {
      scheduleRestart();
    }
  }

  function scheduleRestart() {
    if (settled) return;
    // Back off when the recognizer keeps failing (no network, busy), so it doesn't spin.
    const delay = Math.min(3000, 300 * 2 ** Math.min(errorsInARow, 4));
    restartTimer = setTimeout(startSession, delay);
  }

  subscriptions.push(
    mod.addListener("result", (event) => {
      const best = event.results[0];
      const text = best?.transcript.trim() ?? "";
      if (!event.isFinal) {
        if (text) {
          lastPartial = text;
          onPartial(text);
        }
        return;
      }
      if (!text) return;
      errorsInARow = 0;
      finish({
        text,
        confidence: best.confidence >= 0 ? best.confidence : 0,
        alternatives: event.results.slice(1).map((r) => r.transcript.trim()).filter(Boolean),
      });
    }),
  );
  subscriptions.push(
    mod.addListener("error", (event) => {
      if (event.error === "not-allowed" || event.error === "service-not-allowed") {
        finish({ ...NOTHING, problem: "microphone-refused" });
        return;
      }
      if (event.error !== "no-speech" && event.error !== "aborted") errorsInARow += 1;
      // "end" follows every error and restarts the session.
    }),
  );
  subscriptions.push(
    mod.addListener("end", () => {
      if (settled) return;
      // Some engines end without a final result: use what was heard so far.
      if (lastPartial) return finish({ text: lastPartial, confidence: 0.5, alternatives: [] });
      scheduleRestart();
    }),
  );

  windowTimer = setTimeout(() => finish(lastPartial ? { text: lastPartial, confidence: 0.5, alternatives: [] } : NOTHING), windowMs);
  startSession();
  return { result, cancel: () => finish(NOTHING) };
}
