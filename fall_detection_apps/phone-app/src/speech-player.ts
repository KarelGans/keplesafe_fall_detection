// Plays the server's spoken sentence (a WAV from /api/v1/phone/speech) on the phone, with expo-audio.
// The browser version is speech-player.web.ts.

import { createAudioPlayer, type AudioPlayer } from "expo-audio";

let current: { player: AudioPlayer; stop: () => void } | null = null;

/**
 * Resolves true once the sentence has been played (or stopped), false if it could not be loaded
 * in time, so the caller can say it with the phone's own voice instead. The server makes the
 * sentence the phone waits for first, in well under a second; 15 s only covers a busy laptop.
 */
export function playUrl(url: string, loadTimeoutMs = 15_000): Promise<boolean> {
  stopUrl();
  return new Promise((resolve) => {
    let player: AudioPlayer;
    try {
      player = createAudioPlayer({ uri: url });
    } catch {
      resolve(false);
      return;
    }
    let settled = false;
    let started = false;
    const finish = (ok: boolean) => {
      if (settled) return;
      settled = true;
      clearTimeout(loadTimer);
      clearTimeout(playTimer);
      subscription.remove();
      try {
        player.remove();
      } catch {
        // Already released.
      }
      if (current?.player === player) current = null;
      resolve(ok);
    };
    const loadTimer = setTimeout(() => finish(started), loadTimeoutMs);
    let playTimer: ReturnType<typeof setTimeout> | undefined;
    const subscription = player.addListener("playbackStatusUpdate", (status) => {
      if (status.isLoaded && !started) {
        started = true;
        clearTimeout(loadTimer);
        // Never wait forever for the end: the sentence's length plus a margin.
        playTimer = setTimeout(() => finish(true), ((status.duration || 15) + 3) * 1000);
        player.play();
      }
      if (status.didJustFinish) finish(true);
    });
    current = { player, stop: () => finish(true) };
  });
}

export function stopUrl(): void {
  current?.stop();
}
