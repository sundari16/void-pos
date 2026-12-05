// Nested modifiers on the till: a modifier that opens groups of its own.
// Thali -> "Choose curry" -> Butter Chicken -> "Spice level" -> Medium.

import { describe, expect, it } from "vitest";
import {
  chosenCents,
  chosenCount,
  chosenModifiers,
  groupsFor,
  selectionProblems,
  setCount,
  toggle,
  type Selection,
} from "./menu";
import { draftItemFrom, itemSubtotalCents, orderTotalCents, toLineIns } from "./order";
import { isNestedChoice, placedItemCents, placedItems } from "./placed";
import type { Modifier, ModifierGroup, OrderLineOut, TillMenu, TillMenuItem } from "./types";

function modifier(id: string, group: string, price = 0, opens: string[] = []): Modifier {
  return {
    id,
    group_id: group,
    name: id,
    kitchen_name: id === "Medium" ? "MED" : null,
    price_delta_cents: price,
    modifier_group_ids: opens,
  };
}

function group(id: string, min: number, max: number | null, modifiers: Modifier[]): ModifierGroup {
  return {
    id,
    location_id: "loc",
    name: id,
    min_select: min,
    max_select: max,
    available_from: null,
    available_to: null,
    available_now: true,
    modifiers,
  };
}

const curry = group("Choose curry", 1, 1, [
  modifier("Butter Chicken", "Choose curry", 0, ["Add-ons", "Spice level"]),
  modifier("Dal", "Choose curry"),
]);
const spice = group("Spice level", 1, 1, [
  modifier("Mild", "Spice level"),
  modifier("Medium", "Spice level"),
]);
const addons = group("Add-ons", 0, 2, [
  modifier("Extra ghee", "Add-ons", 150),
  modifier("Cashews", "Add-ons", 200),
]);

const thali: TillMenuItem = {
  id: "thali",
  location_id: "loc",
  name: "Thali",
  kitchen_name: null,
  category: "Mains",
  base_price_cents: 2200,
  tax_rate: 0.1,
  is_available: true,
  available_from: null,
  available_to: null,
  modifier_group_ids: ["Choose curry"],
  available_now: true,
};

const menu: TillMenu = {
  location_id: "loc",
  timezone: "Australia/Brisbane",
  local_time: "12:00:00",
  items: [thali],
  modifier_groups: [curry, spice, addons],
};

const NOON = "12:00:00";
const groups = groupsFor(thali, menu);
const [curryGroup] = groups;
const [butterChicken, dal] = curryGroup.modifiers;
const [addonsUnder, spiceUnder] = butterChicken.groups ?? [];

/** Butter Chicken, medium, two extra ghee. */
function fullSelection(): Selection {
  let selection = toggle(curryGroup, {}, "Butter Chicken");
  selection = toggle(spiceUnder, selection, "Medium", "Butter Chicken");
  selection = toggle(addonsUnder, selection, "Extra ghee", "Butter Chicken");
  return setCount(addonsUnder, selection, "Extra ghee", 2, "Butter Chicken");
}

describe("the menu", () => {
  it("gives a modifier the groups it opens, in the order the menu lists them", () => {
    expect(groups.map((g) => g.id)).toEqual(["Choose curry"]);
    expect(butterChicken.groups?.map((g) => g.id)).toEqual(["Add-ons", "Spice level"]);
    expect(dal.groups).toBeUndefined();
    // Two levels and no further: a nested group's modifiers open nothing.
    expect(spiceUnder.modifiers.every((m) => m.groups === undefined)).toBe(true);
  });

  it("leaves a menu without nesting exactly as it was", () => {
    const plain: TillMenu = { ...menu, modifier_groups: [spice] };
    const dosa = { ...thali, modifier_group_ids: ["Spice level"] };
    expect(groupsFor(dosa, plain)).toEqual([spice]);
    expect(groupsFor(dosa, plain)[0]).toBe(spice);
    // A menu from a server that doesn't send modifier_group_ids at all.
    const old = group("Spice level", 1, 1, [
      { id: "Mild", group_id: "Spice level", name: "Mild", kitchen_name: null, price_delta_cents: 0 },
    ]);
    expect(groupsFor(dosa, { ...menu, modifier_groups: [old] })).toEqual([old]);
  });

  it("skips a group the menu no longer has", () => {
    const [onlyCurry] = groupsFor(thali, { ...menu, modifier_groups: [curry, spice] });
    expect(onlyCurry.modifiers[0].groups?.map((g) => g.id)).toEqual(["Spice level"]);
  });
});

describe("choosing", () => {
  it("keeps a nested choice apart from the same modifier chosen elsewhere", () => {
    const selection = fullSelection();
    expect(selection).toEqual({
      "Butter Chicken": 1,
      "Butter Chicken/Medium": 1,
      "Butter Chicken/Extra ghee": 2,
    });
    expect(chosenCount(spiceUnder, selection, "Butter Chicken")).toBe(1);
    expect(chosenCount(spiceUnder, selection)).toBe(0);
    expect(chosenCount(addonsUnder, selection, "Butter Chicken")).toBe(2);
  });

  it("swaps a pick-one nested choice and caps a nested group at its maximum", () => {
    let selection = fullSelection();
    selection = toggle(spiceUnder, selection, "Mild", "Butter Chicken");
    expect(selection["Butter Chicken/Mild"]).toBe(1);
    expect(selection["Butter Chicken/Medium"]).toBeUndefined();
    // Add-ons allows two in all, and both are extra ghee already.
    expect(setCount(addonsUnder, selection, "Extra ghee", 5, "Butter Chicken")["Butter Chicken/Extra ghee"]).toBe(2);
    expect(setCount(addonsUnder, selection, "Cashews", 1, "Butter Chicken")["Butter Chicken/Cashews"]).toBeUndefined();
  });

  it("drops what was chosen under a modifier when the modifier goes", () => {
    const selection = fullSelection();
    expect(toggle(curryGroup, selection, "Butter Chicken")).toEqual({});
    // Swapping the curry (pick one) does the same.
    expect(toggle(curryGroup, selection, "Dal")).toEqual({ Dal: 1 });
  });

  it("says what a chosen modifier still needs", () => {
    expect(selectionProblems(groups, {}, NOON)).toEqual(["Choose one from Choose curry"]);
    const curryOnly = toggle(curryGroup, {}, "Butter Chicken");
    expect(selectionProblems(groups, curryOnly, NOON)).toEqual([
      "Choose one from Spice level for Butter Chicken",
    ]);
    expect(selectionProblems(groups, fullSelection(), NOON)).toEqual([]);
    // Dal opens nothing, so it needs nothing more.
    expect(selectionProblems(groups, toggle(curryGroup, {}, "Dal"), NOON)).toEqual([]);
    const tooMany = { ...fullSelection(), "Butter Chicken/Cashews": 1 };
    expect(selectionProblems(groups, tooMany, NOON)).toEqual([
      "Choose at most 2 from Add-ons for Butter Chicken",
    ]);
  });

  it("has no minimum for a nested group outside its hours, and no choices from it", () => {
    const evening = { ...spice, available_from: "17:00:00" };
    const [g] = groupsFor(thali, { ...menu, modifier_groups: [curry, evening, addons] });
    const bc = toggle(g, {}, "Butter Chicken");
    expect(selectionProblems([g], bc, NOON)).toEqual([]);
    expect(selectionProblems([g], { ...bc, "Butter Chicken/Mild": 1 }, NOON)).toEqual([
      "Spice level for Butter Chicken isn't available now",
    ]);
  });

  it("lists nested choices under their modifier and prices them per unit of it", () => {
    const chosen = chosenModifiers(groups, fullSelection());
    expect(chosen).toHaveLength(1);
    expect(chosen[0].modifier.id).toBe("Butter Chicken");
    expect(chosen[0].children?.map((c) => [c.modifier.id, c.quantity])).toEqual([
      ["Extra ghee", 2],
      ["Medium", 1],
    ]);
    expect(chosenCents(chosen)).toBe(300);
    // A modifier with nothing under it reads as it always has.
    expect(chosenModifiers(groups, { Dal: 1 })).toEqual([{ modifier: dal, quantity: 1 }]);
    expect(chosenCents([{ modifier: addons.modifiers[0], quantity: 2 }])).toBe(300);
  });
});

describe("the draft order", () => {
  const chosen = chosenModifiers(groups, fullSelection());

  it("sends a nested choice as a line under its modifier's line", () => {
    const item = draftItemFrom(thali, 2, chosen, "no onion");
    expect(item.modifiers.map((m) => [m.name, Boolean(m.parentRef)])).toEqual([
      ["Butter Chicken", false],
      ["Extra ghee", true],
      ["Medium", true],
      ["no onion", false],
    ]);
    const lines = toLineIns([item]);
    const [itemLine, curryLine, gheeLine, spiceLine, noteLine] = lines;
    expect(curryLine.parent_line_id).toBe(itemLine.id);
    expect(gheeLine).toMatchObject({
      parent_line_id: curryLine.id,
      modifier_id: "Extra ghee",
      quantity: 2,
      unit_price_cents: 150,
      tax_rate_snapshot: 0.1,
      category_snapshot: "Mains",
    });
    expect(spiceLine).toMatchObject({ parent_line_id: curryLine.id, kitchen_name_snapshot: "MED" });
    expect(noteLine).toMatchObject({ parent_line_id: itemLine.id, modifier_id: null });
    // Ids are minted in reading order, so the server lists them the same way.
    const ids = lines.map((l) => l.id);
    expect([...ids].sort()).toEqual(ids);
  });

  it("charges a nested choice once per unit of its modifier per unit of the item", () => {
    const item = draftItemFrom(thali, 2, chosen);
    // 2 thali x (22.00 + 1 curry x 2 ghee x 1.50)
    expect(itemSubtotalCents(item)).toBe(5000);
    const twoCurries = draftItemFrom(thali, 3, [{ ...chosen[0], quantity: 2 }]);
    expect(itemSubtotalCents(twoCurries)).toBe(3 * (2200 + 2 * 2 * 150));
    expect(orderTotalCents([item, twoCurries])).toBe(5000 + 8400);
  });
});

describe("a placed order", () => {
  function line(id: string, price: number, qty = 1, parent: string | null = null): OrderLineOut {
    return {
      id,
      parent_line_id: parent,
      menu_item_id: null,
      modifier_id: null,
      quantity: qty,
      name: id,
      kitchen_name: null,
      unit_price_cents: price,
      tax_rate: 0.1,
      category: null,
      seat_number: null,
      course_number: null,
      sent: false,
      removed: false,
    };
  }

  const lines = [
    line("thali", 2200, 2),
    line("curry", 0, 1, "thali"),
    line("medium", 0, 1, "curry"),
    line("ghee", 150, 2, "curry"),
    line("note", 0, 1, "thali"),
    line("chai", 400),
    line("sugar", 0, 1, "chai"),
  ];

  it("lists a modifier's own choices right after it", () => {
    const [first, second] = placedItems(lines);
    expect(first.modifiers.map((m) => m.id)).toEqual(["curry", "medium", "ghee", "note"]);
    expect(first.modifiers.map((m) => isNestedChoice(first, m))).toEqual([false, true, true, false]);
    expect(second.modifiers.map((m) => m.id)).toEqual(["sugar"]);
    expect(isNestedChoice(second, second.modifiers[0])).toBe(false);
  });

  it("prices every level", () => {
    const [first, second] = placedItems(lines);
    expect(placedItemCents(first)).toBe(5000);
    expect(placedItemCents(second)).toBe(400);
    const twoCurries = lines.map((l) => (l.id === "curry" ? { ...l, quantity: 2 } : l));
    expect(placedItemCents(placedItems(twoCurries)[0])).toBe(2 * (2200 + 2 * 2 * 150));
  });

  it("leaves out an item taken off, with everything under it", () => {
    const off = lines.map((l) =>
      ["thali", "curry", "medium", "ghee", "note"].includes(l.id) ? { ...l, removed: true } : l,
    );
    expect(placedItems(off).map((i) => i.line.id)).toEqual(["chai"]);
  });
});
