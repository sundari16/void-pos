"use client";

import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import { useAdminLocation } from "@/components/admin/AdminProvider";
import {
  ClockEntryDialog,
  describeSnapshot,
  entryBody,
  type ClockFields,
} from "@/components/admin/ClockEntryDialog";
import { PaySettings } from "@/components/admin/PaySettings";
import { useRosterApi } from "@/components/admin/useRosterApi";
import {
  Badge,
  Card,
  ErrorNote,
  inputClass,
  PageHeader,
  primaryButton,
  secondaryButton,
  smallButton,
  Success,
} from "@/components/admin/ui";
import { PinPrompt } from "@/components/PinPrompt";
import { errorDetail } from "@/lib/adminApi";
import { formatClock, todayIn } from "@/lib/adminSession";
import type { StaffOut } from "@/lib/adminTypes";
import { ApiError } from "@/lib/api";
import { formatCents } from "@/lib/money";
import type { ClockEntry, Timesheet, Timesheets } from "@/lib/rosterApi";
import { addDays, dayLabel, hoursText, mondayOf, rangeLabel } from "@/lib/rosterTime";

type Person = {
  staff: StaffOut;
  sheets: Timesheet[];
  scheduled: number;
  worked: number;
  paid: number;
  gross: number | null;
  approved: number;
};

type Fixing = { entry: ClockEntry | null; staff_id: string; date: string };
type Asking = { ids: string[]; error?: string };

export default function TimesheetsPage() {
  const { api: adminApi, location } = useAdminLocation();
  const api = useRosterApi();
  const thisMonday = mondayOf(todayIn(location.timezone));
  const [start, setStart] = useState(addDays(thisMonday, -7));
  const [end, setEnd] = useState(addDays(thisMonday, -1));
  const [staff, setStaff] = useState<StaffOut[]>([]);
  const [data, setData] = useState<Timesheets | null>(null);
  const [entries, setEntries] = useState<ClockEntry[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [fixing, setFixing] = useState<Fixing | null>(null);
  const [asking, setAsking] = useState<Asking | null>(null);
  const [busy, setBusy] = useState(false);
  const [showPay, setShowPay] = useState(false);
  const valid = start !== "" && end !== "" && start <= end;

  const load = useCallback(async () => {
    if (!valid) return;
    try {
      const [people, built] = await Promise.all([
        adminApi.staff(location.id, true),
        api.buildTimesheets(location.id, start, end),
      ]);
      setStaff(people);
      setData(built);
      setEntries(await api.clockEntries(location.id, start, end));
      setError(null);
    } catch (err) {
      setError(errorDetail(err));
    }
  }, [adminApi, api, location.id, start, end, valid]);

  useEffect(() => {
    setData(null);
    load();
  }, [load]);

  const people = useMemo<Person[]>(() => {
    const byStaff = new Map<string, Timesheet[]>();
    for (const sheet of data?.timesheets ?? []) {
      byStaff.set(sheet.staff_id, [...(byStaff.get(sheet.staff_id) ?? []), sheet]);
    }
    for (const entry of entries) if (!byStaff.has(entry.staff_id)) byStaff.set(entry.staff_id, []);
    return staff
      .filter((s) => byStaff.has(s.id))
      .map((s) => {
        const sheets = byStaff.get(s.id) ?? [];
        const costed = sheets.filter((x) => x.estimated_gross_cents !== null);
        return {
          staff: s,
          sheets,
          scheduled: sum(sheets, (x) => x.scheduled_minutes),
          worked: sum(sheets, (x) => x.worked_minutes),
          paid: sum(sheets, (x) => x.paid_minutes),
          gross: costed.length ? sum(costed, (x) => x.estimated_gross_cents ?? 0) : null,
          approved: sheets.filter((x) => x.status === "approved").length,
        };
      });
  }, [data, entries, staff]);

  const drafts = (data?.timesheets ?? []).filter((s) => s.status === "draft");
  const stillOn = new Set((data?.open_days ?? []).map((d) => `${d.staff_id}|${d.business_date}`));
  const tz = location.timezone;

  async function attempt(action: () => Promise<void>, done?: string) {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await action();
      if (done) setMessage(done);
    } catch (err) {
      setError(errorDetail(err));
    } finally {
      setBusy(false);
    }
  }

  async function approve(pin: string) {
    if (!asking) return;
    try {
      await api.approveTimesheets(location.id, asking.ids, pin);
    } catch (err) {
      if (err instanceof ApiError && ["wrong_pin", "manager_pin_required"].includes(err.code)) {
        setAsking({ ...asking, error: errorDetail(err) });
        return;
      }
      setAsking(null);
      setError(errorDetail(err));
      return;
    }
    setAsking(null);
    setMessage(`Approved ${asking.ids.length} timesheet${asking.ids.length === 1 ? "" : "s"}.`);
    await load();
  }

  async function saveEntry(fields: ClockFields) {
    if (!fixing) return;
    const body = entryBody(fields);
    try {
      if (fixing.entry) {
        await api.fixClockEntry(fixing.entry.id, {
          clock_in_at: body.clock_in_at,
          ...(body.clock_out_at ? { clock_out_at: body.clock_out_at } : {}),
          ...(body.break_minutes !== null ? { break_minutes: body.break_minutes } : {}),
          reason: body.reason,
        });
      } else {
        await api.addClockEntry(location.id, { staff_id: fields.staff_id, ...body });
      }
    } catch (err) {
      throw new Error(errorDetail(err));
    }
    setFixing(null);
    await load();
  }

  async function removeEntry(reason: string) {
    if (!fixing?.entry) return;
    try {
      await api.removeClockEntry(fixing.entry.id, reason);
    } catch (err) {
      throw new Error(errorDetail(err));
    }
    setFixing(null);
    await load();
  }

  async function download(by: "day" | "person") {
    await attempt(async () => {
      const blob = await api.timesheetsCsv(location.id, start, end, by);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `timesheets-${start}-to-${end}${by === "person" ? "-by-person" : ""}.csv`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
  }

  const toggle = (id: string) =>
    setOpen((cur) => {
      const next = new Set(cur);
      if (!next.delete(id)) next.add(id);
      return next;
    });

  const totals = {
    scheduled: sum(people, (p) => p.scheduled),
    worked: sum(people, (p) => p.worked),
    paid: sum(people, (p) => p.paid),
    gross: sum(people, (p) => p.gross ?? 0),
  };
  const anyGross = people.some((p) => p.gross !== null);

  return (
    <div className="space-y-4">
      <PageHeader title="Timesheets">
        <button onClick={() => download("day")} disabled={busy || !valid} className={smallButton}>
          CSV: by day
        </button>
        <button onClick={() => download("person")} disabled={busy || !valid} className={smallButton}>
          CSV: by person
        </button>
      </PageHeader>

      <Card>
        <div className="flex flex-wrap items-end gap-3">
          <label className="text-sm font-medium">
            From
            <input
              type="date"
              value={start}
              onChange={(e) => setStart(e.target.value)}
              className={`${inputClass} mt-1`}
            />
          </label>
          <label className="text-sm font-medium">
            To
            <input
              type="date"
              value={end}
              onChange={(e) => setEnd(e.target.value)}
              className={`${inputClass} mt-1`}
            />
          </label>
          <button
            onClick={() => {
              setStart(addDays(thisMonday, -7));
              setEnd(addDays(thisMonday, -1));
            }}
            className={smallButton}
          >
            Last week
          </button>
          <button
            onClick={() => {
              setStart(thisMonday);
              setEnd(addDays(thisMonday, 6));
            }}
            className={smallButton}
          >
            This week
          </button>
          <button
            onClick={() => {
              setStart(addDays(thisMonday, -14));
              setEnd(addDays(thisMonday, -1));
            }}
            className={smallButton}
          >
            Last 2 weeks
          </button>
        </div>
        {!valid && <p className="mt-2 text-sm text-muted">Pick a start date that is not after the end date.</p>}
        {valid && (
          <p className="mt-2 text-sm text-muted">
            {rangeLabel(start, end)}. Hours come from the roster and the time clock; the pay figures are
            estimates from your pay rules.
          </p>
        )}
      </Card>

      {error && <ErrorNote>{error}</ErrorNote>}
      {message && <Success>{message}</Success>}
      {!data && valid && !error && <p className="text-sm text-muted">Working out the hours…</p>}

      {data && (
        <section className="overflow-x-auto rounded-2xl border border-border bg-surface">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-2.5">
            <h2 className="font-semibold">Hours by person</h2>
            <div className="flex flex-wrap gap-2">
              <button
                onClick={() => setFixing({ entry: null, staff_id: staff.find((s) => s.active)?.id ?? "", date: end })}
                className={smallButton}
              >
                Add a missed clock-on
              </button>
              <button
                onClick={() => setAsking({ ids: drafts.map((d) => d.id) })}
                disabled={drafts.length === 0 || busy}
                className={primaryButton}
              >
                Approve all ({drafts.length})
              </button>
            </div>
          </div>
          <table className="w-full min-w-[44rem] text-sm">
            <thead>
              <tr className="border-b border-border text-left text-muted">
                <th className="px-3 py-2 font-medium">Staff</th>
                <th className="px-3 py-2 text-right font-medium">Rostered</th>
                <th className="px-3 py-2 text-right font-medium">Worked</th>
                <th className="px-3 py-2 text-right font-medium">Paid</th>
                <th className="px-3 py-2 text-right font-medium">Estimated pay</th>
                <th className="px-3 py-2 font-medium">Status</th>
              </tr>
            </thead>
            <tbody>
              {people.map((p) => (
                <Fragment key={p.staff.id}>
                  <tr className="border-b border-border">
                    <td className="px-3 py-2">
                      <button
                        onClick={() => toggle(p.staff.id)}
                        aria-expanded={open.has(p.staff.id)}
                        className="font-medium hover:underline"
                      >
                        {open.has(p.staff.id) ? "▾" : "▸"} {p.staff.name}
                      </button>
                    </td>
                    <td className="px-3 py-2 text-right">{hoursText(p.scheduled)}</td>
                    <td className="px-3 py-2 text-right">
                      {hoursText(p.worked)}
                      {p.worked !== p.scheduled && (
                        <span className="block text-xs text-muted">
                          {p.worked > p.scheduled ? "+" : "−"}
                          {hoursText(Math.abs(p.worked - p.scheduled))}
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2 text-right">{hoursText(p.paid)}</td>
                    <td className="px-3 py-2 text-right">{p.gross === null ? "no rate" : formatCents(p.gross)}</td>
                    <td className="px-3 py-2">
                      {p.sheets.length === 0 ? (
                        <Badge>No timesheet</Badge>
                      ) : p.approved === p.sheets.length ? (
                        <Badge tone="good">Approved</Badge>
                      ) : (
                        <button
                          onClick={() =>
                            setAsking({ ids: p.sheets.filter((x) => x.status === "draft").map((x) => x.id) })
                          }
                          className={smallButton}
                        >
                          Approve {p.sheets.length - p.approved} day{p.sheets.length - p.approved === 1 ? "" : "s"}
                        </button>
                      )}
                    </td>
                  </tr>
                  {open.has(p.staff.id) && (
                    <tr className="border-b border-border bg-background/40">
                      <td colSpan={6} className="px-3 py-3">
                        <PersonDays
                          person={p}
                          entries={entries.filter((e) => e.staff_id === p.staff.id)}
                          stillOn={stillOn}
                          tz={tz}
                          busy={busy}
                          onFix={(entry) => setFixing({ entry, staff_id: p.staff.id, date: entry.business_date })}
                          onAdd={(date) => setFixing({ entry: null, staff_id: p.staff.id, date })}
                          onApprove={(id) => setAsking({ ids: [id] })}
                          onReopen={(id) =>
                            attempt(async () => {
                              await api.reopenTimesheet(id);
                              await load();
                            }, "Reopened. You can fix its clock entries now.")
                          }
                        />
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
              {people.length === 0 && (
                <tr>
                  <td colSpan={6} className="px-3 py-6 text-center text-muted">
                    Nobody was rostered or clocked on in this range.
                  </td>
                </tr>
              )}
            </tbody>
            {people.length > 0 && (
              <tfoot>
                <tr className="bg-background/50 font-medium">
                  <td className="px-3 py-2">Total</td>
                  <td className="px-3 py-2 text-right">{hoursText(totals.scheduled)}</td>
                  <td className="px-3 py-2 text-right">{hoursText(totals.worked)}</td>
                  <td className="px-3 py-2 text-right">{hoursText(totals.paid)}</td>
                  <td className="px-3 py-2 text-right">{anyGross ? formatCents(totals.gross) : "—"}</td>
                  <td />
                </tr>
              </tfoot>
            )}
          </table>
        </section>
      )}

      <div>
        <button onClick={() => setShowPay((v) => !v)} aria-expanded={showPay} className={secondaryButton}>
          {showPay ? "Hide pay settings" : "Pay settings: hourly rates, pay rules, public holidays"}
        </button>
      </div>
      {showPay && (
        <PaySettings api={api} locationId={location.id} staff={staff} onChanged={load} />
      )}

      {fixing && (
        <ClockEntryDialog
          entry={fixing.entry}
          people={staff.filter((s) => s.active || s.id === fixing.staff_id)}
          initial={{ staff_id: fixing.staff_id, date: fixing.date }}
          timezone={tz}
          onSave={saveEntry}
          onRemove={removeEntry}
          onClose={() => setFixing(null)}
        />
      )}
      {asking && (
        <PinPrompt
          title={`Approve ${asking.ids.length} timesheet${asking.ids.length === 1 ? "" : "s"}`}
          error={asking.error}
          onSubmit={(pin) => void approve(pin)}
          onCancel={() => setAsking(null)}
        />
      )}
    </div>
  );
}

function sum<T>(items: T[], pick: (item: T) => number): number {
  return items.reduce((total, item) => total + pick(item), 0);
}

function PersonDays({
  person,
  entries,
  stillOn,
  tz,
  busy,
  onFix,
  onAdd,
  onApprove,
  onReopen,
}: {
  person: Person;
  entries: ClockEntry[];
  stillOn: Set<string>;
  tz: string;
  busy: boolean;
  onFix: (entry: ClockEntry) => void;
  onAdd: (date: string) => void;
  onApprove: (id: string) => void;
  onReopen: (id: string) => void;
}) {
  const dates = [
    ...new Set([...person.sheets.map((s) => s.business_date), ...entries.map((e) => e.business_date)]),
  ].sort();
  return (
    <div className="space-y-3">
      {dates.map((date) => {
        const sheet = person.sheets.find((s) => s.business_date === date);
        const dayEntries = entries.filter((e) => e.business_date === date);
        const on = stillOn.has(`${person.staff.id}|${date}`);
        return (
          <div key={date} className="rounded-xl border border-border bg-surface p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="font-medium">
                {dayLabel(date)}{" "}
                {sheet?.status === "approved" && <Badge tone="good">Approved</Badge>}
                {on && <Badge tone="warn">Still clocked on</Badge>}
              </div>
              {sheet && (
                <div className="flex gap-2">
                  {sheet.status === "draft" ? (
                    <button onClick={() => onApprove(sheet.id)} disabled={busy || on} className={smallButton}>
                      Approve
                    </button>
                  ) : sheet.synced ? (
                    <span className="text-xs text-muted">Sent to Deputy</span>
                  ) : (
                    <button onClick={() => onReopen(sheet.id)} disabled={busy} className={smallButton}>
                      Reopen
                    </button>
                  )}
                </div>
              )}
            </div>
            {sheet && (
              <p className="mt-1 text-sm text-muted">
                Rostered {hoursText(sheet.scheduled_minutes)}, worked {hoursText(sheet.worked_minutes)}
                {sheet.break_minutes ? `, unpaid break ${sheet.break_minutes}m` : ""}, paid{" "}
                {hoursText(sheet.paid_minutes)}.
                {sheet.pay_lines.length > 0 && (
                  <>
                    {" "}
                    {sheet.pay_lines
                      .map(
                        (l) =>
                          `${l.label} ${hoursText(l.minutes)}${l.pct !== 100 ? ` at ${l.pct}%` : ""}` +
                          (l.cents !== null ? ` (${formatCents(l.cents)})` : ""),
                      )
                      .join(", ")}
                    .
                  </>
                )}
                {sheet.estimated_gross_cents !== null && (
                  <> Estimated pay {formatCents(sheet.estimated_gross_cents)}.</>
                )}
              </p>
            )}
            <ul className="mt-2 space-y-1.5">
              {dayEntries.map((e) => (
                <li key={e.id} className="flex flex-wrap items-center justify-between gap-2 text-sm">
                  <span>
                    {formatClock(e.clock_in_at, tz)} – {e.clock_out_at ? formatClock(e.clock_out_at, tz) : "still on"}
                    {e.break_minutes ? `, break ${e.break_minutes}m` : ""}{" "}
                    {e.changes.length > 0 && (
                      <Badge tone="accent">
                        Edited{e.changes[e.changes.length - 1].before
                          ? `: was ${describeSnapshot(e.changes[e.changes.length - 1].before, tz)}`
                          : ""}
                      </Badge>
                    )}
                    {e.source === "till" && <Badge>Till</Badge>}
                  </span>
                  <button
                    onClick={() => onFix(e)}
                    disabled={busy || sheet?.status === "approved"}
                    title={sheet?.status === "approved" ? "Reopen the day to fix this" : undefined}
                    className={smallButton}
                  >
                    Fix
                  </button>
                </li>
              ))}
              {dayEntries.length === 0 && <li className="text-sm text-muted">No clock entries.</li>}
            </ul>
            {sheet?.status !== "approved" && (
              <button onClick={() => onAdd(date)} className="mt-2 text-sm font-medium text-accent hover:underline">
                Add a missed clock-on for this day
              </button>
            )}
          </div>
        );
      })}
      {dates.length === 0 && <p className="text-sm text-muted">No days in this range.</p>}
    </div>
  );
}
