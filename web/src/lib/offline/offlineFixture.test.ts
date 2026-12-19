// The web till's totals equal the server's, to the cent, for an order rung up offline with
// modifiers inside modifiers.
//
// Two tests share one file, offlineFixture.json, because neither can run the other's code:
//   - this one rings the order up on a web till that can't reach the server, and checks
//     that what the till saved to send later is exactly the fixture's `events`, and that
//     the order as the till shows it is exactly the fixture's `expected`;
//   - tests/test_offline_till_fixture.py replays those same events on the real server, the
//     way the till does when the connection returns (twice over), and checks the server
//     comes to that same `expected`.
// If the till's events or arithmetic change on purpose, regenerate the file with
//   UPDATE_OFFLINE_FIXTURE=1 npx vitest run src/lib/offline/offlineFixture.test.ts
// and the Python test will say whether the server still agrees.

import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import type { LineIn, OrderResponse, SyncEvent } from "../types";
import { wasQueued, type QueuedOrder } from "./plans";
import { TILL } from "./testkit";
import { testTill } from "./webTestkit";

const FILE = fileURLToPath(new URL("./offlineFixture.json", import.meta.url));

interface Fixture {
  about: string;
  /** The ids in `events` that stand for the venue's own: the Python test swaps in real ones. */
  placeholders: Record<string, string>;
  /** What the till saved, in the order it sends them. A "kitchen" one is replayed through
   *  the send-to-kitchen route (so the ticket prints); the rest go through /sync/push. */
  events: { kind: "push" | "kitchen"; event: SyncEvent }[];
  expected: ReturnType<typeof money>;
}

/** What the till and the server must agree on. */
function money(o: OrderResponse) {
  return {
    state: o.state,
    order_number: o.order_number,
    table_label: o.table_label,
    subtotal_cents: o.subtotal_cents,
    total_cents: o.total_cents,
    gst_cents: o.gst_cents,
    balance_cents: o.balance_cents,
    tips_cents: o.tips_cents,
    unsent_lines: o.unsent_lines,
    lines: o.lines.map((l) => ({
      id: l.id,
      parent_line_id: l.parent_line_id,
      name: l.name,
      quantity: l.quantity,
      unit_price_cents: l.unit_price_cents,
      sent: l.sent,
      removed: l.removed,
    })),
    adjustments: o.adjustments.map((a) => ({ id: a.id, kind: a.kind, amount_cents: a.amount_cents })),
    payments: o.payments.map((p) => ({
      payment_id: p.payment_id,
      provider: p.provider,
      amount_cents: p.amount_cents,
      tip_cents: p.tip_cents,
    })),
  };
}

// The venue's menu ids, as placeholders (the till only copies them into its lines).
const MENU = {
  thali: "$thali",
  butter_chicken: "$butter_chicken",
  dal: "$dal",
  mild: "$mild",
  medium: "$medium",
  ghee: "$ghee",
  dosa: "$dosa",
  naan: "$naan",
};

/** A line id the server accepts, in the order the lines are made. */
const lid = (n: number) => `01JG${String(n).padStart(22, "0")}`;

const item = (n: number, menuItem: string, name: string, cents: number, quantity = 1): LineIn => ({
  id: lid(n),
  menu_item_id: menuItem,
  quantity,
  name_snapshot: name,
  unit_price_cents: cents,
  tax_rate_snapshot: 0.1,
  category_snapshot: "Mains",
});

const choice = (n: number, parent: number, modifier: string, name: string, cents = 0, quantity = 1): LineIn => ({
  id: lid(n),
  parent_line_id: lid(parent),
  modifier_id: modifier,
  quantity,
  name_snapshot: name,
  unit_price_cents: cents,
  tax_rate_snapshot: 0.1,
});

/** Ring the order up on a till that can't reach the server. */
async function ringUp() {
  const t = testTill({ businessDate: "2026-12-19" }); // the day in offlineFixture.json
  t.server.mode = "network";

  // Two thali, each with Butter Chicken, done Medium, with two extra ghee; and a dosa.
  let order = await t.place(
    [
      item(10, MENU.thali, "Thali", 2200, 2),
      choice(11, 10, MENU.butter_chicken, "Butter Chicken"),
      choice(12, 11, MENU.medium, "Medium"),
      choice(13, 11, MENU.ghee, "Extra ghee", 150, 2),
      item(20, MENU.dosa, "Masala Dosa", 1850),
    ],
    { table: "7" },
  );
  order = ((await t.kitchen(order)) as QueuedOrder).order;

  // Then: a third thali (Mild, one extra ghee), a thali with Dal, and a naan.
  order = await t.add(order, [
    item(30, MENU.thali, "Thali", 2200),
    choice(31, 30, MENU.butter_chicken, "Butter Chicken"),
    choice(32, 31, MENU.mild, "Mild"),
    choice(33, 31, MENU.ghee, "Extra ghee", 150),
    item(40, MENU.thali, "Thali", 2200),
    choice(41, 40, MENU.dal, "Dal"),
    item(50, MENU.naan, "Garlic Naan", 450),
  ]);
  // The Dal thali comes off again before the kitchen has it: the thali and its curry go.
  order = await t.remove(order, order.lines.find((l) => l.id === lid(40))!);
  // The public-holiday surcharge: 15% of $96.50 is $14.475, which rounds up.
  order = await t.adjust(order, "surcharge");
  order = ((await t.kitchen(order)) as QueuedOrder).order;
  // Cash in two parts, the first with a tip.
  order = ((await t.pay(order, "cash", 5000, 200)) as QueuedOrder).order;
  const paid = await t.pay(order, "cash");
  expect(wasQueued(paid)).toBe(true);
  order = (paid as QueuedOrder).order;

  const saved = await t.store.entries();
  expect(t.server.requests).toEqual([]); // none of it reached a server
  return { order, events: saved.map((e) => ({ kind: e.kind, event: e.event })) };
}

describe("an order rung up offline, with modifiers inside modifiers", () => {
  it("comes to the totals worked out by hand", async () => {
    const { order } = await ringUp();
    // 2 x (22.00 + 2 x 1.50) + 18.50 = 68.50, + (22.00 + 1.50) + 4.50 = 96.50
    expect(order.subtotal_cents).toBe(2 * (2200 + 2 * 150) + 1850 + (2200 + 150) + 450);
    expect(order.subtotal_cents).toBe(9650);
    // + 15% = 14.475 -> 14.48 (half up)
    expect(order.adjustments.map((a) => a.amount_cents)).toEqual([1448]);
    expect(order.total_cents).toBe(11098);
    // GST is one eleventh of the total: 1008.909... -> 10.09
    expect(order.gst_cents).toBe(1009);
    expect([order.state, order.balance_cents, order.tips_cents, order.unsent_lines]).toEqual(["paid", 0, 200, 0]);
    expect(order.payments.map((p) => [p.amount_cents, p.tip_cents])).toEqual([
      [5000, 200],
      [6098, 0],
    ]);
    expect(order.lines.filter((l) => l.removed).map((l) => l.id)).toEqual([lid(40), lid(41)]);
  });

  it("is saved as the events, and shown with the totals, that the server test replays", async () => {
    const { order, events } = await ringUp();
    const fixture: Fixture = {
      about:
        "An order rung up on a web till while offline. Generated by offlineFixture.test.ts; " +
        "replayed on the real server by tests/test_offline_till_fixture.py. Do not edit by hand.",
      placeholders: { device_id: TILL.deviceId, location_id: TILL.locationId, ...MENU },
      events,
      expected: money(order),
    };
    if (process.env.UPDATE_OFFLINE_FIXTURE) {
      writeFileSync(FILE, `${JSON.stringify(fixture, null, 2)}\n`);
    }
    const onDisk = JSON.parse(readFileSync(FILE, "utf8")) as Fixture;
    expect(onDisk).toEqual(JSON.parse(JSON.stringify(fixture)));
    // What the server test relies on: eight actions, two of them kitchen sends, in order.
    expect(onDisk.events.map((e) => [e.event.seq, e.kind, e.event.type])).toEqual([
      [1, "push", "order.placed"],
      [2, "kitchen", "order.sent"],
      [3, "push", "order.lines_added"],
      [4, "push", "order.lines_removed"],
      [5, "push", "order.adjusted"],
      [6, "kitchen", "order.sent"],
      [7, "push", "order.paid"],
      [8, "push", "order.paid"],
    ]);
  });
});
