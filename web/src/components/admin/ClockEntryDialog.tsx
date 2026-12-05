"use client";

import { useId, useState, type FormEvent } from "react";
import { formatDateTime } from "@/lib/adminSession";
import type { ClockEntry } from "@/lib/rosterApi";
import { joinLocal, splitLocal } from "@/lib/rosterTime";
import { Dialog, ErrorNote, Field, inputClass, primaryButton, secondaryButton, ConfirmButton } from "./ui";

export interface ClockFields {
  staff_id: string;
  in_date: string;
  in_time: string;
  out_date: string;
  out_time: string;
  break_minutes: string;
  reason: string;
}

/** What a clock entry was before each fix-up, in the venue's words. */
export function describeSnapshot(
  snap: { clock_in_at: string; clock_out_at: string | null; break_minutes: number } | null,
  timezone: string,
): string {
  if (!snap) return "nothing";
  const out = snap.clock_out_at ? formatDateTime(snap.clock_out_at, timezone) : "still on";
  return `${formatDateTime(snap.clock_in_at, timezone)} to ${out}, break ${snap.break_minutes}m`;
}

/** Fix a clock entry (or add one someone forgot): the times, the unpaid break and a reason. */
export function ClockEntryDialog({
  entry,
  people,
  initial,
  timezone,
  onSave,
  onRemove,
  onClose,
}: {
  entry: ClockEntry | null;
  people: Array<{ id: string; name: string }>;
  initial: { staff_id: string; date: string };
  timezone: string;
  onSave: (fields: ClockFields) => Promise<void>;
  onRemove: (reason: string) => Promise<void>;
  onClose: () => void;
}) {
  const uid = useId();
  const inLocal = entry ? splitLocal(entry.clock_in_local) : { date: initial.date, time: "09:00" };
  const outLocal = entry?.clock_out_local
    ? splitLocal(entry.clock_out_local)
    : entry
      ? { date: "", time: "" }
      : { date: initial.date, time: "17:00" };
  const [form, setForm] = useState<ClockFields>({
    staff_id: entry?.staff_id ?? initial.staff_id,
    in_date: inLocal.date,
    in_time: inLocal.time,
    out_date: outLocal.date,
    out_time: outLocal.time,
    break_minutes: entry ? String(entry.break_minutes) : "",
    reason: "",
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const set = (patch: Partial<ClockFields>) => setForm((f) => ({ ...f, ...patch }));
  const reasonOk = form.reason.trim().length >= 3;

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setBusy(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    void run(() => onSave(form));
  }

  return (
    <Dialog title={entry ? "Fix clock entry" : "Add a clock entry"} onClose={onClose} wide>
      <form onSubmit={submit} className="space-y-3">
        <Field label="Who" htmlFor={`${uid}-who`}>
          <select
            id={`${uid}-who`}
            value={form.staff_id}
            disabled={entry !== null}
            onChange={(e) => set({ staff_id: e.target.value })}
            className={inputClass}
          >
            {people.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </Field>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Clocked on" htmlFor={`${uid}-in`}>
            <div className="flex gap-2">
              <input
                id={`${uid}-in`}
                type="date"
                required
                value={form.in_date}
                onChange={(e) => set({ in_date: e.target.value })}
                className={inputClass}
              />
              <input
                aria-label="Clocked on time"
                type="time"
                required
                value={form.in_time}
                onChange={(e) => set({ in_time: e.target.value })}
                className={inputClass}
              />
            </div>
          </Field>
          <Field
            label="Clocked off"
            htmlFor={`${uid}-out`}
            hint={entry && !entry.clock_out_at ? "Still clocked on. Fill this in to clock them off." : undefined}
          >
            <div className="flex gap-2">
              <input
                id={`${uid}-out`}
                type="date"
                value={form.out_date}
                onChange={(e) => set({ out_date: e.target.value })}
                className={inputClass}
              />
              <input
                aria-label="Clocked off time"
                type="time"
                value={form.out_time}
                onChange={(e) => set({ out_time: e.target.value })}
                className={inputClass}
              />
            </div>
          </Field>
        </div>
        <Field
          label="Unpaid break (minutes)"
          htmlFor={`${uid}-break`}
          hint={entry ? undefined : "Leave blank to use the venue's unpaid break rule."}
        >
          <input
            id={`${uid}-break`}
            inputMode="numeric"
            value={form.break_minutes}
            onChange={(e) => set({ break_minutes: e.target.value.replace(/\D/g, "").slice(0, 3) })}
            className={`${inputClass} sm:w-40`}
          />
        </Field>
        <Field label="Why" htmlFor={`${uid}-reason`} hint="Kept with the change, so there is a record of it.">
          <input
            id={`${uid}-reason`}
            required
            maxLength={300}
            placeholder="Forgot to clock off"
            value={form.reason}
            onChange={(e) => set({ reason: e.target.value })}
            className={inputClass}
          />
        </Field>

        {entry && entry.changes.length > 0 && (
          <div className="rounded-lg border border-border p-3 text-sm">
            <p className="mb-1 font-medium">Earlier changes</p>
            <ul className="space-y-1.5 text-muted">
              {entry.changes.map((c) => (
                <li key={c.id}>
                  {c.action === "add" ? "Added by hand" : "Changed"} ({c.reason}).
                  {c.before && <> Was {describeSnapshot(c.before, timezone)}.</>}
                </li>
              ))}
            </ul>
          </div>
        )}

        {error && <ErrorNote>{error}</ErrorNote>}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex gap-2">
            <button type="submit" disabled={busy || !reasonOk} className={primaryButton}>
              {entry ? "Save change" : "Add entry"}
            </button>
            <button type="button" onClick={onClose} className={secondaryButton}>
              Cancel
            </button>
          </div>
          {entry && (
            <ConfirmButton
              label="Remove entry"
              question="Remove it? (needs a reason above)"
              confirmLabel="Yes, remove"
              disabled={busy || !reasonOk}
              onConfirm={() => run(() => onRemove(form.reason))}
            />
          )}
        </div>
      </form>
    </Dialog>
  );
}

/** The fields of the dialog as the API wants them. */
export function entryBody(fields: ClockFields) {
  return {
    clock_in_at: joinLocal(fields.in_date, fields.in_time),
    clock_out_at: fields.out_date && fields.out_time ? joinLocal(fields.out_date, fields.out_time) : null,
    break_minutes: fields.break_minutes === "" ? null : Number(fields.break_minutes),
    reason: fields.reason.trim(),
  };
}
