// Dates, times and hours as the roster and timesheet screens show them. Pure: a date is a
// yyyy-mm-dd string in the venue's own calendar and a time of day is HH:MM on its own
// clock, so nothing here depends on the browser's time zone.

import type { PunchResult } from "./clockApi";

const DAY_MS = 86_400_000;
const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function parse(date: string): number {
  const [y, m, d] = date.split("-").map(Number);
  return Date.UTC(y, m - 1, d);
}

function format(ms: number): string {
  return new Date(ms).toISOString().slice(0, 10);
}

export function addDays(date: string, days: number): string {
  return format(parse(date) + days * DAY_MS);
}

/** 0 = Sunday ... 6 = Saturday. */
export function weekday(date: string): number {
  return new Date(parse(date)).getUTCDay();
}

/** The Monday on or before the date: rosters run Monday to Sunday. */
export function mondayOf(date: string): string {
  return addDays(date, -((weekday(date) + 6) % 7));
}

export function weekDays(start: string): string[] {
  return Array.from({ length: 7 }, (_, i) => addDays(start, i));
}

/** "Mon 2 Nov". */
export function dayLabel(date: string): string {
  const [, m, d] = date.split("-").map(Number);
  return `${WEEKDAYS[weekday(date)]} ${d} ${MONTHS[m - 1]}`;
}

/** "2 Nov – 8 Nov 2026". */
export function rangeLabel(start: string, end: string): string {
  const [ys, ms, ds] = start.split("-").map(Number);
  const [ye, me, de] = end.split("-").map(Number);
  const from = ys === ye ? `${ds} ${MONTHS[ms - 1]}` : `${ds} ${MONTHS[ms - 1]} ${ys}`;
  return `${from} – ${de} ${MONTHS[me - 1]} ${ye}`;
}

/** "16:02" -> "4:02 pm"; seconds are ignored. */
export function clock12(time: string): string {
  const [h, m] = time.split(":").map(Number);
  const suffix = h >= 12 ? "pm" : "am";
  return `${h % 12 === 0 ? 12 : h % 12}:${String(m).padStart(2, "0")} ${suffix}`;
}

/** 450 -> "7h 30m"; 480 -> "8h"; 45 -> "45m"; 0 -> "0h". */
export function hoursText(minutes: number): string {
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  if (h === 0 && m === 0) return "0h";
  if (m === 0) return `${h}h`;
  return h === 0 ? `${m}m` : `${h}h ${m}m`;
}

/** 450 -> "7.50": decimal hours, for payroll-style columns. */
export function decimalHours(minutes: number): string {
  return (minutes / 60).toFixed(2);
}

/** What a tap on the till's Clock button says: "Asha clocked in 4:02 pm". */
export function clockConfirmation(result: Pick<PunchResult, "action" | "name" | "at_local" | "worked_minutes">): string {
  const base = `${result.name} clocked ${result.action} ${clock12(result.at_local)}`;
  return result.action === "out" && result.worked_minutes != null
    ? `${base}. Worked ${hoursText(result.worked_minutes)}.`
    : base;
}

/** "25", "25.5", "$25.50" -> 2500, 2550, 2550; anything else -> null. */
export function parseDollars(text: string): number | null {
  const m = /^\$?\s*(\d{1,4})(?:\.(\d{1,2}))?$/.exec(text.trim());
  if (!m) return null;
  return Number(m[1]) * 100 + Number((m[2] ?? "").padEnd(2, "0") || 0);
}

/** 2550 -> "25.50": for an input's value. */
export function centsInput(cents: number | null): string {
  return cents === null ? "" : (cents / 100).toFixed(2);
}

/** "2026-11-02T09:00" -> { date, time }, the venue's own clock. */
export function splitLocal(local: string): { date: string; time: string } {
  return { date: local.slice(0, 10), time: local.slice(11, 16) };
}

export function joinLocal(date: string, time: string): string {
  return `${date}T${time}`;
}
