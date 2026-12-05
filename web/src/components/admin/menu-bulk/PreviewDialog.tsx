"use client";

import { changePhrases, summaryLine, type BulkResult } from "@/lib/menuBulk";
import { Dialog, dangerButton, primaryButton, secondaryButton } from "../ui";

/** The before/after for a batch, shown before anything is saved. */
export function PreviewDialog({
  result,
  title,
  busy,
  onApply,
  onClose,
}: {
  result: BulkResult;
  title: string;
  busy: boolean;
  onApply: () => void;
  onClose: () => void;
}) {
  const deleting = result.deleted > 0;
  const shown = result.items.filter((i) => i.action !== "unchanged");
  return (
    <Dialog title={title} onClose={onClose} wide>
      <p className="mb-3 text-sm text-muted">
        {summaryLine(result)}. Nothing is saved until you apply it, and every change can be undone from
        Recent changes on the Menu page.
      </p>
      {shown.length > 0 && (
        <ul className="max-h-[50dvh] divide-y divide-border overflow-y-auto rounded-xl border border-border text-sm">
          {shown.map((item) => (
            <li key={item.id} className="px-3 py-2">
              <span className="font-medium">{item.name}</span>
              <span className="block text-muted">{changePhrases(item).join(" · ")}</span>
            </li>
          ))}
        </ul>
      )}
      {deleting && (
        <p className="mt-3 text-sm text-red-700 dark:text-red-300">
          Deleted items leave the menu. Past orders keep what was sold.
        </p>
      )}
      <div className="mt-4 flex justify-end gap-2">
        <button onClick={onClose} className={secondaryButton}>
          Cancel
        </button>
        <button
          onClick={onApply}
          disabled={busy || shown.length === 0}
          className={deleting ? dangerButton.replace("px-3 py-1.5 text-sm", "px-4 py-2.5 font-semibold") : primaryButton}
        >
          {busy ? "Applying…" : `Apply to ${shown.length} ${shown.length === 1 ? "item" : "items"}`}
        </button>
      </div>
    </Dialog>
  );
}
