"use client";

import { useState } from "react";
import { errorDetail } from "@/lib/adminApi";
import {
  checkHours,
  DAY_LABELS,
  hoursForm,
  isUnrestricted,
  type CategoryHours as Rule,
  type HoursForm,
  type MenuBulkApi,
} from "@/lib/menuBulk";
import { Dialog, ErrorNote, Field, inputClass, primaryButton, secondaryButton, smallButton } from "../ui";

/** The hours each category is sold, e.g. "Lunch specials: 11:00 to 15:00, Monday to Friday". */
export function CategoryHoursPanel({
  api,
  locationId,
  categories,
  rules,
  onChanged,
}: {
  api: MenuBulkApi;
  locationId: string;
  categories: string[];
  rules: Rule[];
  onChanged: () => Promise<void>;
}) {
  const [editing, setEditing] = useState<string | null>(null);
  const byName = new Map(rules.map((r) => [r.category.trim().toLowerCase(), r]));
  // A rule for a category no item uses any more is still listed, so it can be removed.
  const names = [...categories];
  for (const r of rules) {
    if (!names.some((n) => n.toLowerCase() === r.category.trim().toLowerCase())) names.push(r.category);
  }

  return (
    <section className="rounded-2xl border border-border bg-surface">
      <h2 className="border-b border-border px-4 py-2.5 font-semibold">Hours for a whole category</h2>
      <p className="px-4 pt-2 text-sm text-muted">
        A category sold only at certain times, such as lunch specials. An item&apos;s own hours narrow it
        further. Tills, the online shop and the delivery apps all follow it.
      </p>
      <ul className="divide-y divide-border">
        {names.map((name) => {
          const rule = byName.get(name.trim().toLowerCase());
          return (
            <li key={name} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5">
              <span>
                <span className="font-medium">{name}</span>{" "}
                <span className="text-sm text-muted">{rule ? rule.summary : "sold whenever its items are"}</span>
              </span>
              <button onClick={() => setEditing(name)} className={smallButton}>
                {rule ? "Change hours" : "Set hours"}
              </button>
            </li>
          );
        })}
      </ul>
      {editing && (
        <HoursDialog
          api={api}
          locationId={locationId}
          category={editing}
          rule={byName.get(editing.trim().toLowerCase())}
          onSaved={onChanged}
          onClose={() => setEditing(null)}
        />
      )}
    </section>
  );
}

function HoursDialog({
  api,
  locationId,
  category,
  rule,
  onSaved,
  onClose,
}: {
  api: MenuBulkApi;
  locationId: string;
  category: string;
  rule: Rule | undefined;
  onSaved: () => Promise<void>;
  onClose: () => void;
}) {
  const [form, setForm] = useState<HoursForm>(hoursForm(rule));
  const [errors, setErrors] = useState<Partial<Record<keyof HoursForm, string>>>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const toggleDay = (day: number) =>
    setForm((f) => ({
      ...f,
      days: f.days.includes(day) ? f.days.filter((d) => d !== day) : [...f.days, day],
    }));

  async function save() {
    const checked = checkHours(category, form);
    if ("errors" in checked) {
      setErrors(checked.errors);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await api.setCategoryHours(locationId, checked.value);
      await onSaved();
      onClose();
    } catch (err) {
      setError(errorDetail(err));
      setBusy(false);
    }
  }

  return (
    <Dialog title={`Hours for ${category}`} onClose={onClose}>
      <div className="space-y-3">
        <div className="grid grid-cols-2 gap-3">
          <Field label="Sold from" htmlFor="ch-from" error={errors.available_from} hint="Like 11:00">
            <input
              id="ch-from"
              value={form.available_from}
              onChange={(e) => setForm({ ...form, available_from: e.target.value })}
              className={inputClass}
            />
          </Field>
          <Field label="Until" htmlFor="ch-to" error={errors.available_to} hint="Like 15:00">
            <input
              id="ch-to"
              value={form.available_to}
              onChange={(e) => setForm({ ...form, available_to: e.target.value })}
              className={inputClass}
            />
          </Field>
        </div>
        <fieldset>
          <legend className="mb-1 text-sm font-medium">On these days</legend>
          <div className="flex flex-wrap gap-2">
            {DAY_LABELS.map((label, day) => (
              <label
                key={label}
                className={`cursor-pointer rounded-lg border px-3 py-2 text-sm font-medium ${
                  form.days.includes(day) ? "border-accent bg-accent text-white" : "border-border"
                }`}
              >
                <input
                  type="checkbox"
                  className="sr-only"
                  checked={form.days.includes(day)}
                  onChange={() => toggleDay(day)}
                />
                {label}
              </label>
            ))}
          </div>
          {errors.days && <p className="mt-1 text-sm text-red-700 dark:text-red-300">{errors.days}</p>}
          <p className="mt-1 text-xs text-muted">
            Hours past midnight (22:00 to 02:00) belong to the day they start on.
          </p>
        </fieldset>
        {isUnrestricted(form) && rule && (
          <p className="text-sm text-muted">No times and every day: saving removes the hours.</p>
        )}
        {error && <ErrorNote>{error}</ErrorNote>}
        <div className="flex justify-end gap-2">
          <button onClick={onClose} className={secondaryButton}>
            Cancel
          </button>
          <button onClick={save} disabled={busy} className={primaryButton}>
            {busy ? "Saving…" : "Save hours"}
          </button>
        </div>
      </div>
    </Dialog>
  );
}
