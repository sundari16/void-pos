"use client";

import { useState } from "react";
import { TAX_RATES } from "@/lib/adminForms";
import { ACTIONS, checkAction, emptyAction, type ActionForm, type ActionKind, type BulkOperation } from "@/lib/menuBulk";
import { FieldError, inputClass, primaryButton, secondaryButton } from "../ui";

/** What to do to the ticked items. "Review" hands the operation to the preview. */
export function ActionBar({
  count,
  itemIds,
  categories,
  busy,
  onReview,
}: {
  count: number;
  itemIds: string[];
  categories: string[];
  busy: boolean;
  onReview: (operation: BulkOperation) => void;
}) {
  const [form, setForm] = useState<ActionForm>(emptyAction());
  const [errors, setErrors] = useState<Partial<Record<keyof ActionForm, string>>>({});
  const set = <K extends keyof ActionForm>(key: K, value: ActionForm[K]) => {
    setForm((f) => ({ ...f, [key]: value }));
    setErrors({});
  };

  function review() {
    const checked = checkAction(form, itemIds);
    if ("errors" in checked) setErrors(checked.errors);
    else onReview(checked.value);
  }

  const { kind } = form;
  return (
    <div
      className="sticky bottom-2 z-10 space-y-2 rounded-2xl border border-border bg-surface p-3 shadow-lg"
      aria-label="Actions for the selected items"
    >
      <div className="flex flex-wrap items-start gap-2">
        <span className="py-2 text-sm font-semibold">{count} selected</span>
        <select
          value={kind}
          onChange={(e) => setForm(emptyAction(e.target.value as ActionKind))}
          aria-label="Action"
          className={`${inputClass} w-auto`}
        >
          {ACTIONS.map((a) => (
            <option key={a.kind} value={a.kind}>
              {a.label}
            </option>
          ))}
        </select>

        {kind === "move" && (
          <>
            <input
              list="bulk-categories"
              value={form.category}
              onChange={(e) => set("category", e.target.value)}
              placeholder="Category (blank for none)"
              aria-label="Category"
              className={`${inputClass} w-56`}
            />
            <datalist id="bulk-categories">
              {categories.map((c) => (
                <option key={c} value={c} />
              ))}
            </datalist>
          </>
        )}
        {kind === "price_percent" && (
          <input
            value={form.percent}
            onChange={(e) => set("percent", e.target.value)}
            placeholder="10 or -5"
            aria-label="Percent"
            inputMode="decimal"
            className={`${inputClass} w-28`}
          />
        )}
        {(kind === "price_amount" || kind === "set_price") && (
          <input
            value={form.amount}
            onChange={(e) => set("amount", e.target.value)}
            placeholder={kind === "price_amount" ? "1.50 or -0.50" : "12.50"}
            aria-label="Amount in dollars"
            inputMode="decimal"
            className={`${inputClass} w-32`}
          />
        )}
        {kind === "set_tax_rate" && (
          <select
            value={form.tax_rate}
            onChange={(e) => set("tax_rate", e.target.value)}
            aria-label="GST"
            className={`${inputClass} w-auto`}
          >
            {TAX_RATES.map((t) => (
              <option key={t.value} value={t.value}>
                {t.label}
              </option>
            ))}
          </select>
        )}
        {kind === "set_available" && (
          <select
            value={form.available}
            onChange={(e) => set("available", e.target.value as "on" | "off")}
            aria-label="Status"
            className={`${inputClass} w-auto`}
          >
            <option value="off">Sold out</option>
            <option value="on">On sale</option>
          </select>
        )}
        {kind === "set_hours" && (
          <>
            <input
              value={form.available_from}
              onChange={(e) => set("available_from", e.target.value)}
              placeholder="From 11:00"
              aria-label="From"
              className={`${inputClass} w-28`}
            />
            <input
              value={form.available_to}
              onChange={(e) => set("available_to", e.target.value)}
              placeholder="Until 15:00"
              aria-label="Until"
              className={`${inputClass} w-28`}
            />
          </>
        )}
        {kind === "rename" && (
          <>
            <input
              value={form.find}
              onChange={(e) => set("find", e.target.value)}
              placeholder="Find"
              aria-label="Find"
              className={`${inputClass} w-40`}
            />
            <input
              value={form.replace}
              onChange={(e) => set("replace", e.target.value)}
              placeholder="Replace with"
              aria-label="Replace with"
              className={`${inputClass} w-40`}
            />
          </>
        )}

        <button onClick={review} disabled={busy || count === 0} className={kind === "delete" ? secondaryButton : primaryButton}>
          Review changes
        </button>
      </div>
      {kind === "set_hours" && (
        <p className="text-xs text-muted">Leave both blank to sell the items all day. Hours are the venue&apos;s local time.</p>
      )}
      {Object.values(errors).map((message) => (
        <FieldError key={message}>{message}</FieldError>
      ))}
    </div>
  );
}
