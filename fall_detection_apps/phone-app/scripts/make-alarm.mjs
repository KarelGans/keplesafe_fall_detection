// Writes assets/alarm.wav: a 1.6 s two-tone alarm that loops cleanly.
// The app plays it when nobody could be reached (ESC-4).
//
//   node scripts/make-alarm.mjs

import { writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const RATE = 22050;
const TONES = [880, 660, 880, 660]; // Hz, 0.4 s each
const TONE_S = 0.4;
const FADE_S = 0.01;

const samples = [];
for (const freq of TONES) {
  const n = Math.round(TONE_S * RATE);
  for (let i = 0; i < n; i++) {
    const t = i / RATE;
    const fade = Math.min(1, t / FADE_S, (TONE_S - t) / FADE_S);
    // A square-ish wave (fundamental + odd harmonics) carries better than a pure sine on a phone speaker.
    const v = Math.sin(2 * Math.PI * freq * t) + Math.sin(6 * Math.PI * freq * t) / 3 + Math.sin(10 * Math.PI * freq * t) / 5;
    samples.push(Math.round(0.7 * fade * (v / 1.2) * 32767));
  }
}

const data = Buffer.alloc(samples.length * 2);
samples.forEach((s, i) => data.writeInt16LE(Math.max(-32768, Math.min(32767, s)), i * 2));

const header = Buffer.alloc(44);
header.write("RIFF", 0);
header.writeUInt32LE(36 + data.length, 4);
header.write("WAVE", 8);
header.write("fmt ", 12);
header.writeUInt32LE(16, 16); // PCM chunk size
header.writeUInt16LE(1, 20); // PCM
header.writeUInt16LE(1, 22); // mono
header.writeUInt32LE(RATE, 24);
header.writeUInt32LE(RATE * 2, 28); // byte rate
header.writeUInt16LE(2, 32); // block align
header.writeUInt16LE(16, 34); // bits per sample
header.write("data", 36);
header.writeUInt32LE(data.length, 40);

const out = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "assets", "alarm.wav");
writeFileSync(out, Buffer.concat([header, data]));
console.log(`Wrote ${out} (${((44 + data.length) / 1024).toFixed(0)} KB)`);
