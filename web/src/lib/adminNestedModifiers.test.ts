// Nested modifiers in the back office: which groups a modifier can ask for, how the
// change history words it, and how an order's lines are laid out.

import { describe, expect, it } from "vitest";
import { createAdminApi } from "./adminApi";
import {
  describeChange,
  groupsOpenedBy,
  lineRows,
  menuNames,
  modifiersOpening,
  nestableGroups,
} from "./adminMenu";
import type { MenuChange, Modifier, ModifierGroup, OrderLineOut, TillMenu } from "./adminTypes";

function modifier(id: string, group: string, opens: string[] = []): Modifier {
  return { id, group_id: group, name: id, kitchen_name: null, price_delta_cents: 0, modifier_group_ids: opens };
}

function group(id: string, modifiers: Modifier[]): ModifierGroup {
  return {
    id,
    location_id: "loc",
    name: id,
    min_select: 0,
    max_select: null,
    available_from: null,
    available_to: null,
    available_now: true,
    modifiers,
  };
}

const butterChicken = modifier("Butter Chicken", "Choose curry", ["Spice level"]);
const dal = modifier("Dal", "Choose curry");
const medium = modifier("Medium", "Spice level");
const ghee = modifier("Extra ghee", "Add-ons");
const menu: TillMenu = {
  location_id: "loc",
  timezone: "Australia/Brisbane",
  local_time: "12:00:00",
  items: [],
  modifier_groups: [
    group("Choose curry", [butterChicken, dal]),
    group("Spice level", [medium]),
    group("Add-ons", [ghee]),
  ],
};

describe("what a modifier can ask for", () => {
  it("lists the groups a modifier asks for, and who asks for a group", () => {
    expect(groupsOpenedBy(menu, butterChicken).map((g) => g.id)).toEqual(["Spice level"]);
    expect(groupsOpenedBy(menu, dal)).toEqual([]);
    expect(modifiersOpening(menu, "Spice level").map((m) => m.id)).toEqual(["Butter Chicken"]);
    expect(modifiersOpening(menu, "Add-ons")).toEqual([]);
  });

  it("offers only the groups the server would accept", () => {
    // Not its own group, and not one it already asks for.
    expect(nestableGroups(menu, butterChicken).map((g) => g.id)).toEqual(["Add-ons"]);
    // The same group can be asked after several modifiers.
    expect(nestableGroups(menu, dal).map((g) => g.id)).toEqual(["Spice level", "Add-ons"]);
    // Medium is itself asked after Butter Chicken: two levels is the limit.
    expect(nestableGroups(menu, medium)).toEqual([]);
    // "Choose curry" has a modifier that asks for more, so it can't go under another.
    expect(nestableGroups(menu, ghee).map((g) => g.id)).toEqual(["Spice level"]);
  });

  it("reads a menu from a server without nesting as having none", () => {
    const plain: Modifier = { id: "Mild", group_id: "Spice level", name: "Mild", kitchen_name: null, price_delta_cents: 0 };
    const old: TillMenu = { ...menu, modifier_groups: [group("Spice level", [plain]), group("Add-ons", [ghee])] };
    expect(groupsOpenedBy(old, plain)).toEqual([]);
    expect(nestableGroups(old, plain).map((g) => g.id)).toEqual(["Add-ons"]);
  });

  it("attaches and detaches through the modifier's own routes", async () => {
    const calls: Array<{ url: string; method?: string }> = [];
    const impl = async (url: string, init?: RequestInit) => {
      calls.push({ url, method: init?.method });
      return new Response(null, { status: 204 });
    };
    const api = createAdminApi("t", impl, () => "");
    await expect(api.attachGroupToModifier("M 1", "G1")).resolves.toBeUndefined();
    await api.detachGroupFromModifier("M 1", "G1");
    expect(calls).toEqual([
      { url: "/menu/modifiers/M%201/modifier-groups/G1", method: "POST" },
      { url: "/menu/modifiers/M%201/modifier-groups/G1", method: "DELETE" },
    ]);
  });
});

describe("the change history", () => {
  const change = (over: Partial<MenuChange>): MenuChange => ({
    id: "C1",
    number: 1,
    entity: "modifier",
    entity_id: "Butter Chicken",
    action: "attach",
    before: null,
    after: null,
    reverts_id: null,
    actor: "admin",
    changed_at: "2026-12-05T00:00:00Z",
    ...over,
  });
  const names = menuNames(menu);

  it("says what a modifier now asks for, and when it stops", () => {
    expect(describeChange(change({ after: { modifier_group_id: "Spice level" } }), names)).toBe(
      "Butter Chicken: now asks for “Spice level”",
    );
    expect(
      describeChange(
        change({ action: "detach", before: { modifier_group_id: "Spice level" }, reverts_id: "C0" }),
        names,
      ),
    ).toBe("Undo: Butter Chicken: no longer asks for “Spice level”");
  });
});

describe("an order's lines", () => {
  const line = (over: Partial<OrderLineOut>): OrderLineOut => ({
    id: "L",
    parent_line_id: null,
    menu_item_id: null,
    modifier_id: null,
    quantity: 1,
    name: "",
    kitchen_name: null,
    unit_price_cents: 0,
    tax_rate: 0.1,
    category: null,
    seat_number: null,
    course_number: null,
    sent: true,
    removed: false,
    ...over,
  });

  it("puts a modifier's own choices under it, charged per unit all the way down", () => {
    const rows = lineRows([
      line({ id: "A", name: "Thali", quantity: 2, unit_price_cents: 2200 }),
      line({ id: "A1", parent_line_id: "A", name: "Butter Chicken", quantity: 1 }),
      line({ id: "A1a", parent_line_id: "A1", name: "Medium" }),
      line({ id: "A1b", parent_line_id: "A1", name: "Extra ghee", quantity: 2, unit_price_cents: 150 }),
      line({ id: "A2", parent_line_id: "A", name: "No onion" }),
      line({ id: "B", name: "Lassi", unit_price_cents: 650 }),
    ]);
    expect(rows.map((r) => [r.name, r.amountCents, r.isModifier, r.depth])).toEqual([
      ["Thali", 4400, false, 0],
      ["Butter Chicken", 0, true, 1],
      ["Medium", 0, true, 2],
      ["Extra ghee", 600, true, 2],
      ["No onion", 0, true, 1],
      ["Lassi", 650, false, 0],
    ]);
  });

  it("leaves out an item taken off with everything under it", () => {
    const rows = lineRows([
      line({ id: "A", name: "Thali", removed: true }),
      line({ id: "A1", parent_line_id: "A", name: "Butter Chicken", removed: true }),
      line({ id: "A1a", parent_line_id: "A1", name: "Medium", removed: true }),
      line({ id: "B", name: "Lassi", unit_price_cents: 650 }),
    ]);
    expect(rows.map((r) => r.name)).toEqual(["Lassi"]);
  });
});
