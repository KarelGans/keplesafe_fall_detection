// Alert chime generated with the Web Audio API (no audio files).
// Browsers only allow sound after the first click on the page, so the top bar
// shows "Click to enable sound" until then (DASHBOARD.md §2).

import { useSyncExternalStore } from "react";

let ctx: AudioContext | null = null;
let muted = false;
const listeners = new Set<() => void>();
let snapshot = { ready: false, muted: false };

function publish() {
  snapshot = { ready: ctx?.state === "running", muted };
  listeners.forEach((l) => l());
}

export async function enableSound(): Promise<void> {
  try {
    ctx ??= new AudioContext();
    if (ctx.state !== "running") await ctx.resume();
  } catch {
    // Sound stays off; the banner still shows every alert.
  }
  publish();
}

export function setMuted(value: boolean) {
  muted = value;
  publish();
}

export function useSoundState() {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => snapshot,
  );
}

/** "alert": two tones, once. "urgent": four tones (repeated by the caller). */
export function playChime(kind: "alert" | "urgent") {
  if (!ctx || ctx.state !== "running" || muted) return;
  const tones = kind === "urgent" ? [880, 660, 880, 660] : [880, 660];
  let t = ctx.currentTime + 0.02;
  for (const freq of tones) {
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sine";
    osc.frequency.value = freq;
    gain.gain.setValueAtTime(0.0001, t);
    gain.gain.exponentialRampToValueAtTime(0.22, t + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, t + 0.26);
    osc.connect(gain).connect(ctx.destination);
    osc.start(t);
    osc.stop(t + 0.3);
    t += 0.3;
  }
}
