// The Open orders list and the floor while the till has saved actions or can't reach the
// server: the server's lists where it has them, this till's own copy of anything it has
// changed, and never an order shown twice or a settled one shown at all.

import { describe, expect, it } from "vitest";
import type { OrderResponse, OrderSummary, TableStatus } from "../types";
import { localTables, mergeOpenOrders, tablesOnly } from "./openOrders";
import { summaryOf } from "./projection";
import { wasQueued, type QueuedOrder } from "./plans";
import { TILL } from "./testkit";
import { dish, testTill } from "./webTestkit";

const dosa = (id: string) => dish(id, "Masala Dosa", 1850);

async function twoOrders() {
  const t = testTill();
  const a = await t.place([dosa("L1")], { table: "7" });
  const b = await t.place([dosa("L2")], { table: "Patio 3" });
  return { t, a, b, server: [b, a].map(summaryOf) };
}

describe("mergeOpenOrders", () => {
  it("is the server's list, untouched, when the till has nothing waiting", async () => {
    const { a, server } = await twoOrders();
    expect(mergeOpenOrders(server, [a], new Set())).toBe(server);
  });

  it("shows the till's copy of an order it has changed, in the server's place", async () => {
    const { t, a, b, server } = await twoOrders();
    t.server.mode = "network";
    const added = await t.add(a, [dosa("L3")]);
    const list = mergeOpenOrders(server, [added, b], new Set([a.id]));
    expect(list.map((o) => [o.id, o.total_cents])).toEqual([
      [b.id, 1850],
      [a.id, 3700], // the till's, not the server's 1850
    ]);
  });

  it("adds an order placed offline, newest first, and drops one settled offline", async () => {
    const { t, a, server } = await twoOrders();
    t.server.mode = "network";
    const fresh = await t.place([dosa("L4")]);
    const paid = (await t.pay(a, "cash")) as QueuedOrder;
    expect(wasQueued(paid)).toBe(true);
    const list = mergeOpenOrders(server, [fresh, paid.order], new Set([fresh.id, a.id]));
    expect(list.map((o) => o.id)).toEqual([fresh.id, server[0].id]);
  });

  it("ignores the till's copy of an order with nothing waiting (the server's is newer)", async () => {
    const { a, b, server } = await twoOrders();
    const stale: OrderResponse = { ...a, total_cents: 1 };
    const list = mergeOpenOrders(server, [stale, b], new Set([b.id]));
    expect(list.find((o) => o.id === a.id)?.total_cents).toBe(1850);
  });
});

describe("the floor, from what the till last saw", () => {
  const table = (id: string, label: string, orders: OrderSummary[] = []): TableStatus => ({
    id,
    location_id: TILL.locationId,
    label,
    area: "Inside",
    seats: 4,
    orders,
  });

  it("remembers the tables without the orders that were at them", async () => {
    const { a } = await twoOrders();
    expect(tablesOnly([table("T7", "7", [summaryOf(a)])])).toEqual([
      { id: "T7", location_id: TILL.locationId, label: "7", area: "Inside", seats: 4 },
    ]);
  });

  it("seats the till's open orders at their tables, oldest first, matching labels as the server does", async () => {
    const { t, a, b } = await twoOrders();
    t.server.mode = "network";
    const second = await t.place([dosa("L5")], { table: " patio  3 " });
    const paid = ((await t.pay(a, "cash")) as QueuedOrder).order;
    const floor = localTables(tablesOnly([table("T7", "7"), table("TP3", "Patio 3"), table("T9", "9")]), [
      second,
      b,
      paid,
    ]);
    expect(floor.map((f) => [f.label, f.orders.map((o) => o.id)])).toEqual([
      ["7", []], // paid: no longer at the table
      ["Patio 3", [b.id, second.id]],
      ["9", []],
    ]);
  });
});
