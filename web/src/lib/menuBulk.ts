// The back office's bulk menu edit and category selling hours: the API calls, and the
// pure helpers behind the screen (filters, turning the form into operations, describing
// the before/after preview).

import { ApiError } from "./api";
import { apiBase } from "./config";
import { dollarsToCents, displayTime, parseTime, type Checked, type Errors } from "./adminForms";
import type { MenuItem } from "./adminTypes";
import { formatCents } from "./money";
import { UNCATEGORISED } from "./adminMenu";

// --- wire types ----------------------------------------------------------------------

export type BulkOperation =
  | { op: "move"; item_ids: string[]; category: string | null }
  | { op: "price_amount"; item_ids: string[]; cents: number }
  | { op: "price_percent"; item_ids: string[]; percent: number }
  | { op: "set_price"; item_ids: string[]; cents: number }
  | { op: "set_tax_rate"; item_ids: string[]; tax_rate: number }
  | { op: "set_available"; item_ids: string[]; is_available: boolean }
  | {
      op: "set_hours";
      item_ids: string[];
      available_from: string | null;
      available_to: string | null;
    }
  | { op: "rename"; item_ids: string[]; name: string }
  | { op: "rename"; item_ids: string[]; find: string; replace: string }
  | { op: "delete"; item_ids: string[] };

export interface BulkItemResult {
  id: string;
  name: string;
  action: "update" | "delete" | "unchanged";
  before: Record<string, unknown>;
  after: Record<string, unknown>;
}

export interface BulkResult {
  preview: boolean;
  updated: number;
  deleted: number;
  items: BulkItemResult[];
}

export interface CategoryHours {
  category: string;
  available_from: string | null;
  available_to: string | null;
  /** Monday = 0 to Sunday = 6. */
  days: number[];
  summary: string;
}

export interface CategoryHoursIn {
  category: string;
  available_from: string | null;
  available_to: string | null;
  days: number[];
}

// --- API -----------------------------------------------------------------------------

type Fetch = (input: string, init?: RequestInit) => Promise<Response>;

const enc = encodeURIComponent;

export function createMenuBulkApi(
  token: string,
  fetchImpl: Fetch = (input, init) => fetch(input, init),
  base = () => apiBase(),
) {
  async function request<T>(
    path: string,
    method: "GET" | "POST" | "PUT" | "DELETE",
    body?: unknown,
  ): Promise<T> {
    const headers: Record<string, string> = { Authorization: `Bearer ${token}` };
    if (body !== undefined) headers["Content-Type"] = "application/json";
    let res: Response;
    try {
      res = await fetchImpl(`${base()}${path}`, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch {
      throw new ApiError(0, "network_error", `can't reach the server at ${base()}`);
    }
    if (!res.ok) {
      try {
        const err = (await res.json()) as Record<string, unknown>;
        const detail = typeof err.detail === "string" ? err.detail : JSON.stringify(err);
        const code = typeof err.code === "string" ? err.code : `http_${res.status}`;
        throw new ApiError(res.status, code, detail, err);
      } catch (e) {
        if (e instanceof ApiError) throw e;
        throw new ApiError(res.status, `http_${res.status}`, res.statusText || "request failed");
      }
    }
    if (res.status === 204) return undefined as T;
    return (await res.json()) as T;
  }

  return {
    /** Work out a batch and show each item before and after; nothing is saved. */
    previewBulk(locationId: string, operations: BulkOperation[]): Promise<BulkResult> {
      return request(`/locations/${enc(locationId)}/menu/bulk`, "POST", {
        operations,
        preview: true,
      });
    },
    /** Apply a batch, all or nothing. */
    applyBulk(locationId: string, operations: BulkOperation[]): Promise<BulkResult> {
      return request(`/locations/${enc(locationId)}/menu/bulk`, "POST", { operations });
    },
    categoryHours(locationId: string): Promise<CategoryHours[]> {
      return request(`/locations/${enc(locationId)}/menu/category-hours`, "GET");
    },
    setCategoryHours(locationId: string, body: CategoryHoursIn): Promise<CategoryHours[]> {
      return request(`/locations/${enc(locationId)}/menu/category-hours`, "PUT", body);
    },
    clearCategoryHours(locationId: string, category: string): Promise<void> {
      return request(
        `/locations/${enc(locationId)}/menu/category-hours?category=${enc(category)}`,
        "DELETE",
      );
    },
  };
}

export type MenuBulkApi = ReturnType<typeof createMenuBulkApi>;

// --- filters -------------------------------------------------------------------------

export interface ItemFilter {
  /** "" for every category, UNCATEGORISED for items without one. */
  category: string;
  search: string;
  availability: "all" | "on" | "off";
}

export const NO_FILTER: ItemFilter = { category: "", search: "", availability: "all" };

export function filterItems<T extends Pick<MenuItem, "name" | "category" | "kitchen_name" | "is_available">>(
  items: T[],
  filter: ItemFilter,
): T[] {
  const words = filter.search.trim().toLowerCase().split(/\s+/).filter(Boolean);
  return items.filter((item) => {
    const category = item.category?.trim() || UNCATEGORISED;
    if (filter.category && category !== filter.category) return false;
    if (filter.availability === "on" && !item.is_available) return false;
    if (filter.availability === "off" && item.is_available) return false;
    if (words.length === 0) return true;
    const haystack = `${item.name} ${item.kitchen_name ?? ""} ${category}`.toLowerCase();
    return words.every((w) => haystack.includes(w));
  });
}

// --- the action form -> operations -----------------------------------------------------

export type ActionKind =
  | "move"
  | "price_amount"
  | "price_percent"
  | "set_price"
  | "set_tax_rate"
  | "set_available"
  | "set_hours"
  | "rename"
  | "delete";

export const ACTIONS: { kind: ActionKind; label: string }[] = [
  { kind: "move", label: "Move to a category" },
  { kind: "price_percent", label: "Change price by a percentage" },
  { kind: "price_amount", label: "Change price by an amount" },
  { kind: "set_price", label: "Set the price" },
  { kind: "set_tax_rate", label: "Set the GST" },
  { kind: "set_available", label: "Put on sale or sold out" },
  { kind: "set_hours", label: "Set the hours sold" },
  { kind: "rename", label: "Rename (find and replace)" },
  { kind: "delete", label: "Delete" },
];

export interface ActionForm {
  kind: ActionKind;
  category: string;
  /** Percent, e.g. "10" or "-5". */
  percent: string;
  /** Dollars, e.g. "1.50" or "-0.50". */
  amount: string;
  tax_rate: string;
  available: "on" | "off";
  available_from: string;
  available_to: string;
  find: string;
  replace: string;
}

export function emptyAction(kind: ActionKind = "move"): ActionForm {
  return {
    kind,
    category: "",
    percent: "",
    amount: "",
    tax_rate: "0.1",
    available: "off",
    available_from: "",
    available_to: "",
    find: "",
    replace: "",
  };
}

/** Turn the filled-in action into the operation to send for the chosen items. */
export function checkAction(form: ActionForm, itemIds: string[]): Checked<BulkOperation, ActionForm> {
  const errors: Errors<ActionForm> = {};
  switch (form.kind) {
    case "move": {
      const category = form.category.trim();
      if (category.length > 120) return { errors: { category: "Keep the category under 120 characters." } };
      return { value: { op: "move", item_ids: itemIds, category: category || null } };
    }
    case "price_percent": {
      const text = form.percent.trim().replace(/%$/, "");
      const percent = Number(text);
      if (!text || !Number.isFinite(percent) || percent <= -100 || percent > 1000 || percent === 0) {
        return { errors: { percent: "Enter a percentage like 10 or -5." } };
      }
      return { value: { op: "price_percent", item_ids: itemIds, percent } };
    }
    case "price_amount": {
      const cents = dollarsToCents(form.amount, { allowNegative: true });
      if ("error" in cents || cents.cents === 0) {
        return { errors: { amount: "error" in cents ? cents.error : "Enter an amount like 1.50 or -0.50." } };
      }
      return { value: { op: "price_amount", item_ids: itemIds, cents: cents.cents } };
    }
    case "set_price": {
      const cents = dollarsToCents(form.amount);
      if ("error" in cents) return { errors: { amount: cents.error } };
      return { value: { op: "set_price", item_ids: itemIds, cents: cents.cents } };
    }
    case "set_tax_rate":
      return { value: { op: "set_tax_rate", item_ids: itemIds, tax_rate: Number(form.tax_rate) } };
    case "set_available":
      return {
        value: { op: "set_available", item_ids: itemIds, is_available: form.available === "on" },
      };
    case "set_hours": {
      const from = parseTime(form.available_from);
      const to = parseTime(form.available_to);
      if ("error" in from) errors.available_from = from.error;
      if ("error" in to) errors.available_to = to.error;
      if (Object.keys(errors).length > 0) return { errors };
      const f = "value" in from ? from.value : null;
      const t = "value" in to ? to.value : null;
      if (f && t && f === t) {
        return { errors: { available_to: "The hours can't start and end at the same time." } };
      }
      return { value: { op: "set_hours", item_ids: itemIds, available_from: f, available_to: t } };
    }
    case "rename":
      if (!form.find) return { errors: { find: "Enter the text to find." } };
      return {
        value: { op: "rename", item_ids: itemIds, find: form.find, replace: form.replace },
      };
    case "delete":
      return { value: { op: "delete", item_ids: itemIds } };
  }
}

export interface RowEdit {
  name?: string;
  /** Dollars as typed. */
  price?: string;
}

/** Inline edits of names and prices as operations; the first row problem comes back as an
 *  error naming the item instead. */
export function editOperations(
  edits: Map<string, RowEdit>,
  items: Pick<MenuItem, "id" | "name" | "base_price_cents">[],
): { value: BulkOperation[] } | { error: string } {
  const ops: BulkOperation[] = [];
  for (const item of items) {
    const edit = edits.get(item.id);
    if (!edit) continue;
    if (edit.name !== undefined && edit.name.trim() !== item.name) {
      const name = edit.name.trim();
      if (!name) return { error: `${item.name}: the name can't be blank.` };
      ops.push({ op: "rename", item_ids: [item.id], name });
    }
    if (edit.price !== undefined) {
      const cents = dollarsToCents(edit.price);
      if ("error" in cents) return { error: `${item.name}: ${cents.error}` };
      if (cents.cents !== item.base_price_cents) {
        ops.push({ op: "set_price", item_ids: [item.id], cents: cents.cents });
      }
    }
  }
  return { value: ops };
}

// --- describing the preview ---------------------------------------------------------------

const FIELD_LABEL: Record<string, string> = {
  name: "Name",
  category: "Category",
  base_price_cents: "Price",
  tax_rate: "GST",
  is_available: "Status",
  available_from: "From",
  available_to: "Until",
  kitchen_name: "Kitchen name",
};

function showValue(field: string, value: unknown): string {
  if (value === null || value === undefined || value === "") return "none";
  if (field === "base_price_cents" && typeof value === "number") return formatCents(value);
  if (field === "tax_rate" && typeof value === "number") return `${Math.round(value * 1000) / 10}%`;
  if (field === "is_available") return value ? "on sale" : "sold out";
  if (field === "available_from" || field === "available_to") return displayTime(String(value));
  return String(value);
}

/** What changes on one item, one phrase per field: "Price $18.50 → $20.35". */
export function changePhrases(result: BulkItemResult): string[] {
  if (result.action === "delete") return ["Deleted"];
  return Object.keys(result.after).map(
    (field) =>
      `${FIELD_LABEL[field] ?? field} ${showValue(field, result.before[field])} → ${showValue(field, result.after[field])}`,
  );
}

export function summaryLine(result: BulkResult): string {
  const parts: string[] = [];
  const unchanged = result.items.filter((i) => i.action === "unchanged").length;
  if (result.updated) parts.push(`${result.updated} changed`);
  if (result.deleted) parts.push(`${result.deleted} deleted`);
  if (unchanged) parts.push(`${unchanged} already as asked`);
  return parts.join(", ") || "nothing to change";
}

// --- category hours --------------------------------------------------------------------

export const DAY_LABELS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"] as const;

export interface HoursForm {
  available_from: string;
  available_to: string;
  days: number[];
}

export function hoursForm(rule?: CategoryHours): HoursForm {
  return {
    available_from: displayTime(rule?.available_from),
    available_to: displayTime(rule?.available_to),
    days: rule ? [...rule.days] : [0, 1, 2, 3, 4, 5, 6],
  };
}

export function checkHours(
  category: string,
  form: HoursForm,
): Checked<CategoryHoursIn, HoursForm> {
  const errors: Errors<HoursForm> = {};
  const from = parseTime(form.available_from);
  const to = parseTime(form.available_to);
  if ("error" in from) errors.available_from = from.error;
  if ("error" in to) errors.available_to = to.error;
  if (form.days.length === 0) errors.days = "Pick at least one day.";
  const f = "value" in from ? from.value : null;
  const t = "value" in to ? to.value : null;
  if (f && t && f === t) errors.available_to = "The hours can't start and end at the same time.";
  if (Object.keys(errors).length > 0) return { errors };
  return {
    value: { category, available_from: f, available_to: t, days: [...form.days].sort((a, b) => a - b) },
  };
}

/** Does saving this form remove the hours (no times and every day)? */
export function isUnrestricted(form: HoursForm): boolean {
  return !form.available_from.trim() && !form.available_to.trim() && form.days.length === 7;
}

