// Typed client for rosters, the time clock, timesheets and pay settings. Back-office calls
// send the venue admin token; the till's clock calls (in clockApi.ts) send the till token.
// Every error comes back as the till client's ApiError.

import { ApiError } from "./api";
import { apiBase } from "./config";

type Fetch = (input: string, init?: RequestInit) => Promise<Response>;

export interface Shift {
  id: string;
  staff_id: string;
  day: string; // yyyy-mm-dd, the venue's own date
  start: string; // HH:MM, the venue's own clock
  end: string;
  ends_next_day: boolean;
  minutes: number;
  role: string | null;
  notes: string | null;
  source: string;
}

export interface ShiftIn {
  staff_id: string;
  day: string;
  start: string;
  end: string;
  role?: string | null;
  notes?: string | null;
}

export type ShiftPatch = Partial<ShiftIn>;

export interface PersonTotal {
  staff_id: string;
  name: string;
  role: string;
  active: boolean;
  hourly_rate_cents: number | null;
  minutes: number;
  paid_minutes: number;
  cost_cents: number | null;
}

export interface DayTotal {
  day: string;
  holiday: boolean;
  holiday_name: string | null;
  minutes: number;
  paid_minutes: number;
  cost_cents: number;
}

export interface Roster {
  start: string;
  end: string;
  timezone: string;
  shifts: Shift[];
  people: PersonTotal[];
  days: DayTotal[];
  rates_set: boolean;
  missing_rates: string[];
  total_minutes: number;
  total_paid_minutes: number;
  total_cost_cents: number;
}

export interface CopyWeekResult {
  created: Shift[];
  skipped: Array<{ staff_name: string; day: string; reason: string }>;
}

export interface ClockChange {
  id: string;
  clock_entry_id: string;
  staff_id: string;
  action: "add" | "correct" | "remove";
  before: { clock_in_at: string; clock_out_at: string | null; break_minutes: number } | null;
  after: { clock_in_at: string; clock_out_at: string | null; break_minutes: number } | null;
  reason: string;
  actor: string;
  at: string;
}

export interface ClockEntry {
  id: string;
  staff_id: string;
  business_date: string;
  clock_in_at: string;
  clock_out_at: string | null;
  clock_in_local: string; // yyyy-mm-ddTHH:MM, the venue's own clock
  clock_out_local: string | null;
  break_minutes: number;
  worked_minutes: number | null;
  source: string;
  changes: ClockChange[];
}

export interface ClockEntryIn {
  staff_id: string;
  clock_in_at: string; // yyyy-mm-ddTHH:MM with no offset: the venue's own clock
  clock_out_at: string | null;
  break_minutes: number | null;
  reason: string;
}

export interface ClockEntryPatch {
  clock_in_at?: string;
  clock_out_at?: string;
  break_minutes?: number;
  reason: string;
}

export interface PayLine {
  rate_class: string;
  label: string;
  minutes: number;
  pct: number;
  cents: number | null;
}

export interface Timesheet {
  id: string;
  staff_id: string;
  business_date: string;
  scheduled_minutes: number;
  worked_minutes: number;
  break_minutes: number;
  paid_minutes: number;
  status: "draft" | "approved";
  approved_by_staff_id: string | null;
  approved_at: string | null;
  synced: boolean;
  hourly_rate_cents: number | null;
  estimated_gross_cents: number | null;
  pay_lines: PayLine[];
}

export interface Timesheets {
  start: string;
  end: string;
  timezone: string;
  timesheets: Timesheet[];
  open_days: Array<{ staff_id: string; business_date: string }>;
}

export interface PayRules {
  saturday_pct: number;
  sunday_pct: number;
  public_holiday_pct: number;
  evening_from: string | null; // HH:MM or HH:MM:SS
  evening_to: string | null;
  evening_pct: number;
  overtime_after_minutes: number | null;
  overtime_pct: number;
  break_after_minutes: number | null;
  break_minutes: number;
}

export interface PublicHoliday {
  id: string;
  holiday_date: string;
  name: string | null;
}

export interface PayRate {
  staff_id: string;
  hourly_rate_cents: number | null;
}

interface RequestOptions {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  body?: unknown;
  query?: Record<string, string | undefined>;
}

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

const enc = encodeURIComponent;

/** A request sender for one bearer token: shared by the back-office and till clients. */
export function createSender(token: string, fetchImpl: Fetch, base: () => string) {
  async function send(path: string, opts: RequestOptions = {}): Promise<Response> {
    const params = new URLSearchParams();
    for (const [key, value] of Object.entries(opts.query ?? {})) {
      if (value !== undefined) params.append(key, value);
    }
    const qs = params.toString() ? `?${params}` : "";
    const headers: Record<string, string> = { Authorization: `Bearer ${token}` };
    if (opts.body !== undefined) headers["Content-Type"] = "application/json";
    let res: Response;
    try {
      res = await fetchImpl(`${base()}${path}${qs}`, {
        method: opts.method ?? "GET",
        headers,
        body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
      });
    } catch {
      throw new ApiError(0, "network_error", `can't reach the server at ${base()}`);
    }
    if (!res.ok) throw await toApiError(res);
    return res;
  }
  async function request<T>(path: string, opts: RequestOptions = {}): Promise<T> {
    const res = await send(path, opts);
    if (res.status === 204) return undefined as T;
    return (await res.json()) as T;
  }
  return { send, request };
}

export function createRosterApi(
  token: string,
  fetchImpl: Fetch = (input, init) => fetch(input, init),
  base = () => apiBase(),
) {
  const { send, request } = createSender(token, fetchImpl, base);
  const loc = (id: string) => `/admin/locations/${enc(id)}`;

  return {
    // --- the roster ------------------------------------------------------------------
    roster(locationId: string, start: string, end: string): Promise<Roster> {
      return request(`${loc(locationId)}/roster`, { query: { start, end } });
    },
    addShift(locationId: string, body: ShiftIn): Promise<Shift> {
      return request(`${loc(locationId)}/shifts`, { method: "POST", body });
    },
    changeShift(shiftId: string, body: ShiftPatch): Promise<Shift> {
      return request(`/admin/shifts/${enc(shiftId)}`, { method: "PATCH", body });
    },
    removeShift(shiftId: string): Promise<void> {
      return request(`/admin/shifts/${enc(shiftId)}`, { method: "DELETE" });
    },
    /** Copy the week starting `fromStart` onto the week starting `toStart`. */
    copyWeek(locationId: string, fromStart: string, toStart: string): Promise<CopyWeekResult> {
      return request(`${loc(locationId)}/roster/copy`, {
        method: "POST",
        body: { from_start: fromStart, to_start: toStart },
      });
    },

    // --- clock entries -----------------------------------------------------------------
    clockEntries(
      locationId: string,
      start: string,
      end: string,
      staffId?: string,
    ): Promise<ClockEntry[]> {
      return request(`${loc(locationId)}/clock-entries`, {
        query: { start, end, staff_id: staffId },
      });
    },
    addClockEntry(locationId: string, body: ClockEntryIn): Promise<ClockEntry> {
      return request(`${loc(locationId)}/clock-entries`, { method: "POST", body });
    },
    fixClockEntry(entryId: string, body: ClockEntryPatch): Promise<ClockEntry> {
      return request(`/admin/clock-entries/${enc(entryId)}`, { method: "PATCH", body });
    },
    removeClockEntry(entryId: string, reason: string): Promise<void> {
      return request(`/admin/clock-entries/${enc(entryId)}/remove`, {
        method: "POST",
        body: { reason },
      });
    },
    clockChanges(locationId: string, limit = 100): Promise<ClockChange[]> {
      return request(`${loc(locationId)}/clock-changes`, { query: { limit: String(limit) } });
    },

    // --- timesheets --------------------------------------------------------------------
    buildTimesheets(locationId: string, start: string, end: string): Promise<Timesheets> {
      return request(`${loc(locationId)}/timesheets/build`, {
        method: "POST",
        body: { start, end },
      });
    },
    timesheets(locationId: string, start: string, end: string): Promise<Timesheets> {
      return request(`${loc(locationId)}/timesheets`, { query: { start, end } });
    },
    approveTimesheets(
      locationId: string,
      timesheetIds: string[],
      managerPin: string | null,
    ): Promise<Timesheet[]> {
      return request(`${loc(locationId)}/timesheets/approve`, {
        method: "POST",
        body: { timesheet_ids: timesheetIds, manager_pin: managerPin },
      });
    },
    reopenTimesheet(timesheetId: string): Promise<Timesheet> {
      return request(`/admin/timesheets/${enc(timesheetId)}/reopen`, { method: "POST" });
    },
    /** The pay period as a CSV file to save: a row per person per day, or per person. */
    async timesheetsCsv(
      locationId: string,
      start: string,
      end: string,
      by: "day" | "person" = "day",
    ): Promise<Blob> {
      const res = await send(`${loc(locationId)}/timesheets.csv`, { query: { start, end, by } });
      return res.blob();
    },

    // --- pay settings ------------------------------------------------------------------
    payRules(locationId: string): Promise<PayRules> {
      return request(`${loc(locationId)}/pay-rules`);
    },
    savePayRules(locationId: string, body: PayRules): Promise<PayRules> {
      return request(`${loc(locationId)}/pay-rules`, { method: "PUT", body });
    },
    holidays(locationId: string): Promise<PublicHoliday[]> {
      return request(`${loc(locationId)}/public-holidays`);
    },
    addHoliday(locationId: string, holidayDate: string, name: string): Promise<PublicHoliday> {
      return request(`${loc(locationId)}/public-holidays`, {
        method: "POST",
        body: { holiday_date: holidayDate, name: name.trim() || null },
      });
    },
    removeHoliday(holidayId: string): Promise<void> {
      return request(`/admin/public-holidays/${enc(holidayId)}`, { method: "DELETE" });
    },
    payRates(locationId: string): Promise<PayRate[]> {
      return request(`${loc(locationId)}/pay-rates`);
    },
    setPayRate(staffId: string, hourlyRateCents: number | null): Promise<PayRate> {
      return request(`/admin/staff/${enc(staffId)}/pay-rate`, {
        method: "PUT",
        body: { hourly_rate_cents: hourlyRateCents },
      });
    },
  };
}

export type RosterApi = ReturnType<typeof createRosterApi>;
