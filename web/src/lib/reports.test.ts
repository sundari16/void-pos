import { describe, expect, it } from "vitest";
import {
  barPercent,
  createReportsApi,
  formatHours,
  formatShare,
  hourLabel,
  presetRange,
  reportFileName,
} from "./reports";

// Thursday 19 Nov 2026.
const TODAY = "2026-11-19";

describe("range presets", () => {
  it("covers today and yesterday", () => {
    expect(presetRange("today", TODAY)).toEqual({ start: TODAY, end: TODAY });
    expect(presetRange("yesterday", TODAY)).toEqual({ start: "2026-11-18", end: "2026-11-18" });
    expect(presetRange("yesterday", "2026-11-01")).toEqual({ start: "2026-10-31", end: "2026-10-31" });
  });

  it("runs weeks Monday to Sunday", () => {
    expect(presetRange("this_week", TODAY)).toEqual({ start: "2026-11-16", end: TODAY });
    expect(presetRange("last_week", TODAY)).toEqual({ start: "2026-11-09", end: "2026-11-15" });
    // On a Sunday and a Monday.
    expect(presetRange("this_week", "2026-11-22")).toEqual({ start: "2026-11-16", end: "2026-11-22" });
    expect(presetRange("this_week", "2026-11-16")).toEqual({ start: "2026-11-16", end: "2026-11-16" });
    expect(presetRange("last_week", "2026-11-16")).toEqual({ start: "2026-11-09", end: "2026-11-15" });
  });

  it("covers months, across a year end", () => {
    expect(presetRange("this_month", TODAY)).toEqual({ start: "2026-11-01", end: TODAY });
    expect(presetRange("last_month", TODAY)).toEqual({ start: "2026-10-01", end: "2026-10-31" });
    expect(presetRange("last_month", "2026-01-10")).toEqual({ start: "2025-12-01", end: "2025-12-31" });
    expect(presetRange("last_month", "2024-03-05")).toEqual({ start: "2024-02-01", end: "2024-02-29" });
  });

  it("uses the dates typed for a custom range", () => {
    const custom = { start: "2026-10-05", end: "2026-10-09" };
    expect(presetRange("custom", TODAY, custom)).toEqual(custom);
  });
});

describe("report display helpers", () => {
  it("formats shares, hours and bars", () => {
    expect(formatShare(1234)).toBe("12.3%");
    expect(hourLabel(0)).toBe("12 am");
    expect(hourLabel(12)).toBe("12 pm");
    expect(hourLabel(17)).toBe("5 pm");
    expect(formatHours(510)).toBe("8.5");
    expect(barPercent(50, 200)).toBe(25);
    expect(barPercent(0, 200)).toBe(0);
    expect(barPercent(1, 100000)).toBe(1);
  });

  it("names the download after the report and its dates", () => {
    expect(reportFileName("by-day", { start: "2026-11-01", end: "2026-11-07" })).toBe(
      "by-day-2026-11-01-to-2026-11-07.csv",
    );
    expect(reportFileName("by-hour", { start: TODAY, end: TODAY })).toBe(`by-hour-${TODAY}.csv`);
  });
});

describe("reports api", () => {
  it("asks for the range with the admin token", async () => {
    const seen: { url: string; auth: string | undefined }[] = [];
    const api = createReportsApi(
      "tok",
      async (url, init) => {
        seen.push({ url, auth: (init?.headers as Record<string, string>).Authorization });
        return new Response(JSON.stringify({ rows: [] }), { status: 200 });
      },
      () => "http://api",
    );
    await api.report("loc 1", "by-day", { start: "2026-11-01", end: "2026-11-07" });
    await api.csv("loc 1", "by-item", { start: "2026-11-01", end: "2026-11-07" });
    expect(seen[0]).toEqual({
      url: "http://api/reports/loc%201/range/by-day?start=2026-11-01&end=2026-11-07",
      auth: "Bearer tok",
    });
    expect(seen[1].url).toContain("/range/by-item/csv?");
  });

  it("turns a refusal into an ApiError with the server's words", async () => {
    const api = createReportsApi(
      "tok",
      async () =>
        new Response(JSON.stringify({ detail: "the range ends before it starts", code: "invalid_date_range" }), {
          status: 422,
        }),
      () => "http://api",
    );
    await expect(api.report("l", "by-day", { start: "b", end: "a" })).rejects.toMatchObject({
      status: 422,
      code: "invalid_date_range",
    });
  });
});
