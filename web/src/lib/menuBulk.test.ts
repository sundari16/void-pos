import { describe, expect, it } from "vitest";
import {
  checkAction,
  checkHours,
  changePhrases,
  createMenuBulkApi,
  editOperations,
  emptyAction,
  filterItems,
  hoursForm,
  isUnrestricted,
  NO_FILTER,
  summaryLine,
} from "./menuBulk";

const item = (name: string, category: string | null, is_available = true) => ({
  id: name,
  name,
  category,
  kitchen_name: null,
  is_available,
  base_price_cents: 1000,
});

describe("filterItems", () => {
  const items = [item("Masala Dosa", "Mains"), item("Garlic Naan", "Breads", false), item("Water", null)];
  it("filters by category, including uncategorised", () => {
    expect(filterItems(items, { ...NO_FILTER, category: "Mains" }).map((i) => i.name)).toEqual(["Masala Dosa"]);
    expect(filterItems(items, { ...NO_FILTER, category: "Uncategorised" }).map((i) => i.name)).toEqual(["Water"]);
  });
  it("filters by availability and by every search word", () => {
    expect(filterItems(items, { ...NO_FILTER, availability: "off" }).map((i) => i.name)).toEqual(["Garlic Naan"]);
    expect(filterItems(items, { ...NO_FILTER, search: "dosa main" }).map((i) => i.name)).toEqual(["Masala Dosa"]);
    expect(filterItems(items, { ...NO_FILTER, search: "zzz" })).toEqual([]);
  });
});

describe("checkAction", () => {
  const ids = ["A", "B"];
  it("moves to a category, blank clearing it", () => {
    expect(checkAction({ ...emptyAction("move"), category: " Drinks " }, ids)).toEqual({
      value: { op: "move", item_ids: ids, category: "Drinks" },
    });
    expect(checkAction(emptyAction("move"), ids)).toEqual({
      value: { op: "move", item_ids: ids, category: null },
    });
  });
  it("changes prices by percent or amount", () => {
    expect(checkAction({ ...emptyAction("price_percent"), percent: "-5%" }, ids)).toEqual({
      value: { op: "price_percent", item_ids: ids, percent: -5 },
    });
    expect("errors" in checkAction({ ...emptyAction("price_percent"), percent: "" }, ids)).toBe(true);
    expect(checkAction({ ...emptyAction("price_amount"), amount: "-0.50" }, ids)).toEqual({
      value: { op: "price_amount", item_ids: ids, cents: -50 },
    });
    expect("errors" in checkAction({ ...emptyAction("set_price"), amount: "-1" }, ids)).toBe(true);
  });
  it("sets hours, and clears them when both are blank", () => {
    expect(checkAction({ ...emptyAction("set_hours"), available_from: "11:00", available_to: "15:00" }, ids)).toEqual({
      value: { op: "set_hours", item_ids: ids, available_from: "11:00", available_to: "15:00" },
    });
    expect(checkAction(emptyAction("set_hours"), ids)).toEqual({
      value: { op: "set_hours", item_ids: ids, available_from: null, available_to: null },
    });
    expect("errors" in checkAction({ ...emptyAction("set_hours"), available_from: "9:00", available_to: "09:00" }, ids)).toBe(true);
  });
  it("needs text to find when renaming", () => {
    expect("errors" in checkAction(emptyAction("rename"), ids)).toBe(true);
    expect(checkAction({ ...emptyAction("rename"), find: "Lg", replace: "Large" }, ids)).toEqual({
      value: { op: "rename", item_ids: ids, find: "Lg", replace: "Large" },
    });
  });
});

describe("editOperations", () => {
  const items = [item("Dosa", "Mains"), item("Naan", "Breads")];
  it("only sends what changed", () => {
    const edits = new Map([
      ["Dosa", { name: "Ghee Dosa", price: "10.00" }],
      ["Naan", { name: "Naan", price: "4.50" }],
    ]);
    expect(editOperations(edits, items)).toEqual({
      value: [
        { op: "rename", item_ids: ["Dosa"], name: "Ghee Dosa" },
        { op: "set_price", item_ids: ["Naan"], cents: 450 },
      ],
    });
  });
  it("names the item whose price can't be read", () => {
    expect(editOperations(new Map([["Naan", { price: "abc" }]]), items)).toEqual({
      error: "Naan: Enter an amount like 12.50.",
    });
  });
});

describe("the preview", () => {
  it("describes each change for people", () => {
    expect(
      changePhrases({
        id: "A",
        name: "Dosa",
        action: "update",
        before: { base_price_cents: 1850, is_available: true },
        after: { base_price_cents: 2035, is_available: false },
      }),
    ).toEqual(["Price $18.50 → $20.35", "Status on sale → sold out"]);
    expect(summaryLine({ preview: true, updated: 2, deleted: 1, items: [] })).toBe("2 changed, 1 deleted");
  });
});

describe("category hours", () => {
  it("checks the form", () => {
    const form = { ...hoursForm(), available_from: "11:00", available_to: "15:00", days: [4, 0, 1] };
    expect(checkHours("Lunch", form)).toEqual({
      value: { category: "Lunch", available_from: "11:00", available_to: "15:00", days: [0, 1, 4] },
    });
    expect("errors" in checkHours("Lunch", { ...form, days: [] })).toBe(true);
    expect(isUnrestricted(hoursForm())).toBe(true);
    expect(isUnrestricted(form)).toBe(false);
  });
});

describe("the api", () => {
  it("posts a batch with the admin token, and surfaces the server's message", async () => {
    const calls: { url: string; init?: RequestInit }[] = [];
    const api = createMenuBulkApi(
      "tok",
      async (url, init) => {
        calls.push({ url, init });
        return init?.method === "POST" && calls.length === 2
          ? new Response(JSON.stringify({ detail: "no", code: "invalid_price" }), { status: 422 })
          : new Response(JSON.stringify({ preview: true, updated: 0, deleted: 0, items: [] }), { status: 200 });
      },
      () => "http://x",
    );
    await api.previewBulk("L1", [{ op: "delete", item_ids: ["A"] }]);
    expect(calls[0].url).toBe("http://x/locations/L1/menu/bulk");
    expect(JSON.parse(String(calls[0].init?.body))).toEqual({
      operations: [{ op: "delete", item_ids: ["A"] }],
      preview: true,
    });
    expect((calls[0].init?.headers as Record<string, string>).Authorization).toBe("Bearer tok");
    await expect(api.applyBulk("L1", [{ op: "delete", item_ids: ["A"] }])).rejects.toMatchObject({
      code: "invalid_price",
      status: 422,
    });
  });
});
