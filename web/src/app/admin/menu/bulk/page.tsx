"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useAdmin, useAdminLocation } from "@/components/admin/AdminProvider";
import { ActionBar } from "@/components/admin/menu-bulk/ActionBar";
import { BulkTable } from "@/components/admin/menu-bulk/BulkTable";
import { CategoryHoursPanel } from "@/components/admin/menu-bulk/CategoryHours";
import { PreviewDialog } from "@/components/admin/menu-bulk/PreviewDialog";
import { ErrorNote, inputClass, PageHeader, primaryButton, secondaryButton, smallButton, Success } from "@/components/admin/ui";
import { errorDetail } from "@/lib/adminApi";
import { categoriesOf, UNCATEGORISED } from "@/lib/adminMenu";
import type { TillMenu, TillMenuItem } from "@/lib/adminTypes";
import {
  createMenuBulkApi,
  editOperations,
  filterItems,
  NO_FILTER,
  summaryLine,
  type BulkOperation,
  type BulkResult,
  type CategoryHours,
  type ItemFilter,
  type RowEdit,
} from "@/lib/menuBulk";

interface Pending {
  title: string;
  operations: BulkOperation[];
  result: BulkResult;
}

export default function BulkEditPage() {
  const { token } = useAdmin();
  const { api, location } = useAdminLocation();
  const bulk = useMemo(() => createMenuBulkApi(token ?? ""), [token]);
  const [menu, setMenu] = useState<TillMenu | null>(null);
  const [rules, setRules] = useState<CategoryHours[]>([]);
  const [filter, setFilter] = useState<ItemFilter>(NO_FILTER);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [edits, setEdits] = useState<Map<string, RowEdit>>(new Map());
  const [pending, setPending] = useState<Pending | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [nextMenu, nextRules] = await Promise.all([api.menu(location.id), bulk.categoryHours(location.id)]);
      setMenu(nextMenu);
      setRules(nextRules);
      setError(null);
    } catch (err) {
      setError(errorDetail(err));
    }
  }, [api, bulk, location.id]);

  useEffect(() => {
    load();
  }, [load]);

  const items = menu?.items ?? [];
  const shown = useMemo(() => filterItems(items, filter), [items, filter]);
  const categories = useMemo(() => categoriesOf(items), [items]);
  const hasUncategorised = items.some((i) => !i.category?.trim());
  const chosen = useMemo(() => items.filter((i) => selected.has(i.id)).map((i) => i.id), [items, selected]);

  const toggle = useCallback((id: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  }, []);

  const toggleAll = useCallback(
    (checked: boolean) => {
      setSelected((prev) => {
        const next = new Set(prev);
        for (const item of shown) {
          if (checked) next.add(item.id);
          else next.delete(item.id);
        }
        return next;
      });
    },
    [shown],
  );

  const editRow = useCallback((item: TillMenuItem, patch: RowEdit) => {
    setDone(null);
    setEdits((prev) => {
      const next = new Map(prev);
      next.set(item.id, { ...prev.get(item.id), ...patch });
      return next;
    });
  }, []);

  async function review(title: string, operations: BulkOperation[]) {
    setBusy(true);
    setError(null);
    setDone(null);
    try {
      setPending({ title, operations, result: await bulk.previewBulk(location.id, operations) });
    } catch (err) {
      setError(errorDetail(err));
    } finally {
      setBusy(false);
    }
  }

  async function apply(operations: BulkOperation[], clearEdits: boolean) {
    setBusy(true);
    setError(null);
    try {
      const result = await bulk.applyBulk(location.id, operations);
      setPending(null);
      setDone(`Saved: ${summaryLine(result)}. You can undo it from Recent changes on the Menu page.`);
      setSelected(new Set());
      if (clearEdits) setEdits(new Map());
      await load();
    } catch (err) {
      setError(errorDetail(err));
    } finally {
      setBusy(false);
    }
  }

  const edited = editOperations(edits, items);
  const editCount = "value" in edited ? new Set(edited.value.map((o) => o.item_ids[0])).size : edits.size;

  return (
    <div className="space-y-4">
      <PageHeader title="Bulk edit">
        <Link href="/admin/menu" className={smallButton}>
          ← Back to the menu
        </Link>
        <button onClick={load} className={smallButton}>
          Refresh
        </button>
      </PageHeader>

      {error && <ErrorNote>{error}</ErrorNote>}
      {done && <Success>{done}</Success>}
      {!menu && !error && <p className="text-sm text-muted">Loading…</p>}

      {menu && (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={filter.category}
              onChange={(e) => setFilter({ ...filter, category: e.target.value })}
              aria-label="Category"
              className={`${inputClass} w-auto`}
            >
              <option value="">All categories</option>
              {categories.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
              {hasUncategorised && <option value={UNCATEGORISED}>{UNCATEGORISED}</option>}
            </select>
            <input
              type="search"
              value={filter.search}
              onChange={(e) => setFilter({ ...filter, search: e.target.value })}
              placeholder="Search items"
              aria-label="Search items"
              className={`${inputClass} w-56`}
            />
            <select
              value={filter.availability}
              onChange={(e) => setFilter({ ...filter, availability: e.target.value as ItemFilter["availability"] })}
              aria-label="On sale"
              className={`${inputClass} w-auto`}
            >
              <option value="all">On sale or sold out</option>
              <option value="on">On sale</option>
              <option value="off">Sold out</option>
            </select>
            <span className="text-sm text-muted">
              Showing {shown.length} of {items.length}
            </span>
            {selected.size > 0 && (
              <button onClick={() => setSelected(new Set())} className={smallButton}>
                Clear selection
              </button>
            )}
          </div>

          {edits.size > 0 && (
            <div className="flex flex-wrap items-center gap-2 rounded-xl border border-amber-300 bg-amber-50 p-3 text-sm dark:border-amber-900 dark:bg-amber-950/40">
              <span className="flex-1">
                {editCount} {editCount === 1 ? "item" : "items"} edited in the table.
                {"error" in edited && <span className="ml-1 text-red-700 dark:text-red-300">{edited.error}</span>}
              </span>
              <button onClick={() => setEdits(new Map())} className={secondaryButton}>
                Discard
              </button>
              <button
                onClick={() => "value" in edited && apply(edited.value, true)}
                disabled={busy || "error" in edited || edited.value.length === 0}
                className={primaryButton}
              >
                Save edits
              </button>
            </div>
          )}

          <BulkTable
            items={shown}
            selected={selected}
            edits={edits}
            onToggle={toggle}
            onToggleAll={toggleAll}
            onEdit={editRow}
          />

          {selected.size > 0 && (
            <ActionBar
              count={chosen.length}
              itemIds={chosen}
              categories={categories}
              busy={busy}
              onReview={(op) =>
                review(`Review: ${chosen.length} ${chosen.length === 1 ? "item" : "items"}`, [op])
              }
            />
          )}

          <CategoryHoursPanel
            api={bulk}
            locationId={location.id}
            categories={categories}
            rules={rules}
            onChanged={load}
          />
        </>
      )}

      {pending && (
        <PreviewDialog
          title={pending.title}
          result={pending.result}
          busy={busy}
          onApply={() => apply(pending.operations, false)}
          onClose={() => setPending(null)}
        />
      )}
    </div>
  );
}
