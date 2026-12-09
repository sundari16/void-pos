"use client";

import { useState } from "react";
import { friendlyError } from "@/lib/commands";
import {
  deliveryAppDraft,
  MAX_CODE,
  MAX_CUSTOMER,
  PLATFORMS,
  platformLabel,
  type DeliveryAppDraft,
  type Platform,
} from "@/lib/deliveryApp";

/** "From a delivery app": for an order that arrived on the platform's own tablet. Pick the
 *  platform, type its order code and optionally the customer's name. */
export function DeliveryAppStart({
  value,
  onChange,
  disabled,
  check,
}: {
  value: DeliveryAppDraft | null;
  onChange: (value: DeliveryAppDraft | null) => void;
  disabled: boolean;
  /** Rejects with a clear message when the code was already keyed today. */
  check: (platform: Platform, code: string) => Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const [platform, setPlatform] = useState<Platform | null>(null);
  const [code, setCode] = useState("");
  const [customer, setCustomer] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);

  async function start() {
    const result = deliveryAppDraft(platform, code, customer);
    if ("error" in result) return setError(result.error);
    setChecking(true);
    setError(null);
    try {
      await check(result.draft.platform, result.draft.code);
      onChange(result.draft);
      setOpen(false);
    } catch (err) {
      setError(friendlyError(err));
    } finally {
      setChecking(false);
    }
  }

  return (
    <>
      {value ? (
        <button
          onClick={() => onChange(null)}
          disabled={disabled}
          className="rounded-xl border border-sky-500 bg-sky-50 px-3 py-2 text-sm font-semibold text-sky-800 disabled:opacity-40 dark:bg-sky-950/40 dark:text-sky-300"
        >
          {platformLabel(value.platform)} {value.code} ✕
        </button>
      ) : (
        <button
          onClick={() => setOpen(true)}
          disabled={disabled}
          className="rounded-xl border border-border bg-surface px-3 py-2 text-sm font-semibold hover:border-accent disabled:opacity-40"
        >
          From a delivery app
        </button>
      )}
      {open && (
        <div
          className="fixed inset-0 z-40 grid place-items-end bg-black/40 sm:place-items-center sm:p-4"
          onClick={() => setOpen(false)}
        >
          <div
            role="dialog"
            aria-label="From a delivery app"
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-md space-y-4 rounded-t-2xl bg-surface p-5 shadow-xl sm:rounded-2xl"
          >
            <h2 className="text-lg font-semibold">Order from a delivery app</h2>
            <div className="grid grid-cols-3 gap-2">
              {PLATFORMS.map((p) => (
                <button
                  key={p.id}
                  onClick={() => setPlatform(p.id)}
                  aria-pressed={platform === p.id}
                  className={`rounded-xl border px-2 py-3 text-sm font-semibold ${
                    platform === p.id
                      ? "border-accent bg-accent text-white"
                      : "border-border hover:border-accent"
                  }`}
                >
                  {p.label}
                </button>
              ))}
            </div>
            <label className="block text-sm">
              <span className="text-muted">
                Order code on the app&apos;s tablet
              </span>
              <input
                value={code}
                onChange={(e) => setCode(e.target.value.slice(0, MAX_CODE))}
                className="mt-1 w-full rounded-md border border-border bg-background px-3 py-2"
              />
            </label>
            <label className="block text-sm">
              <span className="text-muted">
                Customer&apos;s name (optional)
              </span>
              <input
                value={customer}
                onChange={(e) =>
                  setCustomer(e.target.value.slice(0, MAX_CUSTOMER))
                }
                className="mt-1 w-full rounded-md border border-border bg-background px-3 py-2"
              />
            </label>
            {error && (
              <p className="text-sm text-red-700 dark:text-red-300">{error}</p>
            )}
            <p className="text-xs text-muted">
              The app already took the customer&apos;s payment, so the order is
              settled as paid by the app. No cash or card.
            </p>
            <div className="flex gap-2">
              <button
                onClick={() => void start()}
                disabled={checking}
                className="flex-1 rounded-xl bg-accent px-4 py-3 font-semibold text-white disabled:opacity-40"
              >
                {checking ? "Checking…" : "Start the order"}
              </button>
              <button
                onClick={() => setOpen(false)}
                className="rounded-xl px-4 py-3 font-medium text-muted hover:bg-background"
              >
                Cancel
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
