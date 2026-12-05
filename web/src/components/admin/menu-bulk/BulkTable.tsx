"use client";

import { memo } from "react";
import { windowLabel } from "@/lib/adminForms";
import { UNCATEGORISED } from "@/lib/adminMenu";
import type { TillMenuItem } from "@/lib/adminTypes";
import type { RowEdit } from "@/lib/menuBulk";
import { Badge, inputClass } from "../ui";

const cell = "px-3 py-1.5 align-middle";

interface RowProps {
  item: TillMenuItem;
  selected: boolean;
  edit: RowEdit | undefined;
  onToggle: (id: string) => void;
  onEdit: (item: TillMenuItem, patch: RowEdit) => void;
}

const Row = memo(function Row({ item, selected, edit, onToggle, onEdit }: RowProps) {
  const hours = windowLabel(item.available_from, item.available_to);
  const dirty = edit !== undefined;
  return (
    <tr className={selected ? "bg-accent/5" : dirty ? "bg-amber-50 dark:bg-amber-950/20" : ""}>
      <td className={`${cell} w-10`}>
        <input
          type="checkbox"
          checked={selected}
          onChange={() => onToggle(item.id)}
          aria-label={`Select ${item.name}`}
          className="size-5"
        />
      </td>
      <td className={`${cell} min-w-[12rem]`}>
        <input
          value={edit?.name ?? item.name}
          onChange={(e) => onEdit(item, { name: e.target.value })}
          aria-label={`Name of ${item.name}`}
          maxLength={200}
          className={`${inputClass} py-1`}
        />
      </td>
      <td className={`${cell} whitespace-nowrap text-muted`}>{item.category?.trim() || UNCATEGORISED}</td>
      <td className={`${cell} w-28`}>
        <input
          value={edit?.price ?? (item.base_price_cents / 100).toFixed(2)}
          onChange={(e) => onEdit(item, { price: e.target.value })}
          aria-label={`Price of ${item.name}`}
          inputMode="decimal"
          className={`${inputClass} py-1 text-right tabular-nums`}
        />
      </td>
      <td className={`${cell} whitespace-nowrap text-muted`}>
        {item.tax_rate === 0 ? "GST free" : `${Math.round(item.tax_rate * 1000) / 10}%`}
      </td>
      <td className={`${cell} whitespace-nowrap text-muted`}>{hours || "all day"}</td>
      <td className={`${cell} whitespace-nowrap`}>
        {!item.is_available ? (
          <Badge tone="bad">Sold out</Badge>
        ) : !item.available_now ? (
          <Badge tone="warn">Not on sale now</Badge>
        ) : (
          <span className="text-muted">On sale</span>
        )}
      </td>
    </tr>
  );
});

/** Every item as a row: pick rows with the boxes, edit a name or price in place. */
export function BulkTable({
  items,
  selected,
  edits,
  onToggle,
  onToggleAll,
  onEdit,
}: {
  items: TillMenuItem[];
  selected: Set<string>;
  edits: Map<string, RowEdit>;
  onToggle: (id: string) => void;
  onToggleAll: (checked: boolean) => void;
  onEdit: (item: TillMenuItem, patch: RowEdit) => void;
}) {
  const allSelected = items.length > 0 && items.every((i) => selected.has(i.id));
  return (
    <div className="overflow-x-auto rounded-2xl border border-border bg-surface">
      <table className="w-full min-w-[44rem] text-sm">
        <thead className="border-b border-border text-left text-muted">
          <tr>
            <th className={`${cell} w-10`}>
              <input
                type="checkbox"
                checked={allSelected}
                onChange={(e) => onToggleAll(e.target.checked)}
                aria-label="Select every item shown"
                className="size-5"
              />
            </th>
            <th className={cell}>Name</th>
            <th className={cell}>Category</th>
            <th className={`${cell} text-right`}>Price</th>
            <th className={cell}>GST</th>
            <th className={cell}>Hours</th>
            <th className={cell}>Status</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {items.map((item) => (
            <Row
              key={item.id}
              item={item}
              selected={selected.has(item.id)}
              edit={edits.get(item.id)}
              onToggle={onToggle}
              onEdit={onEdit}
            />
          ))}
          {items.length === 0 && (
            <tr>
              <td colSpan={7} className="px-4 py-6 text-center text-muted">
                No items match.
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}
