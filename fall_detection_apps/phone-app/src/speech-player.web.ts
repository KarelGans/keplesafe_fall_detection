// Plays the server's spoken sentence (a WAV from /api/v1/phone/speech) in the browser.

let current: { audio: HTMLAudioElement; stop: () => void } | null = null;

/**
 * Resolves true once the sentence has been played (or stopped), false if it could not be loaded
 * in time, so the caller can say it with the browser's own voice instead. The server makes the
 * sentence the phone waits for first, in well under a second; 15 s only covers a busy laptop.
 */
export function playUrl(url: string, loadTimeoutMs = 15_000): Promise<boolean> {
  stopUrl();
  return new Promise((resolve) => {
    const audio = new Audio(url);
    let settled = false;
    let started = false;
    const finish = (ok: boolean) => {
      if (settled) return;
      settled = true;
      clearTimeout(loadTimer);
      clearTimeout(playTimer);
      audio.pause();
      audio.removeAttribute("src");
      if (current?.audio === audio) current = null;
      resolve(ok);
    };
    const loadTimer = setTimeout(() => finish(started), loadTimeoutMs);
    let playTimer: ReturnType<typeof setTimeout> | undefined;
    audio.onplaying = () => {
      started = true;
      clearTimeout(loadTimer);
      const seconds = Number.isFinite(audio.duration) ? audio.duration : 15;
      playTimer = setTimeout(() => finish(true), (seconds + 3) * 1000);
    };
    audio.onended = () => finish(true);
    audio.onerror = () => finish(started);
    audio.play().catch(() => finish(false));
    current = { audio, stop: () => finish(true) };
  });
}

export function stopUrl(): void {
  current?.stop();
}
