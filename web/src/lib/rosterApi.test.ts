import { describe, expect, it } from "vitest";
import { ApiError } from "./api";
import { createClockApi } from "./clockApi";
import { createRosterApi } from "./rosterApi";

function fakeFetch(respond: (url: string, init?: RequestInit) => Response) {
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  const impl = async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    return respond(url, init);
  };
  return { impl, calls };
}

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const headers = (init?: RequestInit) => init?.headers as Record<string, string>;

describe("roster api client", () => {
  it("asks for a week of the roster with the admin token", async () => {
    const { impl, calls } = fakeFetch(() => json(200, {}));
    await createRosterApi("admin-token", impl, () => "").roster("LOC", "2026-11-02", "2026-11-08");
    expect(calls[0].url).toBe("/admin/locations/LOC/roster?start=2026-11-02&end=2026-11-08");
    expect(headers(calls[0].init).Authorization).toBe("Bearer admin-token");
  });

  it("adds, changes and removes a shift", async () => {
    const { impl, calls } = fakeFetch((_, init) =>
      init?.method === "DELETE" ? new Response(null, { status: 204 }) : json(200, { id: "S1" }),
    );
    const api = createRosterApi("t", impl, () => "");
    await api.addShift("LOC", { staff_id: "P1", day: "2026-11-02", start: "09:00", end: "17:00" });
    await api.changeShift("S1", { end: "18:00" });
    await expect(api.removeShift("S1")).resolves.toBeUndefined();
    expect(calls.map((c) => [c.init?.method, c.url])).toEqual([
      ["POST", "/admin/locations/LOC/shifts"],
      ["PATCH", "/admin/shifts/S1"],
      ["DELETE", "/admin/shifts/S1"],
    ]);
    expect(calls[1].init?.body).toBe('{"end":"18:00"}');
  });

  it("copies one week onto the next", async () => {
    const { impl, calls } = fakeFetch(() => json(200, { created: [], skipped: [] }));
    await createRosterApi("t", impl, () => "").copyWeek("LOC", "2026-11-02", "2026-11-09");
    expect(calls[0].init?.body).toBe('{"from_start":"2026-11-02","to_start":"2026-11-09"}');
  });

  it("corrects a clock entry with a reason, and fetches the CSV as a blob", async () => {
    const { impl, calls } = fakeFetch((url) =>
      url.includes(".csv") ? new Response("Staff\n", { status: 200 }) : json(200, { id: "E1" }),
    );
    const api = createRosterApi("t", impl, () => "");
    await api.fixClockEntry("E1", { break_minutes: 30, reason: "left early" });
    const blob = await api.timesheetsCsv("LOC", "2026-11-02", "2026-11-15", "person");
    expect(await blob.text()).toBe("Staff\n");
    expect(calls[0].init?.body).toBe('{"break_minutes":30,"reason":"left early"}');
    expect(calls[1].url).toBe(
      "/admin/locations/LOC/timesheets.csv?start=2026-11-02&end=2026-11-15&by=person",
    );
  });

  it("turns a refusal into an ApiError with the server's code", async () => {
    const { impl } = fakeFetch(() =>
      json(409, { detail: "the timesheet for 2026-11-02 is approved", code: "timesheet_approved" }),
    );
    const err = await createRosterApi("t", impl, () => "")
      .fixClockEntry("E1", { reason: "typo" })
      .catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect([err.status, err.code]).toEqual([409, "timesheet_approved"]);
  });
});

describe("till clock client", () => {
  it("sends the till token, the PIN and a punch id, and the same id on a retry", async () => {
    const { impl, calls } = fakeFetch(() => json(200, { action: "in", name: "Asha" }));
    const api = createClockApi("till-token", impl, () => "");
    await api.punch("4821", "01M92MH63A01H1VZ7ZN7FFGYJM");
    await api.punch("4821", "01M92MH63A01H1VZ7ZN7FFGYJM");
    expect(calls[0].url).toBe("/clock/punch");
    expect(headers(calls[0].init).Authorization).toBe("Bearer till-token");
    expect(calls[0].init?.body).toBe('{"pin":"4821","punch_id":"01M92MH63A01H1VZ7ZN7FFGYJM"}');
    expect(calls[1].init?.body).toBe(calls[0].init?.body);
  });

  it("mints a fresh 26-character punch id when none is given", async () => {
    const { impl, calls } = fakeFetch(() => json(200, {}));
    await createClockApi("t", impl, () => "").punch("4821");
    const body = JSON.parse(calls[0].init?.body as string) as { punch_id: string };
    expect(body.punch_id).toMatch(/^[0-9A-HJKMNP-TV-Z]{26}$/);
  });
});
