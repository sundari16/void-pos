// Generated from mobile/src/offline/nested.test.ts by mobile/scripts/sync-lib.mjs — edit the mobile copy.
import { describe, expect, it } from "vitest";
// Nested modifiers offline: a modifier's own choice is a line under the modifier's line
// (Thali -> Butter Chicken -> Extra ghee). The till's totals, removals and queued events
// must match the server's (tests/test_nested_modifiers.py pins the same numbers there).

import { ApiError } from "../api";
import type { LineIn } from "../types";
import { addLinesEvent, kitchenEvent, payEvent, placeEvent, removeLinesEvent } from "./events";
import { applyEvent, subtreeIds } from "./projection";
import { cmd, dosa, placeBody, placed, TILL } from "./testkit";
import { extendedQuantities, orderMath, totalCents, type MathLine } from "./totals";

const line = (id: string, parent: string | null, name: string, cents: number, quantity = 1): LineIn => ({
  id,
  parent_line_id: parent,
  quantity,
  name_snapshot: name,
  unit_price_cents: cents,
  tax_rate_snapshot: 0.1,
});

/** Two thali, each with one Butter Chicken carrying a spice level and two extra ghee. */
const thali = (base: string, quantity = 2): LineIn[] => [
  line(`${base}1`, null, "Thali", 2200, quantity),
  line(`${base}2`, `${base}1`, "Butter Chicken", 0),
  line(`${base}3`, `${base}2`, "Medium", 0),
  line(`${base}4`, `${base}2`, "Extra ghee", 150, 2),
];

const math = (id: string, parent: string | null, quantity: number, cents: number): MathLine => ({
  id,
  parent_line_id: parent,
  quantity,
  unit_price_cents: cents,
  tax_rate: 0.1,
});

describe("totals with a third level", () => {
  it("multiplies a nested choice by its modifier and its item", () => {
    const lines = [math("i", null, 3, 2200), math("m", "i", 2, 100), math("s", "m", 4, 25)];
    expect([...extendedQuantities(lines)]).toEqual([
      ["i", 3],
      ["m", 6],
      ["s", 24],
    ]);
    expect(totalCents(lines)).toBe(3 * 2200 + 6 * 100 + 24 * 25);
  });

  it("agrees with the server on the thali", () => {
    const lines = [math("a", null, 2, 2200), math("b", "a", 1, 0), math("c", "b", 1, 0), math("d", "b", 2, 150)];
    // The server: total 5000, GST 5000 / 11 = 455 (tests/test_nested_modifiers.py).
    expect(orderMath(lines)).toEqual({ subtotal_cents: 5000, adjustments: {}, total_cents: 5000, gst_cents: 455 });
  });

  it("counts a line whose parent is gone as its own quantity, like the server", () => {
    expect([...extendedQuantities([math("o", "gone", 5, 10)])]).toEqual([["o", 5]]);
  });

  it("leaves a one-level order as it was", () => {
    const lines = [math("a", null, 2, 1850), math("b", "a", 1, 150)];
    expect(orderMath(lines)).toEqual({ subtotal_cents: 4000, adjustments: {}, total_cents: 4000, gst_cents: 364 });
  });
});

describe("the line tree", () => {
  const lines = [...thali("A"), dosa("B1")].map((l) => ({ id: l.id, parent_line_id: l.parent_line_id ?? null }));

  it("finds an item with everything under it", () => {
    expect([...subtreeIds(lines, ["A1"])].sort()).toEqual(["A1", "A2", "A3", "A4"]);
    expect([...subtreeIds(lines, ["B1"])]).toEqual(["B1"]);
    // Whatever order the lines come in.
    expect([...subtreeIds([...lines].reverse(), ["A1"])].sort()).toEqual(["A1", "A2", "A3", "A4"]);
  });
});

describe("an order with nested choices, rung up offline", () => {
  const start = placed(1, "O1", [...thali("A"), dosa("B1")]);

  it("records the lines as the till sent them and totals them like the server", () => {
    const event = placeEvent(TILL, placeBody(1, "O1", thali("A")));
    const sent = event.payload.lines as { id: string; parent_line_id: string | null }[];
    expect(sent.map((l) => [l.id, l.parent_line_id])).toEqual([
      ["A1", null],
      ["A2", "A1"],
      ["A3", "A2"],
      ["A4", "A2"],
    ]);
    const o = start.order;
    expect([o.subtotal_cents, o.total_cents, o.balance_cents, o.unsent_lines]).toEqual([6850, 6850, 6850, 5]);
  });

  it("adds an item with nested choices", () => {
    const added = applyEvent(start.order, addLinesEvent(TILL, start.order, { ...cmd(2), lines: thali("C", 1) })).order!;
    expect(added.total_cents).toBe(6850 + 2200 + 300);
    expect(added.lines).toHaveLength(9);
  });

  it("takes an item off with its modifiers and their own choices", () => {
    const event = removeLinesEvent(TILL, start.order, { ...cmd(2), line_ids: ["A1"], reason: "Changed mind" });
    // The event names the item only, as the server's does.
    expect(event.payload).toEqual({ order_id: "O1", line_ids: ["A1"], reason: "Changed mind" });
    const after = applyEvent(start.order, event).order!;
    expect(after.lines.map((l) => [l.id, l.removed])).toEqual([
      ["A1", true],
      ["A2", true],
      ["A3", true],
      ["A4", true],
      ["B1", false],
    ]);
    expect([after.total_cents, after.unsent_lines]).toEqual([1850, 1]);
    expect(applyEvent(after, event).order?.total_cents).toBe(1850); // applying it twice changes nothing
  });

  it("refuses to take off a modifier or a nested choice on its own", () => {
    for (const id of ["A2", "A4"]) {
      let refused: unknown;
      try {
        removeLinesEvent(TILL, start.order, { ...cmd(2), line_ids: [id], reason: "x" });
      } catch (err) {
        refused = err;
      }
      expect(refused).toBeInstanceOf(ApiError);
      expect((refused as ApiError).code).toBe("unknown_line");
    }
  });

  it("counts the nested choices when checking a removal against what's been paid", () => {
    const pay = payEvent(TILL, start.order, { ...cmd(2), payment_id: "P1", method: "cash", amount_cents: 2000 });
    const paid = applyEvent(start.order, pay).order!;
    // Without the thali and all under it only $18.50 is left, less than the $20 paid.
    let refused: unknown;
    try {
      removeLinesEvent(TILL, paid, { ...cmd(3), line_ids: ["A1"], reason: "x" });
    } catch (err) {
      refused = err;
    }
    expect((refused as ApiError).code).toBe("below_paid");
    // Taking the dosa off leaves $50.00, so that is fine.
    expect(removeLinesEvent(TILL, paid, { ...cmd(3), line_ids: ["B1"], reason: "x" }).type).toBe("order.lines_removed");
  });

  it("sends every level to the kitchen", () => {
    const event = kitchenEvent(TILL, start.order, cmd(2));
    expect(event.payload.line_ids).toEqual(["A1", "A2", "A3", "A4", "B1"]);
    expect(applyEvent(start.order, event).order?.unsent_lines).toBe(0);
  });
});
