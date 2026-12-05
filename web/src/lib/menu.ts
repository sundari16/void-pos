// The till's menu: what is on sale now, and which modifier choices an item allows.
// Mirrors the backend's rules (src/void_pos/menu/availability.py, orders/rules.py), so the
// till greys out what the server would refuse. Times are local "HH:MM:SS" strings in the
// location's timezone, which compare correctly as plain strings.

import type { Modifier, ModifierGroup, TillMenu, TillMenuItem } from "./types";

/** The wall-clock time in `timeZone` as "HH:MM:SS". */
export function localClock(timeZone: string, now: Date = new Date()): string {
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone,
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
  }).formatToParts(now);
  const part = (type: string) => parts.find((p) => p.type === type)?.value ?? "00";
  return `${part("hour")}:${part("minute")}:${part("second")}`;
}

/** [from, to) in local time; a window ending before it starts runs past midnight. */
export function inWindow(from: string | null, to: string | null, at: string): boolean {
  if (from === null) return to === null || at < to;
  if (to === null) return at >= from;
  if (from < to) return from <= at && at < to;
  return at >= from || at < to;
}

export function itemOnSale(item: TillMenuItem, at: string): boolean {
  return item.is_available && inWindow(item.available_from, item.available_to, at);
}

export function groupOnSale(group: ModifierGroup, at: string): boolean {
  return inWindow(group.available_from, group.available_to, at);
}

/** "From 11:00" / "Until 15:00" / "11:00–15:00" for an item's window, or null. */
export function windowLabel(from: string | null, to: string | null): string | null {
  const hm = (t: string) => t.slice(0, 5);
  if (from && to) return `${hm(from)}–${hm(to)}`;
  if (from) return `From ${hm(from)}`;
  if (to) return `Until ${hm(to)}`;
  return null;
}

/** The item's modifier groups. A modifier that opens groups of its own (Butter Chicken
 *  opens "Spice level") carries them in `groups`, for the dialog to offer once it is
 *  chosen. Choices go two levels deep and no further. */
export function groupsFor(item: TillMenuItem, menu: TillMenu): ModifierGroup[] {
  const byId = new Map(menu.modifier_groups.map((g) => [g.id, g]));
  return item.modifier_group_ids.flatMap((id) => {
    const group = byId.get(id);
    return group ? [withNestedGroups(group, byId)] : [];
  });
}

function withNestedGroups(group: ModifierGroup, byId: Map<string, ModifierGroup>): ModifierGroup {
  if (!group.modifiers.some((m) => m.modifier_group_ids?.length)) return group;
  return {
    ...group,
    modifiers: group.modifiers.map((m) => {
      const groups = (m.modifier_group_ids ?? []).flatMap((id) => byId.get(id) ?? []);
      return groups.length > 0 ? { ...m, groups } : m;
    }),
  };
}

/** Chosen modifiers with how many of each, per unit of what they sit under. A choice on
 *  the item is keyed by its modifier id; a choice under a chosen modifier (a nested
 *  choice) by "<that modifier's id>/<its own id>". */
export type Selection = Record<string, number>;

/** A modifier's key in a selection; `under` is the id of the modifier it sits under. */
export function selectionKey(modifierId: string, under?: string): string {
  return under ? `${under}/${modifierId}` : modifierId;
}

export function chosenCount(group: ModifierGroup, selection: Selection, under?: string): number {
  return group.modifiers.reduce((sum, m) => sum + (selection[selectionKey(m.id, under)] ?? 0), 0);
}

/** Take a choice out, and with it whatever was chosen under it. */
function drop(selection: Selection, key: string): void {
  delete selection[key];
  for (const other of Object.keys(selection)) {
    if (other.startsWith(`${key}/`)) delete selection[other];
  }
}

/** Tap a modifier: a pick-one group swaps its choice; otherwise it toggles on or off. */
export function toggle(
  group: ModifierGroup,
  selection: Selection,
  modifierId: string,
  under?: string,
): Selection {
  const next = { ...selection };
  const key = selectionKey(modifierId, under);
  if (next[key]) {
    drop(next, key);
    return next;
  }
  if (group.max_select === 1) for (const m of group.modifiers) drop(next, selectionKey(m.id, under));
  next[key] = 1;
  return next;
}

/** Change how many of a chosen modifier, within the group's maximum. 0 removes it. */
export function setCount(
  group: ModifierGroup,
  selection: Selection,
  modifierId: string,
  count: number,
  under?: string,
): Selection {
  const next = { ...selection };
  const key = selectionKey(modifierId, under);
  const others = chosenCount(group, selection, under) - (selection[key] ?? 0);
  const limit = group.max_select === null ? 99 : group.max_select - others;
  const clamped = Math.max(0, Math.min(count, limit));
  if (clamped === 0) drop(next, key);
  else next[key] = clamped;
  return next;
}

/** What still has to change before the item can go on the order, as plain sentences.
 *  A chosen modifier's own groups are checked too ("... from Spice level for Butter
 *  Chicken"). */
export function selectionProblems(
  groups: ModifierGroup[],
  selection: Selection,
  at: string,
): string[] {
  const problems: string[] = [];
  const check = (group: ModifierGroup, under?: Modifier) => {
    const count = chosenCount(group, selection, under?.id);
    const name = under ? `${group.name} for ${under.name}` : group.name;
    if (!groupOnSale(group, at)) {
      if (count > 0) problems.push(`${name} isn't available now`);
      return;
    }
    if (count < group.min_select) {
      problems.push(`Choose ${group.min_select === 1 ? "one" : `at least ${group.min_select}`} from ${name}`);
    } else if (group.max_select !== null && count > group.max_select) {
      problems.push(`Choose at most ${group.max_select} from ${name}`);
    }
  };
  for (const group of groups) {
    check(group);
    for (const modifier of group.modifiers) {
      if (!selection[modifier.id]) continue;
      for (const nested of modifier.groups ?? []) check(nested, modifier);
    }
  }
  return problems;
}

/** "Choose 1", "Up to 3", "Choose 1–2", "Optional" for a group's heading. */
export function limitLabel(group: ModifierGroup): string {
  const { min_select: min, max_select: max } = group;
  if (min === 0) return max === null ? "Optional" : `Up to ${max}`;
  if (max === min) return `Choose ${min}`;
  return max === null ? `At least ${min}` : `Choose ${min}–${max}`;
}

export interface ChosenModifier {
  modifier: Modifier;
  quantity: number;
  /** What was chosen under this modifier (nested choices), each per unit of it. */
  children?: ChosenModifier[];
}

export function chosenModifiers(groups: ModifierGroup[], selection: Selection): ChosenModifier[] {
  return groups.flatMap((g) =>
    g.modifiers.flatMap((m): ChosenModifier[] => {
      const quantity = selection[m.id];
      if (!quantity) return [];
      const children = (m.groups ?? []).flatMap((nested) =>
        nested.modifiers.flatMap((n) => {
          const count = selection[selectionKey(n.id, m.id)];
          return count ? [{ modifier: n, quantity: count }] : [];
        }),
      );
      return [children.length > 0 ? { modifier: m, quantity, children } : { modifier: m, quantity }];
    }),
  );
}

/** What the chosen modifiers add to one unit of the item, nested choices included. */
export function chosenCents(chosen: ChosenModifier[]): number {
  return chosen.reduce(
    (sum, c) => sum + c.quantity * (c.modifier.price_delta_cents + chosenCents(c.children ?? [])),
    0,
  );
}
