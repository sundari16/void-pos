// Reports over a range of business dates: the range picker's presets, the report shapes the
// server returns (/reports/{location}/range/...) and a small client for them. Money is
// integer cents; dates are the venue's business dates (yyyy-mm-dd).

import { ApiError } from "./api";
import { apiBase } from "./config";

export type RangePreset =
  | "today"
  | "yesterday"
  | "this_week"
  | "last_week"
  | "this_month"
  | "last_month"
  | "custom";

export const PRESETS: { id: RangePreset; label: string }[] = [
  { id: "today", label: "Today" },
  { id: "yesterday", label: "Yesterday" },
  { id: "this_week", label: "This week" },
  { id: "last_week", label: "Last week" },
  { id: "this_month", label: "This month" },
  { id: "last_month", label: "Last month" },
  { id: "custom", label: "Custom" },
];

export interface DateSpan {
  start: string;
  end: string;
}

function parse(day: string): Date {
  const [y, m, d] = day.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d));
}

function format(date: Date): string {
  return date.toISOString().slice(0, 10);
}

function addDays(day: string, n: number): string {
  const date = parse(day);
  date.setUTCDate(date.getUTCDate() + n);
  return format(date);
}

/** The dates a preset covers, counted from `today` (the venue's date). Weeks run Monday to
 * Sunday; "this week" and "this month" stop at today. Custom is the caller's own dates. */
export function presetRange(preset: RangePreset, today: string, custom?: DateSpan): DateSpan {
  const day = parse(today);
  switch (preset) {
    case "today":
      return { start: today, end: today };
    case "yesterday": {
      const y = addDays(today, -1);
      return { start: y, end: y };
    }
    case "this_week":
      return { start: addDays(today, -((day.getUTCDay() + 6) % 7)), end: today };
    case "last_week": {
      const monday = addDays(today, -((day.getUTCDay() + 6) % 7) - 7);
      return { start: monday, end: addDays(monday, 6) };
    }
    case "this_month":
      return { start: `${today.slice(0, 8)}01`, end: today };
    case "last_month": {
      const first = new Date(Date.UTC(day.getUTCFullYear(), day.getUTCMonth() - 1, 1));
      const last = new Date(Date.UTC(day.getUTCFullYear(), day.getUTCMonth(), 0));
      return { start: format(first), end: format(last) };
    }
    case "custom":
      return custom ?? { start: today, end: today };
  }
}

/** "14 Nov 2026" or "14 Nov – 20 Nov 2026" for the heading over a report. */
export function describeRange({ start, end }: DateSpan): string {
  const f = (d: string, year: boolean) =>
    parse(d).toLocaleDateString("en-AU", {
      timeZone: "UTC",
      day: "numeric",
      month: "short",
      ...(year ? { year: "numeric" } : {}),
    });
  return start === end ? f(start, true) : `${f(start, false)} – ${f(end, true)}`;
}

/** 1234 basis points -> "12.3%". */
export function formatShare(basisPoints: number): string {
  return `${(basisPoints / 100).toFixed(1)}%`;
}

/** 14 -> "2 pm", 0 -> "12 am". */
export function hourLabel(hour: number): string {
  const h = hour % 12 === 0 ? 12 : hour % 12;
  return `${h} ${hour < 12 ? "am" : "pm"}`;
}

/** Minutes as decimal hours: 510 -> "8.5". */
export function formatHours(minutes: number): string {
  return (Math.round((minutes / 60) * 100) / 100).toString();
}

/** A bar's width as a percentage of the longest bar, at least a sliver when it isn't zero. */
export function barPercent(value: number, max: number): number {
  if (value <= 0 || max <= 0) return 0;
  return Math.max((value / max) * 100, 1);
}

export type ReportId =
  | "by-day"
  | "by-hour"
  | "by-item"
  | "by-category"
  | "by-channel"
  | "by-payment"
  | "by-staff"
  | "by-shift";

export const REPORT_TABS: { id: ReportId; label: string }[] = [
  { id: "by-day", label: "By day" },
  { id: "by-hour", label: "By hour" },
  { id: "by-item", label: "By item" },
  { id: "by-category", label: "By category" },
  { id: "by-channel", label: "By channel" },
  { id: "by-payment", label: "By payment" },
  { id: "by-staff", label: "By staff" },
  { id: "by-shift", label: "By shift" },
];

export interface ReportHeader {
  location_id: string;
  start: string;
  end: string;
  timezone: string;
  generated_at: string;
}

export interface DaySums {
  orders: number;
  voided_orders: number;
  sales_cents: number;
  gst_cents: number;
  sales_ex_gst_cents: number;
  discounts_cents: number;
  surcharges_cents: number;
  payments_cents: number;
  tips_cents: number;
  refunds_cents: number;
  net_sales_cents: number;
}
export interface SalesByDay extends ReportHeader {
  rows: (DaySums & { business_date: string; weekday: string })[];
  totals: DaySums;
}

export interface SalesByHour extends ReportHeader {
  days: number;
  rows: { hour: number; orders: number; sales_cents: number }[];
  totals: { orders: number; sales_cents: number };
}

export interface MixTotals {
  quantity: number;
  sales_cents: number;
  discounts_cents: number;
  surcharges_cents: number;
  paid_sales_cents: number;
}
export interface SalesByItem extends ReportHeader {
  rows: {
    name: string;
    category: string | null;
    quantity: number;
    sales_cents: number;
    extras_cents: number;
    share_bp: number;
  }[];
  totals: MixTotals;
}
export interface SalesByCategory extends ReportHeader {
  rows: { category: string | null; quantity: number; sales_cents: number; share_bp: number }[];
  totals: MixTotals;
}

export interface SalesByChannel extends ReportHeader {
  rows: {
    channel: string;
    label: string;
    orders: number;
    sales_cents: number;
    share_bp: number;
    average_cents: number;
  }[];
  totals: { orders: number; sales_cents: number; average_cents: number };
}

export interface PaymentsByType extends ReportHeader {
  rows: {
    provider: string;
    label: string;
    payments: number;
    amount_cents: number;
    tips_cents: number;
    refunds: number;
    refunds_cents: number;
    net_cents: number;
  }[];
  totals: {
    payments: number;
    amount_cents: number;
    tips_cents: number;
    refunds: number;
    refunds_cents: number;
    net_cents: number;
  };
}

export interface StaffRow {
  staff_id: string;
  name: string;
  role: string | null;
  active: boolean;
  days_worked: number;
  worked_minutes: number;
  break_minutes: number;
  paid_minutes: number;
  rostered_minutes: number;
  voids: number;
  voids_cents: number;
  discounts: number;
  discounts_cents: number;
  refunds: number;
  refunds_cents: number;
  items_removed: number;
  timesheets_approved: number;
}
export interface StaffReport extends ReportHeader {
  rows: StaffRow[];
  unattributed: Record<string, number>;
  totals: Record<string, number>;
  not_recorded: string[];
}

export interface ShiftRow {
  business_date: string;
  device_id: string | null;
  till: string;
  first_order_at: string | null;
  last_order_at: string | null;
  orders: number;
  voided_orders: number;
  sales_cents: number;
  payments_cents: number;
  cash_cents: number;
  card_cents: number;
  other_cents: number;
  tips_cents: number;
  refunds_cents: number;
}
export interface HoursRow {
  business_date: string;
  staff_id: string;
  name: string;
  rostered_start: string | null;
  rostered_end: string | null;
  rostered_minutes: number;
  clock_in_at: string | null;
  clock_out_at: string | null;
  break_minutes: number;
  paid_minutes: number;
  still_on: boolean;
}
export interface ShiftReport extends ReportHeader {
  rows: ShiftRow[];
  totals: Record<string, number>;
  staff_hours: HoursRow[];
  not_recorded: string[];
}

export interface ReportMap {
  "by-day": SalesByDay;
  "by-hour": SalesByHour;
  "by-item": SalesByItem;
  "by-category": SalesByCategory;
  "by-channel": SalesByChannel;
  "by-payment": PaymentsByType;
  "by-staff": StaffReport;
  "by-shift": ShiftReport;
}

type Fetch = (input: string, init?: RequestInit) => Promise<Response>;

async function toApiError(res: Response): Promise<ApiError> {
  try {
    const body = (await res.json()) as Record<string, unknown>;
    const detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body);
    const code = typeof body.code === "string" ? body.code : `http_${res.status}`;
    return new ApiError(res.status, code, detail, body);
  } catch {
    return new ApiError(res.status, `http_${res.status}`, res.statusText || "request failed");
  }
}

export function createReportsApi(
  token: string,
  fetchImpl: Fetch = (input, init) => fetch(input, init),
  base = () => apiBase(),
) {
  async function get(locationId: string, path: string, span: DateSpan): Promise<Response> {
    const query = new URLSearchParams({ start: span.start, end: span.end });
    const url = `${base()}/reports/${encodeURIComponent(locationId)}/range/${path}?${query}`;
    let res: Response;
    try {
      res = await fetchImpl(url, { headers: { Authorization: `Bearer ${token}` } });
    } catch {
      throw new ApiError(0, "network_error", `can't reach the server at ${base()}`);
    }
    if (!res.ok) throw await toApiError(res);
    return res;
  }
  return {
    async report<K extends ReportId>(
      locationId: string,
      id: K,
      span: DateSpan,
    ): Promise<ReportMap[K]> {
      return (await (await get(locationId, id, span)).json()) as ReportMap[K];
    },
    /** The report as a spreadsheet file to save. */
    async csv(locationId: string, id: ReportId, span: DateSpan): Promise<Blob> {
      return (await get(locationId, `${id}/csv`, span)).blob();
    },
  };
}

export type ReportsApi = ReturnType<typeof createReportsApi>;

/** e.g. "sales-by-day-2026-11-01-to-2026-11-07.csv". */
export function reportFileName(id: ReportId, span: DateSpan): string {
  const range = span.start === span.end ? span.start : `${span.start}-to-${span.end}`;
  return `${id}-${range}.csv`;
}
