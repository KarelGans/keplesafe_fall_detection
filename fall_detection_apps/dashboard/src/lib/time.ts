// Time helpers pinned to Asia/Taipei (UTC+8, no daylight saving time), so the
// dashboard shows the same times whatever the computer's time zone is.

export const TZ = "Asia/Taipei";
const OFFSET_MS = 8 * 60 * 60 * 1000;

export const SEC = 1000;
export const MIN = 60 * SEC;
export const HOUR = 60 * MIN;
export const DAY = 24 * HOUR;

export interface TaipeiParts {
  y: number;
  m: number; // 0-11
  d: number;
  h: number;
  min: number;
  s: number;
  ms: number;
}

export function parts(date: Date): TaipeiParts {
  const t = new Date(date.getTime() + OFFSET_MS);
  return {
    y: t.getUTCFullYear(),
    m: t.getUTCMonth(),
    d: t.getUTCDate(),
    h: t.getUTCHours(),
    min: t.getUTCMinutes(),
    s: t.getUTCSeconds(),
    ms: t.getUTCMilliseconds(),
  };
}

export function fromParts(y: number, m: number, d: number, h = 0, min = 0, s = 0): Date {
  return new Date(Date.UTC(y, m, d, h, min, s) - OFFSET_MS);
}

const pad = (n: number, width = 2) => String(n).padStart(width, "0");

/** ISO 8601 with the +08:00 offset, e.g. 2026-12-10T14:03:10.470+08:00 */
export function toIso(date: Date): string {
  const p = parts(date);
  return `${p.y}-${pad(p.m + 1)}-${pad(p.d)}T${pad(p.h)}:${pad(p.min)}:${pad(p.s)}.${pad(p.ms, 3)}+08:00`;
}

/** Calendar date in Taipei, e.g. 2026-12-10 */
export function dateKey(date: Date): string {
  const p = parts(date);
  return `${p.y}-${pad(p.m + 1)}-${pad(p.d)}`;
}

export function parseDateKey(key: string): Date {
  const [y, m, d] = key.split("-").map(Number);
  return fromParts(y, m - 1, d);
}

export function startOfDay(date: Date): Date {
  const p = parts(date);
  return fromParts(p.y, p.m, p.d);
}

export function addDays(date: Date, n: number): Date {
  return new Date(date.getTime() + n * DAY);
}

export function addDaysKey(key: string, n: number): string {
  return dateKey(addDays(parseDateKey(key), n));
}

/** Whole days from a to b (b - a), both YYYY-MM-DD. */
export function daysBetween(a: string, b: string): number {
  return Math.round((parseDateKey(b).getTime() - parseDateKey(a).getTime()) / DAY);
}

/** Every date key from `from` to `to`, inclusive. */
export function dateRange(from: string, to: string): string[] {
  const out: string[] = [];
  for (let k = from; k <= to; k = addDaysKey(k, 1)) out.push(k);
  return out;
}

export function todayKey(now: Date = new Date()): string {
  return dateKey(now);
}
