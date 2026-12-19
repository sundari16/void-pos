"use client";

// The till's own settings, kept on this device: for now the one switch that lets the till
// keep working when it can't reach the server. Also the stand-in for a toolbar button whose
// action only the server can do, while the till is offline.

import { useState } from "react";
import { SWITCH_HELP, SWITCH_LABEL } from "@/lib/offline/banner";
import { useOffline } from "./OfflineProvider";

const TOOLBAR_BUTTON =
  "rounded-xl border border-border bg-surface px-3 py-2 text-sm font-semibold hover:border-accent disabled:opacity-40";

/** The order screen's "Till settings" button and its sheet. */
export function TillSettings({ disabled = false }: { disabled?: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button onClick={() => setOpen(true)} disabled={disabled} className={TOOLBAR_BUTTON}>
        Till settings
      </button>
      {open && <SettingsSheet onClose={() => setOpen(false)} />}
    </>
  );
}

function SettingsSheet({ onClose }: { onClose: () => void }) {
  const { state, setEnabled } = useOffline();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function flip(on: boolean) {
    setBusy(true);
    setError(null);
    try {
      setError(await setEnabled(on));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div
      className="fixed inset-0 z-40 grid place-items-end bg-black/40 sm:place-items-center sm:p-4"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-label="Till settings"
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-md space-y-4 rounded-t-2xl bg-surface p-5 shadow-xl sm:rounded-2xl"
      >
        <h2 className="text-lg font-semibold">Till settings</h2>
        <div className="flex items-start gap-3">
          <input
            id="offline-working"
            type="checkbox"
            role="switch"
            aria-describedby="offline-working-help"
            checked={state.enabled}
            disabled={busy}
            onChange={(e) => void flip(e.target.checked)}
            className="mt-1 h-5 w-5 shrink-0 accent-[var(--accent)]"
          />
          <div>
            <label htmlFor="offline-working" className="block cursor-pointer font-semibold">
              {SWITCH_LABEL}
            </label>
            <p id="offline-working-help" className="mt-1 text-sm text-muted">
              {SWITCH_HELP}
            </p>
          </div>
        </div>
        <p className="text-sm font-medium" role="status">
          {state.enabled ? (state.active ? "On for this till." : "On.") : "Off."}
        </p>
        {state.problem && (
          <p className="text-sm text-red-700 dark:text-red-300">{state.problem}</p>
        )}
        {error && (
          <p role="alert" className="text-sm text-red-700 dark:text-red-300">
            {error}
          </p>
        )}
        <button
          onClick={onClose}
          className="w-full rounded-xl border border-border px-4 py-2.5 font-medium hover:bg-background"
        >
          Close
        </button>
      </div>
    </div>
  );
}

/** In place of a toolbar button whose action needs the server, while the till is offline:
 *  it looks the same, a little dimmed, and a tap says why it can't be done now. */
export function NeedsServerButton({ label, message }: { label: string; message: string }) {
  const { refuse } = useOffline();
  return (
    <button onClick={() => refuse(message)} aria-disabled className={`${TOOLBAR_BUTTON} opacity-50`}>
      {label}
    </button>
  );
}
