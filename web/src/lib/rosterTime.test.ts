import { describe, expect, it } from "vitest";
import {
  addDays,
  centsInput,
  clock12,
  clockConfirmation,
  dayLabel,
  decimalHours,
  hoursText,
  joinLocal,
  mondayOf,
  parseDollars,
  rangeLabel,
  splitLocal,
  weekDays,
} from "./rosterTime";

describe("roster dates", () => {
  it("finds the Monday of any day in the week", () => {
    expect(mondayOf("2026-11-02")).toBe("2026-11-02"); // a Monday
    expect(mondayOf("2026-11-08")).toBe("2026-11-02"); // the Sunday after
    expect(mondayOf("2026-11-04")).toBe("2026-11-02");
  });

  it("steps across month and year ends", () => {
    expect(addDays("2026-12-30", 3)).toBe("2027-01-02");
    expect(addDays("2026-03-01", -1)).toBe("2026-02-28");
    expect(weekDays("2026-11-02")).toHaveLength(7);
    expect(weekDays("2026-11-02")[6]).toBe("2026-11-08");
  });

  it("labels days and ranges", () => {
    expect(dayLabel("2026-11-07")).toBe("Sat 7 Nov");
    expect(rangeLabel("2026-11-02", "2026-11-08")).toBe("2 Nov – 8 Nov 2026");
    expect(rangeLabel("2026-12-28", "2027-01-03")).toBe("28 Dec 2026 – 3 Jan 2027");
  });
});

describe("hours and times", () => {
  it("writes times on a 12-hour clock", () => {
    expect(clock12("16:02")).toBe("4:02 pm");
    expect(clock12("00:05")).toBe("12:05 am");
    expect(clock12("12:00:00")).toBe("12:00 pm");
  });

  it("writes hours", () => {
    expect(hoursText(450)).toBe("7h 30m");
    expect(hoursText(480)).toBe("8h");
    expect(hoursText(45)).toBe("45m");
    expect(hoursText(0)).toBe("0h");
    expect(decimalHours(450)).toBe("7.50");
  });

  it("confirms a punch in plain words", () => {
    expect(
      clockConfirmation({ action: "in", name: "Asha", at_local: "16:02", worked_minutes: null }),
    ).toBe("Asha clocked in 4:02 pm");
    expect(
      clockConfirmation({ action: "out", name: "Asha", at_local: "22:15", worked_minutes: 373 }),
    ).toBe("Asha clocked out 10:15 pm. Worked 6h 13m.");
  });
});

describe("rates and local times", () => {
  it("reads dollars into cents", () => {
    expect(parseDollars("25")).toBe(2500);
    expect(parseDollars("25.5")).toBe(2550);
    expect(parseDollars("$25.05")).toBe(2505);
    expect(parseDollars("abc")).toBeNull();
    expect(parseDollars("25.555")).toBeNull();
    expect(centsInput(2550)).toBe("25.50");
    expect(centsInput(null)).toBe("");
  });

  it("splits and joins a venue-local time", () => {
    expect(splitLocal("2026-11-02T09:30")).toEqual({ date: "2026-11-02", time: "09:30" });
    expect(joinLocal("2026-11-02", "09:30")).toBe("2026-11-02T09:30");
  });
});
