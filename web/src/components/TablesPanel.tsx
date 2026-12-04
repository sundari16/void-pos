"use client";

import { useEffect, useState } from "react";
import { friendlyError } from "@/lib/commands";
import { formatCents } from "@/lib/money";
import type { OrderSummary, TableStatus } from "@/lib/types";

const NO_AREA = "Tables";

function byArea(tables: TableStatus[]): Array<[string, TableStatus[]]> {
  const groups = new Map<string, TableStatus[]>();
  for (const table of tables) {
    const area = table.area ?? NO_AREA;
    groups.set(area, [...(groups.get(area) ?? []), table]);
  }
  return [...groups];
}

/** The floor: every table by area. Tap a free table to start its order, or an order at a
 * table to carry on with it. */
export function TablesPanel({
  load,
  onSeat,
  onPick,
  onClose,
}: {
  load: () => Promise<TableStatus[]>;
  onSeat: (table: TableStatus) => void;
  onPick: (order: OrderSummary) => void;
  onClose: () => void;
}) {
  const [tables, setTables] = useState<TableStatus[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    load()
      .then((list) => active && setTables(list))
      .catch((err) => active && setError(friendlyError(err)));
    return () => {
      active = false;
    };
  }, [load]);

  const busyCount = tables?.filter((t) => t.orders.length > 0).length ?? 0;

  return (
    <div
      className="fixed inset-0 z-40 grid place-items-end bg-black/40 sm:place-items-center sm:p-4"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-label="Tables"
        onClick={(e) => e.stopPropagation()}
        className="flex max-h-[85dvh] w-full max-w-2xl flex-col overflow-hidden rounded-t-2xl bg-surface shadow-xl sm:rounded-2xl"
      >
        <div className="flex items-center justify-between border-b border-border p-4">
          <h2 className="text-lg font-semibold">
            Tables{" "}
            {tables && tables.length > 0 && (
              <span className="text-sm font-normal text-muted">
                {busyCount} of {tables.length} in use
              </span>
            )}
          </h2>
          <button
            onClick={onClose}
            aria-label="Close"
            className="rounded-md px-2 py-1 text-xl leading-none text-muted hover:bg-background"
          >
            ×
          </button>
        </div>
        <div className="flex-1 space-y-4 overflow-y-auto p-4">
          {error && <p className="text-sm text-red-700 dark:text-red-300">{error}</p>}
          {!tables && !error && <p className="text-sm text-muted">Loading…</p>}
          {tables?.length === 0 && (
            <p className="text-sm text-muted">
              No tables are set up. Add them in the back office under Tables; until then, type
              the table on the order.
            </p>
          )}
          {byArea(tables ?? []).map(([area, list]) => (
            <section key={area}>
              <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted">
                {area}
              </h3>
              <ul className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                {list.map((table) => (
                  <li key={table.id}>
                    <TableCard table={table} onSeat={onSeat} onPick={onPick} />
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
      </div>
    </div>
  );
}

function TableCard({
  table,
  onSeat,
  onPick,
}: {
  table: TableStatus;
  onSeat: (table: TableStatus) => void;
  onPick: (order: OrderSummary) => void;
}) {
  const seats = table.seats ? ` · seats ${table.seats}` : "";
  if (table.orders.length === 0) {
    return (
      <button
        onClick={() => onSeat(table)}
        className="flex h-full w-full flex-col rounded-xl border border-border p-3 text-left hover:border-accent"
      >
        <span className="font-semibold">Table {table.label}</span>
        <span className="text-xs text-muted">Free{seats}</span>
      </button>
    );
  }
  return (
    <div className="flex h-full flex-col rounded-xl border border-accent bg-accent/10 p-3">
      <span className="font-semibold">Table {table.label}</span>
      <ul className="mt-1 space-y-1">
        {table.orders.map((order) => (
          <li key={order.id}>
            <button
              onClick={() => onPick(order)}
              className="flex w-full items-center justify-between gap-2 rounded-lg bg-surface px-2 py-1.5 text-left text-sm hover:bg-background"
            >
              <span>
                #{order.order_number}
                {order.unsent_lines > 0 && (
                  <span className="block text-xs text-amber-700 dark:text-amber-400">not sent</span>
                )}
              </span>
              <span className="font-semibold tabular-nums">{formatCents(order.balance_cents)}</span>
            </button>
          </li>
        ))}
      </ul>
      <button
        onClick={() => onSeat(table)}
        className="mt-2 self-start text-xs font-medium text-accent hover:underline"
      >
        + Another order
      </button>
    </div>
  );
}
