// A small WAV writer: 16-bit mono PCM, the format the conversation agent hears (docs/API.md §3.2b).

export type Recording = {
  /** The WAV file, base64. Empty when nothing could be recorded. */
  wavBase64: string;
  seconds: number;
  /** A voice was heard (false: nobody spoke while it waited). */
  speech?: boolean;
  /** How long it waited for the voice to start. */
  waitedS?: number;
  /** Set when recording can't work at all. */
  problem?: "microphone-refused" | "unavailable";
};

export type RecordingHandle = { result: Promise<Recording>; cancel: () => void };

/** Wait up to waitS for a voice; then record until endSilenceS of quiet, at most talkS (speech-gate.ts). */
export type RecordOptions = { waitS: number; talkS: number; endSilenceS: number; onVoice?: () => void };

/** Mono 16-bit samples at `rate` Hz → a complete WAV file. */
export function encodeWav(samples: Int16Array, rate: number): Uint8Array {
  const dataBytes = samples.length * 2;
  const out = new Uint8Array(44 + dataBytes);
  const view = new DataView(out.buffer);
  const text = (offset: number, s: string) => {
    for (let i = 0; i < s.length; i++) out[offset + i] = s.charCodeAt(i);
  };
  text(0, "RIFF");
  view.setUint32(4, 36 + dataBytes, true);
  text(8, "WAVE");
  text(12, "fmt ");
  view.setUint32(16, 16, true); // fmt chunk size
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, rate, true);
  view.setUint32(28, rate * 2, true); // bytes per second
  view.setUint16(32, 2, true); // block align
  view.setUint16(34, 16, true); // bits per sample
  text(36, "data");
  view.setUint32(40, dataBytes, true);
  new Int16Array(out.buffer, 44, samples.length).set(samples);
  return out;
}

/** Bytes → base64, in chunks so long recordings don't overflow the call stack. */
export function toBase64(bytes: Uint8Array): string {
  let binary = "";
  const step = 0x8000;
  for (let i = 0; i < bytes.length; i += step) {
    binary += String.fromCharCode(...bytes.subarray(i, i + step));
  }
  return btoa(binary);
}

/** Keeps the file small: about 16 kHz, which is plenty for speech. */
export function downsample(samples: Int16Array, rate: number): { samples: Int16Array; rate: number } {
  const factor = Math.max(1, Math.floor(rate / 16000));
  if (factor === 1) return { samples, rate };
  const out = new Int16Array(Math.floor(samples.length / factor));
  for (let i = 0; i < out.length; i++) {
    let sum = 0;
    for (let k = 0; k < factor; k++) sum += samples[i * factor + k];
    out[i] = Math.round(sum / factor); // a simple average also filters a little
  }
  return { samples: out, rate: Math.round(rate / factor) };
}

export function joinChunks(chunks: Int16Array[]): Int16Array {
  const total = chunks.reduce((n, c) => n + c.length, 0);
  const out = new Int16Array(total);
  let offset = 0;
  for (const c of chunks) {
    out.set(c, offset);
    offset += c.length;
  }
  return out;
}
