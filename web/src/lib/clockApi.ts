// The till's time clock: a staff member taps Clock, enters their PIN, and is clocked on or
// off. Sends the till's own token. Each tap carries a punch id (a ULID the till makes), so a
// retry after a dropped connection is recognised and never turns one tap into on-then-off.

import { apiBase } from "./config";
import { createSender } from "./rosterApi";
import { ulid } from "./ulid";

type Fetch = (input: string, init?: RequestInit) => Promise<Response>;

export interface PunchResult {
  action: "in" | "out";
  staff_id: string;
  name: string;
  at: string;
  at_local: string; // HH:MM on the venue's clock
  break_minutes: number;
  worked_minutes: number | null;
  replayed: boolean;
}

export interface OnNow {
  staff_id: string;
  name: string;
  role: string;
  since: string;
  since_local: string; // yyyy-mm-ddTHH:MM
}

export function createClockApi(
  tillToken: string,
  fetchImpl: Fetch = (input, init) => fetch(input, init),
  base = () => apiBase(),
) {
  const { request } = createSender(tillToken, fetchImpl, base);
  return {
    punch(pin: string, punchId: string = ulid()): Promise<PunchResult> {
      return request("/clock/punch", { method: "POST", body: { pin, punch_id: punchId } });
    },
    onNow(): Promise<OnNow[]> {
      return request("/clock/on-now");
    },
  };
}

export type ClockApi = ReturnType<typeof createClockApi>;
