"use client";

import { useId, useState, type FormEvent } from "react";
import type { PersonTotal, Shift } from "@/lib/rosterApi";
import { dayLabel } from "@/lib/rosterTime";
import { ConfirmButton, Dialog, ErrorNote, Field, inputClass, primaryButton, secondaryButton } from "./ui";

export interface ShiftFields {
  staff_id: string;
  day: string;
  start: string;
  end: string;
  role: string;
  notes: string;
}

/** Add a shift (no `shift`) or change or remove one. Times are the venue's own clock; an end
 * at or before the start means the shift finishes the next day. */
export function ShiftDialog({
  people,
  days,
  shift,
  initial,
  onSave,
  onRemove,
  onClose,
}: {
  people: PersonTotal[];
  days: string[];
  shift: Shift | null;
  initial: { staff_id: string; day: string };
  onSave: (fields: ShiftFields) => Promise<void>;
  onRemove: () => Promise<void>;
  onClose: () => void;
}) {
  const uid = useId();
  const [form, setForm] = useState<ShiftFields>({
    staff_id: shift?.staff_id ?? initial.staff_id,
    day: shift?.day ?? initial.day,
    start: shift?.start ?? "09:00",
    end: shift?.end ?? "17:00",
    role: shift?.role ?? "",
    notes: shift?.notes ?? "",
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const set = (patch: Partial<ShiftFields>) => setForm((f) => ({ ...f, ...patch }));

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
    <Dialog title={shift ? "Change shift" : "Add a shift"} onClose={onClose}>
      <form onSubmit={submit} className="space-y-3">
        <Field label="Who" htmlFor={`${uid}-who`}>
          <select
            id={`${uid}-who`}
            value={form.staff_id}
            onChange={(e) => set({ staff_id: e.target.value })}
            className={inputClass}
          >
            {people.map((p) => (
              <option key={p.staff_id} value={p.staff_id}>
                {p.name}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Day" htmlFor={`${uid}-day`}>
          <select
            id={`${uid}-day`}
            value={form.day}
            onChange={(e) => set({ day: e.target.value })}
            className={inputClass}
          >
            {days.map((d) => (
              <option key={d} value={d}>
                {dayLabel(d)}
              </option>
            ))}
          </select>
        </Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Starts" htmlFor={`${uid}-start`}>
            <input
              id={`${uid}-start`}
              type="time"
              required
              value={form.start}
              onChange={(e) => set({ start: e.target.value })}
              className={inputClass}
            />
          </Field>
          <Field label="Finishes" htmlFor={`${uid}-end`} hint="Earlier than the start means the next day.">
            <input
              id={`${uid}-end`}
              type="time"
              required
              value={form.end}
              onChange={(e) => set({ end: e.target.value })}
              className={inputClass}
            />
          </Field>
        </div>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Role (optional)" htmlFor={`${uid}-role`}>
            <input
              id={`${uid}-role`}
              value={form.role}
              maxLength={40}
              placeholder="Kitchen, front of house"
              onChange={(e) => set({ role: e.target.value })}
              className={inputClass}
            />
          </Field>
          <Field label="Note (optional)" htmlFor={`${uid}-notes`}>
            <input
              id={`${uid}-notes`}
              value={form.notes}
              maxLength={300}
              onChange={(e) => set({ notes: e.target.value })}
              className={inputClass}
            />
          </Field>
        </div>
        {shift?.source === "deputy" && (
          <p className="text-xs text-muted">
            This shift came from Deputy. The next Deputy pull puts Deputy's version back.
          </p>
        )}
        {error && <ErrorNote>{error}</ErrorNote>}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex gap-2">
            <button type="submit" disabled={busy} className={primaryButton}>
              {shift ? "Save" : "Add shift"}
            </button>
            <button type="button" onClick={onClose} className={secondaryButton}>
              Cancel
            </button>
          </div>
          {shift && (
            <ConfirmButton
              label="Remove"
              question="Remove this shift?"
              confirmLabel="Yes, remove"
              disabled={busy}
              onConfirm={() => run(onRemove)}
            />
          )}
        </div>
      </form>
    </Dialog>
  );
}
