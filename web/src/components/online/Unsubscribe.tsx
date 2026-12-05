"use client";

import { useEffect, useMemo, useState } from "react";
import { errorDetail } from "@/lib/adminApi";
import { createUnsubscribeApi, type UnsubscribeInfo } from "@/lib/marketing";

/** The public page behind an unsubscribe link: turns offers off, confirms, offers to undo. */
export function Unsubscribe({ token }: { token: string }) {
  const api = useMemo(() => createUnsubscribeApi(), []);
  const [info, setInfo] = useState<UnsubscribeInfo | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let current = true;
    api
      .unsubscribe(token)
      .then((i) => current && setInfo(i))
      .catch((err) =>
        current &&
        setError(
          err?.status === 404
            ? "This unsubscribe link isn't valid. It may have been copied incorrectly."
            : errorDetail(err),
        ),
      );
    return () => {
      current = false;
    };
  }, [api, token]);

  async function undo() {
    setBusy(true);
    try {
      setInfo(await api.undo(token));
      setError(null);
    } catch (err) {
      setError(errorDetail(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mx-auto max-w-md space-y-4 py-10 text-center">
      {error && (
        <p role="alert" className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-700">
          {error}
        </p>
      )}
      {!info && !error && <p className="text-sm text-muted">One moment…</p>}
      {info && !info.subscribed && (
        <>
          <h1 className="text-xl font-semibold">You&apos;re unsubscribed</h1>
          <p className="text-sm text-muted">
            {info.business_name} won&apos;t send you offers by text or email any more.
          </p>
          <p className="text-sm text-muted">Changed your mind?</p>
          <button
            onClick={undo}
            disabled={busy}
            className="rounded-xl border border-border px-4 py-2.5 font-medium hover:bg-background disabled:opacity-40"
          >
            Undo, send me offers again
          </button>
        </>
      )}
      {info?.subscribed && (
        <>
          <h1 className="text-xl font-semibold">Welcome back</h1>
          <p className="text-sm text-muted">
            {info.business_name} may send you offers again. You can unsubscribe at any time from
            any message.
          </p>
        </>
      )}
    </div>
  );
}
