"use client";

import { useCallback, useEffect, useId, useState, type FormEvent } from "react";
import { errorDetail } from "@/lib/adminApi";
import type { StaffOut } from "@/lib/adminTypes";
import type { PayRules, PublicHoliday, RosterApi } from "@/lib/rosterApi";
import { centsInput, dayLabel, parseDollars } from "@/lib/rosterTime";
import {
  Card,
  ErrorNote,
  Field,
  inputClass,
  Notice,
  primaryButton,
  smallButton,
  Success,
} from "./ui";

const hm = (value: string | null) => (value ? value.slice(0, 5) : "");

interface RulesForm {
  saturday: string;
  sunday: string;
  holiday: string;
  eveningFrom: string;
  eveningTo: string;
  evening: string;
  overtimeHours: string;
  overtime: string;
  breakAfterHours: string;
  breakMinutes: string;
}

const toForm = (r: PayRules): RulesForm => ({
  saturday: String(r.saturday_pct),
  sunday: String(r.sunday_pct),
  holiday: String(r.public_holiday_pct),
  eveningFrom: hm(r.evening_from),
  eveningTo: hm(r.evening_to),
  evening: String(r.evening_pct),
  overtimeHours: r.overtime_after_minutes === null ? "" : String(r.overtime_after_minutes / 60),
  overtime: String(r.overtime_pct),
  breakAfterHours: r.break_after_minutes === null ? "" : String(r.break_after_minutes / 60),
  breakMinutes: r.break_minutes ? String(r.break_minutes) : "",
});

const pct = (text: string) => (text.trim() === "" ? 100 : Number(text));
const minutesOf = (hours: string) => (hours.trim() === "" ? null : Math.round(Number(hours) * 60));

export function rulesBody(f: RulesForm): PayRules {
  return {
    saturday_pct: pct(f.saturday),
    sunday_pct: pct(f.sunday),
    public_holiday_pct: pct(f.holiday),
    evening_from: f.eveningFrom || null,
    evening_to: f.eveningTo || null,
    evening_pct: pct(f.evening),
    overtime_after_minutes: minutesOf(f.overtimeHours),
    overtime_pct: pct(f.overtime),
    break_after_minutes: minutesOf(f.breakAfterHours),
    break_minutes: f.breakMinutes.trim() === "" ? 0 : Number(f.breakMinutes),
  };
}

/** Hourly rates, pay rules and public holidays: the numbers the wage estimate uses. */
export function PaySettings({
  api,
  locationId,
  staff,
  onChanged,
}: {
  api: RosterApi;
  locationId: string;
  staff: StaffOut[];
  onChanged: () => void;
}) {
  const [rates, setRates] = useState<Record<string, string>>({});
  const [saved, setSaved] = useState<Record<string, string>>({});
  const [rules, setRules] = useState<RulesForm | null>(null);
  const [holidays, setHolidays] = useState<PublicHoliday[]>([]);
  const [newHoliday, setNewHoliday] = useState({ date: "", name: "" });
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const uid = useId();

  const load = useCallback(async () => {
    try {
      const [r, rl, h] = await Promise.all([
        api.payRates(locationId),
        api.payRules(locationId),
        api.holidays(locationId),
      ]);
      const byStaff = Object.fromEntries(r.map((x) => [x.staff_id, centsInput(x.hourly_rate_cents)]));
      setRates(byStaff);
      setSaved(byStaff);
      setRules(toForm(rl));
      setHolidays(h);
      setError(null);
    } catch (err) {
      setError(errorDetail(err));
    }
  }, [api, locationId]);

  useEffect(() => {
    load();
  }, [load]);

  async function attempt(action: () => Promise<void>, done: string) {
    setError(null);
    setMessage(null);
    try {
      await action();
      setMessage(done);
      onChanged();
    } catch (err) {
      setError(errorDetail(err));
    }
  }

  async function saveRates(event: FormEvent) {
    event.preventDefault();
    const changed = staff.filter((p) => (rates[p.id] ?? "") !== (saved[p.id] ?? ""));
    const parsed: Array<[string, number | null]> = [];
    for (const p of changed) {
      const text = (rates[p.id] ?? "").trim();
      const cents = text === "" ? null : parseDollars(text);
      if (text !== "" && cents === null) {
        setError(`${p.name}: type the hourly rate in dollars, like 28.50`);
        return;
      }
      parsed.push([p.id, cents]);
    }
    await attempt(async () => {
      for (const [id, cents] of parsed) await api.setPayRate(id, cents);
      await load();
    }, "Hourly rates saved.");
  }

  async function saveRules(event: FormEvent) {
    event.preventDefault();
    if (!rules) return;
    await attempt(async () => {
      setRules(toForm(await api.savePayRules(locationId, rulesBody(rules))));
    }, "Pay rules saved.");
  }

  async function addHoliday(event: FormEvent) {
    event.preventDefault();
    await attempt(async () => {
      await api.addHoliday(locationId, newHoliday.date, newHoliday.name);
      setNewHoliday({ date: "", name: "" });
      setHolidays(await api.holidays(locationId));
    }, "Public holiday added.");
  }

  const set = (patch: Partial<RulesForm>) => setRules((r) => (r ? { ...r, ...patch } : r));
  const pctField = (label: string, key: keyof RulesForm, hint?: string) => (
    <Field label={label} htmlFor={`${uid}-${key}`} hint={hint}>
      <input
        id={`${uid}-${key}`}
        inputMode="numeric"
        value={rules?.[key] ?? ""}
        onChange={(e) => set({ [key]: e.target.value.replace(/\D/g, "").slice(0, 4) })}
        className={inputClass}
      />
    </Field>
  );

  return (
    <div className="space-y-4">
      <Notice>
        These are the numbers you type in, used to estimate what hours cost. Check them against your
        award or agreement: Void POS does not know it and this is not payroll or legal advice.
      </Notice>
      {error && <ErrorNote>{error}</ErrorNote>}
      {message && <Success>{message}</Success>}

      <Card title="Hourly rates">
        <form onSubmit={saveRates} className="space-y-3">
          <ul className="grid gap-2 sm:grid-cols-2">
            {staff
              .filter((p) => p.active)
              .map((p) => (
                <li key={p.id} className="flex items-center justify-between gap-2">
                  <label htmlFor={`${uid}-rate-${p.id}`}>{p.name}</label>
                  <span className="flex items-center gap-1">
                    $
                    <input
                      id={`${uid}-rate-${p.id}`}
                      inputMode="decimal"
                      placeholder="not set"
                      value={rates[p.id] ?? ""}
                      onChange={(e) => setRates({ ...rates, [p.id]: e.target.value })}
                      className={`${inputClass} w-28`}
                    />
                    <span className="text-sm text-muted">/ hour</span>
                  </span>
                </li>
              ))}
          </ul>
          <button type="submit" className={primaryButton}>
            Save rates
          </button>
        </form>
      </Card>

      <Card title="Pay rules">
        {rules && (
          <form onSubmit={saveRules} className="space-y-4">
            <p className="text-sm text-muted">
              Each rate is a percentage of the person's hourly rate: 100 is the normal rate, 150 is time
              and a half. Leave everything at 100 and blank to turn the rules off. When two rules
              cover the same hour, the higher one is used.
            </p>
            <div className="grid gap-3 sm:grid-cols-3">
              {pctField("Saturday %", "saturday")}
              {pctField("Sunday %", "sunday")}
              {pctField("Public holiday %", "holiday")}
            </div>
            <div className="grid gap-3 sm:grid-cols-4">
              <Field label="Evening from" htmlFor={`${uid}-ef`}>
                <input
                  id={`${uid}-ef`}
                  type="time"
                  value={rules.eveningFrom}
                  onChange={(e) => set({ eveningFrom: e.target.value })}
                  className={inputClass}
                />
              </Field>
              <Field label="Evening to" htmlFor={`${uid}-et`}>
                <input
                  id={`${uid}-et`}
                  type="time"
                  value={rules.eveningTo}
                  onChange={(e) => set({ eveningTo: e.target.value })}
                  className={inputClass}
                />
              </Field>
              {pctField("Evening %", "evening")}
            </div>
            <div className="grid gap-3 sm:grid-cols-4">
              <Field label="Overtime after (hours a day)" htmlFor={`${uid}-ot`} hint="Blank is no overtime.">
                <input
                  id={`${uid}-ot`}
                  inputMode="decimal"
                  value={rules.overtimeHours}
                  onChange={(e) => set({ overtimeHours: e.target.value.replace(/[^\d.]/g, "").slice(0, 5) })}
                  className={inputClass}
                />
              </Field>
              {pctField("Overtime %", "overtime")}
            </div>
            <div className="grid gap-3 sm:grid-cols-4">
              <Field
                label="Unpaid break on shifts over (hours)"
                htmlFor={`${uid}-ba`}
                hint="Blank is no unpaid break."
              >
                <input
                  id={`${uid}-ba`}
                  inputMode="decimal"
                  value={rules.breakAfterHours}
                  onChange={(e) => set({ breakAfterHours: e.target.value.replace(/[^\d.]/g, "").slice(0, 5) })}
                  className={inputClass}
                />
              </Field>
              {pctField("Break length (minutes)", "breakMinutes")}
            </div>
            <button type="submit" className={primaryButton}>
              Save pay rules
            </button>
          </form>
        )}
      </Card>

      <Card title="Public holidays">
        <p className="mb-3 text-sm text-muted">Dates paid at the public holiday rate.</p>
        {holidays.length > 0 && (
          <ul className="mb-3 divide-y divide-border">
            {holidays.map((h) => (
              <li key={h.id} className="flex items-center justify-between gap-2 py-1.5">
                <span>
                  {dayLabel(h.holiday_date)} {h.holiday_date.slice(0, 4)}
                  {h.name ? ` · ${h.name}` : ""}
                </span>
                <button
                  onClick={() =>
                    attempt(async () => {
                      await api.removeHoliday(h.id);
                      setHolidays(await api.holidays(locationId));
                    }, "Public holiday removed.")
                  }
                  className={smallButton}
                >
                  Remove
                </button>
              </li>
            ))}
          </ul>
        )}
        <form onSubmit={addHoliday} className="flex flex-wrap items-end gap-2">
          <Field label="Date" htmlFor={`${uid}-hd`}>
            <input
              id={`${uid}-hd`}
              type="date"
              required
              value={newHoliday.date}
              onChange={(e) => setNewHoliday({ ...newHoliday, date: e.target.value })}
              className={inputClass}
            />
          </Field>
          <Field label="Name (optional)" htmlFor={`${uid}-hn`}>
            <input
              id={`${uid}-hn`}
              maxLength={80}
              value={newHoliday.name}
              onChange={(e) => setNewHoliday({ ...newHoliday, name: e.target.value })}
              className={inputClass}
            />
          </Field>
          <button type="submit" className={primaryButton}>
            Add
          </button>
        </form>
      </Card>
    </div>
  );
}
