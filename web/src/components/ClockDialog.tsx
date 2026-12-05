"use client";

import { useEffect, useRef, useState } from "react";
import { ApiError } from "@/lib/api";
import { createClockApi, type PunchResult } from "@/lib/clockApi";
import { ulid } from "@/lib/ulid";
import { clockConfirmation } from "@/lib/rosterTime";

const BUTTON =
  "rounded-xl border border-border bg-surface px-3 py-2 text-sm font-semibold hover:border-accent disabled:opacity-40";

/** The words for a refused tap. A wrong PIN says so without saying whose PIN it nearly was. */
function failure(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 0) return "Can't reach the server. Check the connection and tap again.";
    if (err.code === "wrong_pin") return "That PIN isn't recognised. Try again.";
    return err.detail;
  }
  return err instanceof Error ? err.message : String(err);
}

/** The till's "Clock" button: staff enter their own PIN to clock on or off. */
export function ClockButton({ token, disabled = false }: { token: string; disabled?: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button onClick={() => setOpen(true)} disabled={disabled} className={BUTTON}>
        Clock
      </button>
      {open && <ClockDialog token={token} onClose={() => setOpen(false)} />}
    </>
  );
}

function ClockDialog({ token, onClose }: { token: string; onClose: () => void }) {
  const [pin, setPin] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<PunchResult | null>(null);
  // One tap, one punch id: tapping again after a dropped connection sends the same id, so
  // the server answers with what it already did instead of clocking them straight back off.
  const punchId = useRef(ulid());
  const valid = /^[0-9]{4,8}$/.test(pin);

  // The confirmation closes itself; the PIN is gone the moment it is sent.
  // (The page re-renders every second, so the timer must not depend on onClose's identity.)
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  useEffect(() => {
    if (!result) return;
    const timer = setTimeout(() => closeRef.current(), 6000);
    return () => clearTimeout(timer);
  }, [result]);

  async function submit() {
    if (!valid || busy) return;
    setBusy(true);
    setError(null);
    try {
      const done = await createClockApi(token).punch(pin, punchId.current);
      setPin("");
      setResult(done);
    } catch (err) {
      const wrongPin = err instanceof ApiError && err.code === "wrong_pin";
      if (wrongPin) punchId.current = ulid();
      setError(failure(err));
      setPin(wrongPin ? "" : pin);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-black/40 p-4" onClick={onClose}>
      <div
        role="dialog"
        aria-label="Clock in or out"
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-xs space-y-3 rounded-2xl bg-surface p-4 shadow-xl"
      >
        {result ? (
          <>
            <p role="status" className="text-center text-lg font-semibold">
              {clockConfirmation(result)}
            </p>
            <button
              onClick={onClose}
              className="w-full rounded-xl bg-accent px-4 py-2.5 font-semibold text-white"
            >
              Done
            </button>
          </>
        ) : (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void submit();
            }}
            className="space-y-3"
          >
            <h2 className="font-semibold">Clock in or out</h2>
            <label htmlFor="clock-pin" className="block text-sm text-muted">
              Your PIN
            </label>
            <input
              id="clock-pin"
              value={pin}
              onChange={(e) => setPin(e.target.value.replace(/\D/g, "").slice(0, 8))}
              type="password"
              inputMode="numeric"
              autoComplete="off"
              autoFocus
              className="w-full rounded-lg border border-border bg-background px-3 py-2 text-center text-2xl tracking-[0.5em]"
            />
            {error && (
              <p role="alert" className="text-sm text-red-700 dark:text-red-300">
                {error}
              </p>
            )}
            <div className="grid grid-cols-2 gap-2">
              <button
                type="submit"
                disabled={!valid || busy}
                className="rounded-xl bg-accent px-4 py-2.5 font-semibold text-white disabled:opacity-40"
              >
                {busy ? "…" : "Clock"}
              </button>
              <button
                type="button"
                onClick={onClose}
                className="rounded-xl border border-border px-4 py-2.5 font-medium hover:bg-background"
              >
                Cancel
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
