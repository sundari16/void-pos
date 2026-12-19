// The Open orders list and the floor view while the till has actions waiting or can't reach
// the server: the server's lists where it has them, with this till's own copy of any order
// it has changes saved for (newer than the server's, or not on the server yet).

import type { DiningTable, OrderResponse, OrderSummary, TableStatus } from "../types";
import { summaryOf } from "./projection";

const unsettled = (o: { state: string }) => o.state === "open" || o.state === "sent";

/** The open-orders list: the server's, with this till's own copy of any order it has
 *  changes waiting for. With nothing waiting it is the server's list, untouched. */
export function mergeOpenOrders(
  server: OrderSummary[],
  local: OrderResponse[],
  queued: Set<string>,
): OrderSummary[] {
  if (queued.size === 0) return server;
  const mine = new Map(local.filter((o) => queued.has(o.id)).map((o) => [o.id, summaryOf(o)]));
  const merged = new Map<string, OrderSummary>();
  for (const o of server) merged.set(o.id, mine.get(o.id) ?? o);
  for (const [id, o] of mine) if (!merged.has(id) && unsettled(o)) merged.set(id, o);
  return [...merged.values()].filter(unsettled).sort((a, b) => (a.id < b.id ? 1 : -1));
}

/** What the floor view needs to remember of the tables while the server is away. */
export function tablesOnly(tables: TableStatus[]): DiningTable[] {
  return tables.map(({ id, location_id, label, area, seats }) => ({
    id,
    location_id,
    label,
    area,
    seats,
  }));
}

/** How labels are matched, as on the server: " patio 3" finds the table "Patio 3". */
const labelKey = (label: string) => label.split(/\s+/).filter(Boolean).join(" ").toLowerCase();

/** The floor from the tables the till last saw and the open orders it holds, the oldest
 *  order at each table first (src/void_pos/dining/service.py). */
export function localTables(tables: DiningTable[], local: OrderResponse[]): TableStatus[] {
  const open = local
    .filter((o) => unsettled(o) && o.table_label !== null)
    .sort((a, b) => (a.id < b.id ? -1 : 1));
  return tables.map((table) => ({
    ...table,
    orders: open
      .filter((o) => labelKey(o.table_label ?? "") === labelKey(table.label))
      .map(summaryOf),
  }));
}
