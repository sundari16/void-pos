"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useAdminLocation } from "@/components/admin/AdminProvider";
import { ShiftDialog, type ShiftFields } from "@/components/admin/ShiftDialog";
import { useRosterApi } from "@/components/admin/useRosterApi";
import {
  Badge,
  ErrorNote,
  Notice,
  PageHeader,
  secondaryButton,
  smallButton,
  Success,
} from "@/components/admin/ui";
import { errorDetail } from "@/lib/adminApi";
import { todayIn } from "@/lib/adminSession";
import { formatCents } from "@/lib/money";
import type { Roster, Shift } from "@/lib/rosterApi";
import {
  addDays,
  clock12,
  dayLabel,
  hoursText,
  mondayOf,
  rangeLabel,
  weekDays,
} from "@/lib/rosterTime";

type Editing = { shift: Shift | null; staff_id: string; day: string };

export default function RosterPage() {
  const { location } = useAdminLocation();
  const api = useRosterApi();
  const [weekStart, setWeekStart] = useState(() => mondayOf(todayIn(location.timezone)));
  const [roster, setRoster] = useState<Roster | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [editing, setEditing] = useState<Editing | null>(null);
  const [copying, setCopying] = useState(false);

  const days = useMemo(() => weekDays(weekStart), [weekStart]);

  const load = useCallback(async () => {
    try {
      setRoster(await api.roster(location.id, weekStart, addDays(weekStart, 6)));
      setError(null);
    } catch (err) {
      setError(errorDetail(err));
    }
  }, [api, location.id, weekStart]);

  useEffect(() => {
    setRoster(null);
    load();
  }, [load]);

  const byCell = useMemo(() => {
    const cells = new Map<string, Shift[]>();
    for (const shift of roster?.shifts ?? []) {
      const key = `${shift.staff_id}|${shift.day}`;
      cells.set(key, [...(cells.get(key) ?? []), shift]);
    }
    return cells;
  }, [roster]);

  async function save(fields: ShiftFields) {
    const body = {
      staff_id: fields.staff_id,
      day: fields.day,
      start: fields.start,
      end: fields.end,
      role: fields.role.trim() || null,
      notes: fields.notes.trim() || null,
    };
    try {
      if (editing?.shift) await api.changeShift(editing.shift.id, body);
      else await api.addShift(location.id, body);
    } catch (err) {
      throw new Error(errorDetail(err));
    }
    setEditing(null);
    await load();
  }

  async function remove() {
    if (!editing?.shift) return;
    try {
      await api.removeShift(editing.shift.id);
    } catch (err) {
      throw new Error(errorDetail(err));
    }
    setEditing(null);
    await load();
  }

  async function copyLastWeek() {
    setCopying(true);
    setMessage(null);
    setError(null);
    try {
      const result = await api.copyWeek(location.id, addDays(weekStart, -7), weekStart);
      const skipped = result.skipped.length;
      setMessage(
        result.created.length === 0 && skipped === 0
          ? "Last week has no shifts to copy."
          : `Copied ${result.created.length} shift${result.created.length === 1 ? "" : "s"} from last week` +
              (skipped
                ? `. Left out ${skipped}: ${result.skipped
                    .map((s) => `${s.staff_name} on ${dayLabel(s.day)} (${s.reason})`)
                    .join(", ")}.`
                : "."),
      );
      await load();
    } catch (err) {
      setError(errorDetail(err));
    } finally {
      setCopying(false);
    }
  }

  const people = roster?.people ?? [];
  const showCost = roster?.rates_set ?? false;

  return (
    <div className="space-y-4">
      <PageHeader title="Roster">
        <button onClick={() => setWeekStart(addDays(weekStart, -7))} className={smallButton}>
          ← Last week
        </button>
        <button onClick={() => setWeekStart(mondayOf(todayIn(location.timezone)))} className={smallButton}>
          This week
        </button>
        <button onClick={() => setWeekStart(addDays(weekStart, 7))} className={smallButton}>
          Next week →
        </button>
        <button onClick={copyLastWeek} disabled={copying || !roster} className={secondaryButton}>
          {copying ? "Copying…" : "Copy last week"}
        </button>
      </PageHeader>

      <p className="text-sm text-muted">
        {rangeLabel(days[0], days[6])}. Tap a shift to change it, or + to add one. Times are the
        venue's clock.
      </p>

      {error && <ErrorNote>{error}</ErrorNote>}
      {message && <Success>{message}</Success>}
      {roster && roster.missing_rates.length > 0 && (
        <Notice>
          No hourly rate for {roster.missing_rates.join(", ")}, so their hours are not in the cost
          estimate. Set rates on the Timesheets page.
        </Notice>
      )}
      {!roster && !error && <p className="text-sm text-muted">Loading…</p>}

      {roster && (
        <div className="overflow-x-auto rounded-2xl border border-border bg-surface">
          <table className="w-full min-w-[56rem] border-collapse text-sm">
            <thead>
              <tr className="border-b border-border text-left">
                <th className="w-40 px-3 py-2 font-semibold">Staff</th>
                {roster.days.map((d) => (
                  <th key={d.day} className="px-2 py-2 font-semibold">
                    <div>{dayLabel(d.day)}</div>
                    {d.holiday && <Badge tone="warn">{d.holiday_name ?? "Public holiday"}</Badge>}
                  </th>
                ))}
                <th className="px-3 py-2 text-right font-semibold">Week</th>
              </tr>
            </thead>
            <tbody>
              {people.map((p) => (
                <tr key={p.staff_id} className="border-b border-border align-top last:border-0">
                  <th scope="row" className="px-3 py-2 text-left font-medium">
                    <div>{p.name}</div>
                    {!p.active && <Badge>Deactivated</Badge>}
                  </th>
                  {days.map((day) => (
                    <td key={day} className="px-1.5 py-1.5">
                      <div className="flex flex-col gap-1">
                        {(byCell.get(`${p.staff_id}|${day}`) ?? []).map((shift) => (
                          <button
                            key={shift.id}
                            onClick={() => setEditing({ shift, staff_id: p.staff_id, day })}
                            className="rounded-lg bg-accent/15 px-2 py-1.5 text-left leading-tight hover:bg-accent/25"
                          >
                            <span className="block font-medium">
                              {clock12(shift.start)} – {clock12(shift.end)}
                              {shift.ends_next_day && <span className="text-muted"> +1</span>}
                            </span>
                            <span className="block text-xs text-muted">
                              {hoursText(shift.minutes)}
                              {shift.role ? ` · ${shift.role}` : ""}
                            </span>
                          </button>
                        ))}
                        {p.active && (
                          <button
                            onClick={() => setEditing({ shift: null, staff_id: p.staff_id, day })}
                            aria-label={`Add a shift for ${p.name} on ${dayLabel(day)}`}
                            className="rounded-lg border border-dashed border-border px-2 py-1 text-muted hover:border-accent hover:text-foreground"
                          >
                            +
                          </button>
                        )}
                      </div>
                    </td>
                  ))}
                  <td className="whitespace-nowrap px-3 py-2 text-right">
                    <div className="font-medium">{hoursText(p.minutes)}</div>
                    {p.paid_minutes !== p.minutes && (
                      <div className="text-xs text-muted">{hoursText(p.paid_minutes)} paid</div>
                    )}
                    {showCost && p.cost_cents !== null && (
                      <div className="text-xs text-muted">{formatCents(p.cost_cents)}</div>
                    )}
                  </td>
                </tr>
              ))}
              {people.length === 0 && (
                <tr>
                  <td colSpan={9} className="px-3 py-6 text-center text-muted">
                    No staff yet. Add people on the Staff page first.
                  </td>
                </tr>
              )}
            </tbody>
            <tfoot>
              <tr className="border-t border-border bg-background/50 font-medium">
                <th scope="row" className="px-3 py-2 text-left">
                  Day total
                </th>
                {roster.days.map((d) => (
                  <td key={d.day} className="px-2 py-2">
                    <div>{hoursText(d.minutes)}</div>
                    {showCost && d.cost_cents > 0 && (
                      <div className="text-xs font-normal text-muted">{formatCents(d.cost_cents)}</div>
                    )}
                  </td>
                ))}
                <td className="whitespace-nowrap px-3 py-2 text-right">
                  <div>{hoursText(roster.total_minutes)}</div>
                  {showCost && (
                    <div className="text-xs font-normal text-muted">
                      about {formatCents(roster.total_cost_cents)}
                    </div>
                  )}
                </td>
              </tr>
            </tfoot>
          </table>
        </div>
      )}

      {roster && showCost && (
        <p className="text-xs text-muted">
          The cost is an estimate from the hourly rates and pay rules you set. It is not payroll.
        </p>
      )}

      {editing && roster && (
        <ShiftDialog
          people={people.filter((p) => p.active || p.staff_id === editing.staff_id)}
          days={days}
          shift={editing.shift}
          initial={{ staff_id: editing.staff_id, day: editing.day }}
          onSave={save}
          onRemove={remove}
          onClose={() => setEditing(null)}
        />
      )}
    </div>
  );
}
