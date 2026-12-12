import { TZ, daysBetween, parseDateKey, todayKey } from "./time";

const timeFmt = new Intl.DateTimeFormat("en-GB", { timeZone: TZ, hour: "2-digit", minute: "2-digit", hour12: false });
const timeSecFmt = new Intl.DateTimeFormat("en-GB", {
  timeZone: TZ,
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});
const dateFmt = new Intl.DateTimeFormat("en-GB", { timeZone: TZ, day: "numeric", month: "short", year: "numeric" });
const shortDateFmt = new Intl.DateTimeFormat("en-GB", { timeZone: TZ, day: "numeric", month: "short" });
const weekdayFmt = new Intl.DateTimeFormat("en-GB", { timeZone: TZ, weekday: "short", day: "numeric", month: "short" });

function toDate(value: string): Date {
  return value.length === 10 ? parseDateKey(value) : new Date(value);
}

/** 14:03 */
export const formatTime = (iso: string) => timeFmt.format(new Date(iso));
/** 14:03:10 */
export const formatTimeSec = (iso: string) => timeSecFmt.format(new Date(iso));
/** 10 Dec 2026 */
export const formatDate = (value: string) => dateFmt.format(toDate(value));
/** 10 Dec */
export const formatShortDate = (value: string) => shortDateFmt.format(toDate(value));
/** Thu 10 Dec */
export const formatWeekday = (value: string) => weekdayFmt.format(toDate(value));
/** 10 Dec 2026, 14:03 */
export const formatDateTime = (iso: string) => `${formatDate(iso)}, ${formatTime(iso)}`;

/** "now", "1 min ago", "3 h ago", then the date (UI brief J6). */
export function relativeTime(iso: string, now: number = Date.now()): string {
  const diff = Math.max(0, now - new Date(iso).getTime());
  if (diff < 45_000) return "now";
  const min = Math.round(diff / 60_000);
  if (min < 60) return `${min} min ago`;
  const h = Math.round(diff / 3_600_000);
  if (h < 24) return `${h} h ago`;
  return formatDate(iso);
}

/** "6 s", "2 min", "1 h 20 min" (UI brief J5). */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null || Number.isNaN(seconds)) return "—";
  if (seconds < 60) return `${Math.round(seconds)} s`;
  const totalMin = Math.round(seconds / 60);
  if (totalMin < 60) return `${totalMin} min`;
  const h = Math.floor(totalMin / 60);
  const rem = totalMin % 60;
  return rem ? `${h} h ${rem} min` : `${h} h`;
}

/** Minutes as "5 h 12 min" or "45 min". */
export function formatMinutes(minutes: number): string {
  return formatDuration(minutes * 60);
}

/** Whole-number percent, "72%" (UI brief J7). */
export function formatPercent(ratio: number | null | undefined): string {
  if (ratio == null || Number.isNaN(ratio)) return "—";
  return `${Math.round(ratio * 100)}%`;
}

/** "today", "tomorrow", "in 3 days", "yesterday", "3 days ago". */
export function relativeDay(key: string, today: string = todayKey()): string {
  const diff = daysBetween(today, key);
  if (diff === 0) return "today";
  if (diff === 1) return "tomorrow";
  if (diff === -1) return "yesterday";
  return diff > 0 ? `in ${diff} days` : `${-diff} days ago`;
}

/** Countdown like 0:42 or 4:05. */
export function formatCountdown(ms: number): string {
  const total = Math.max(0, Math.ceil(ms / 1000));
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}

export function initials(name: string): string {
  const parts = name.replace(/-/g, " ").split(/\s+/).filter(Boolean);
  const first = parts[0]?.[0] ?? "";
  const last = parts.length > 1 ? parts[parts.length - 1][0] : "";
  return (first + last).toUpperCase();
}

export function firstName(name: string): string {
  // Romanized Taiwanese names put the family name first: "Lin Mei-ling" -> "Mei-ling".
  const parts = name.split(" ");
  return parts.length > 1 ? parts.slice(1).join(" ") : name;
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}
