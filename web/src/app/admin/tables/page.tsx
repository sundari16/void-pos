"use client";

import { useCallback, useEffect, useId, useMemo, useState, type FormEvent } from "react";
import { useAdminLocation } from "@/components/admin/AdminProvider";
import {
  Card,
  ConfirmButton,
  Dialog,
  ErrorNote,
  Field,
  inputClass,
  Notice,
  PageHeader,
  primaryButton,
  secondaryButton,
  smallButton,
} from "@/components/admin/ui";
import { QrCode } from "@/components/QrCode";
import { errorDetail, type AdminApi } from "@/lib/adminApi";
import type { DiningTable } from "@/lib/adminTypes";
import { expandLabels, isLocalOnly, tableOrderUrl } from "@/lib/qr";

const BASE_KEY = "voidpos.tableQrBase";
const NO_AREA = "No area";

function byArea(tables: DiningTable[]): Array<[string, DiningTable[]]> {
  const groups = new Map<string, DiningTable[]>();
  for (const table of tables) {
    const area = table.area ?? NO_AREA;
    groups.set(area, [...(groups.get(area) ?? []), table]);
  }
  return [...groups];
}

export default function TablesPage() {
  const { api, location } = useAdminLocation();
  const [tables, setTables] = useState<DiningTable[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [base, setBase] = useState("");
  const [showing, setShowing] = useState<DiningTable | null>(null);
  const uid = useId();

  const load = useCallback(async () => {
    try {
      setTables(await api.tables(location.id));
      setError(null);
    } catch (err) {
      setError(errorDetail(err));
    }
  }, [api, location.id]);

  useEffect(() => {
    load();
  }, [load]);

  // The address in the codes: what was typed here last, else where this page was opened.
  useEffect(() => {
    setBase(window.localStorage.getItem(BASE_KEY) ?? window.location.origin);
  }, []);

  function changeBase(value: string) {
    setBase(value);
    window.localStorage.setItem(BASE_KEY, value);
  }

  const groups = useMemo(() => byArea(tables ?? []), [tables]);
  const areas = useMemo(
    () => [...new Set((tables ?? []).flatMap((t) => (t.area ? [t.area] : [])))],
    [tables],
  );
  const venue = location.business_name || location.name;
  const urlFor = (table: DiningTable) => tableOrderUrl(base, location.id, table.id);
  const localOnly = base !== "" && isLocalOnly(base);

  return (
    <>
      <div className="space-y-4 print:hidden">
        <PageHeader title="Tables">
          <button onClick={load} className={smallButton}>
            Refresh
          </button>
          <button
            onClick={() => window.print()}
            disabled={!tables?.length || localOnly}
            className={secondaryButton}
          >
            Print all QR codes
          </button>
        </PageHeader>
        <p className="text-sm text-muted">
          The tills show these tables and what is open on each. Each table has a QR code:
          a customer scans it, orders from their phone, and the order goes to the kitchen
          for that table.
        </p>

        <Card title="QR code address">
          <Field
            label="Web address customers' phones open"
            htmlFor={`${uid}-base`}
            hint="The address the tills use for this server. Phones must be able to reach it: on the shop Wi-Fi, or a public address if you have one."
          >
            <input
              id={`${uid}-base`}
              value={base}
              onChange={(e) => changeBase(e.target.value)}
              inputMode="url"
              placeholder="http://192.168.1.20:3000"
              className={inputClass}
            />
          </Field>
          {localOnly && (
            <div className="mt-3">
              <Notice>
                A phone can&apos;t open this address. Type the address the tills use for this
                server, e.g. http://192.168.1.20:3000, before printing the codes.
              </Notice>
            </div>
          )}
        </Card>

        {error && <ErrorNote>{error}</ErrorNote>}
        {!tables && !error && <p className="text-sm text-muted">Loading…</p>}
        {tables?.length === 0 && (
          <p className="text-sm text-muted">No tables yet. Add the first ones below.</p>
        )}
        {groups.map(([area, list]) => (
          <section key={area} className="rounded-2xl border border-border bg-surface">
            <h2 className="border-b border-border px-4 py-2.5 font-semibold">
              {area} <span className="text-sm font-normal text-muted">({list.length})</span>
            </h2>
            <ul className="divide-y divide-border">
              {list.map((table) => (
                <TableRow
                  key={table.id}
                  api={api}
                  table={table}
                  onShow={() => setShowing(table)}
                  onChanged={load}
                />
              ))}
            </ul>
          </section>
        ))}

        {tables && <AddTables api={api} locationId={location.id} areas={areas} onAdded={load} />}
      </div>

      {showing && (
        <div className="print:hidden">
          <Dialog title={`Table ${showing.label}`} onClose={() => setShowing(null)}>
            <div className="space-y-3 text-center">
              <QrCode
                value={urlFor(showing)}
                label={`QR code for table ${showing.label}`}
                className="mx-auto w-64 max-w-full rounded-lg"
              />
              <p className="select-all break-all font-mono text-xs text-muted">{urlFor(showing)}</p>
              {localOnly && (
                <Notice>A phone can&apos;t open this address. Change it at the top of the page.</Notice>
              )}
            </div>
          </Dialog>
        </div>
      )}

      {/* What "Print all QR codes" puts on paper: one card per table, nothing else. */}
      <div className="qr-print hidden print:block">
        <div className="grid grid-cols-2 gap-6">
          {(tables ?? []).map((table) => (
            <div
              key={table.id}
              className="break-inside-avoid rounded-xl border border-black p-4 text-center text-black"
            >
              <p className="text-sm font-semibold">{venue}</p>
              <p className="text-3xl font-bold">Table {table.label}</p>
              {table.area && <p className="text-sm">{table.area}</p>}
              <QrCode
                value={urlFor(table)}
                label={`QR code for table ${table.label}`}
                className="mx-auto my-2 w-56"
              />
              <p className="text-sm font-medium">Scan to order from your phone</p>
            </div>
          ))}
        </div>
      </div>
    </>
  );
}

function TableRow({
  api,
  table,
  onShow,
  onChanged,
}: {
  api: AdminApi;
  table: DiningTable;
  onShow: () => void;
  onChanged: () => Promise<void>;
}) {
  const [error, setError] = useState<string | null>(null);

  async function remove() {
    try {
      await api.removeTable(table.id);
      await onChanged();
    } catch (err) {
      setError(errorDetail(err));
    }
  }

  return (
    <li className="px-4 py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p>
          <span className="font-semibold">Table {table.label}</span>
          {table.seats && <span className="text-sm text-muted"> · seats {table.seats}</span>}
        </p>
        <div className="flex flex-wrap items-center gap-2">
          <button onClick={onShow} className={smallButton}>
            QR code
          </button>
          <ConfirmButton
            label="Remove"
            question={`Remove table ${table.label}? Its QR code stops working.`}
            confirmLabel="Remove"
            onConfirm={remove}
          />
        </div>
      </div>
      {error && <p className="mt-2 text-sm text-red-700 dark:text-red-300">{error}</p>}
    </li>
  );
}

function AddTables({
  api,
  locationId,
  areas,
  onAdded,
}: {
  api: AdminApi;
  locationId: string;
  areas: string[];
  onAdded: () => Promise<void>;
}) {
  const [label, setLabel] = useState("");
  const [area, setArea] = useState("");
  const [seats, setSeats] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const uid = useId();

  async function submit(event: FormEvent) {
    event.preventDefault();
    const labels = expandLabels(label);
    if (labels.length === 0) {
      setError("Give a table number or name, or a range like 1-12 (60 tables at most).");
      return;
    }
    const seatCount = seats.trim() === "" ? null : Number(seats);
    if (seatCount !== null && (!Number.isInteger(seatCount) || seatCount < 1 || seatCount > 99)) {
      setError("Seats is a whole number from 1 to 99, or leave it blank.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      for (const one of labels) {
        await api.addTable(locationId, { label: one, area: area.trim() || null, seats: seatCount });
      }
      setLabel("");
    } catch (err) {
      setError(errorDetail(err));
    } finally {
      await onAdded();
      setBusy(false);
    }
  }

  return (
    <Card title="Add tables">
      <form onSubmit={submit} className="space-y-3" noValidate>
        <div className="grid gap-3 sm:grid-cols-3">
          <Field
            label="Table"
            htmlFor={`${uid}-label`}
            hint="A number or name, or a range like 1-12 to add several."
          >
            <input
              id={`${uid}-label`}
              value={label}
              onChange={(e) => setLabel(e.target.value)}
              maxLength={40}
              className={inputClass}
            />
          </Field>
          <Field label="Area (optional)" htmlFor={`${uid}-area`} hint="e.g. Inside, Patio.">
            <input
              id={`${uid}-area`}
              value={area}
              onChange={(e) => setArea(e.target.value)}
              maxLength={60}
              list={`${uid}-areas`}
              className={inputClass}
            />
            <datalist id={`${uid}-areas`}>
              {areas.map((a) => (
                <option key={a} value={a} />
              ))}
            </datalist>
          </Field>
          <Field label="Seats (optional)" htmlFor={`${uid}-seats`}>
            <input
              id={`${uid}-seats`}
              value={seats}
              onChange={(e) => setSeats(e.target.value)}
              inputMode="numeric"
              className={`${inputClass} tabular-nums`}
            />
          </Field>
        </div>
        {error && <ErrorNote>{error}</ErrorNote>}
        <button type="submit" disabled={busy} className={primaryButton}>
          {busy ? "Adding…" : "Add"}
        </button>
      </form>
    </Card>
  );
}
