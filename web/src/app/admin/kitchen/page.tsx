"use client";

import { useCallback, useEffect, useId, useMemo, useState, type FormEvent } from "react";
import { useAdmin } from "@/components/admin/AdminProvider";
import {
  Card,
  ConfirmButton,
  ErrorNote,
  Field,
  inputClass,
  Notice,
  PageHeader,
  primaryButton,
  smallButton,
  Success,
} from "@/components/admin/ui";
import { errorDetail } from "@/lib/adminApi";
import { createStationsApi, type Station, type StationsApi, type StationsOverview } from "@/lib/stations";

const DEFAULT_STATION = "";

export default function KitchenPage() {
  const { token, location } = useAdmin();
  const api = useMemo(() => (token ? createStationsApi(token) : null), [token]);
  const [data, setData] = useState<StationsOverview | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!api || !location) return;
    try {
      setData(await api.overview(location.id));
      setError(null);
    } catch (err) {
      setError(errorDetail(err));
    }
  }, [api, location]);

  useEffect(() => {
    load();
  }, [load]);

  if (!api || !location) return null;

  return (
    <div className="space-y-4">
      <PageHeader title="Kitchen">
        <button onClick={load} className={smallButton}>
          Refresh
        </button>
      </PageHeader>
      <p className="text-sm text-muted">
        With one kitchen printer you don&apos;t need anything here. If you have more than one,
        for example a grill and a bar, add each as a station, give it its printer, and choose
        which menu categories go to it. Each station then prints its own ticket, and the
        kitchen screen can show one station at a time.
      </p>

      {error && <ErrorNote>{error}</ErrorNote>}
      {!data && !error && <p className="text-sm text-muted">Loading…</p>}

      {data && data.stations.length === 0 && (
        <Notice>
          No stations yet, so every order prints on the one kitchen printer set up for this
          server. Add your first station below to start splitting tickets. The first station
          you add also takes every category you don&apos;t assign elsewhere.
        </Notice>
      )}

      {data && (
        <>
          <ul className="space-y-3">
            {data.stations.map((station) => (
              <StationCard key={station.id} api={api} station={station} onChanged={load} />
            ))}
          </ul>
          <AddStation api={api} locationId={location.id} onAdded={load} />
          {data.stations.length > 0 && (
            <Categories
              api={api}
              locationId={location.id}
              data={data}
              onChanged={setData}
              onError={setError}
            />
          )}
        </>
      )}
    </div>
  );
}

function StationCard({
  api,
  station,
  onChanged,
}: {
  api: StationsApi;
  station: Station;
  onChanged: () => Promise<void>;
}) {
  const uid = useId();
  const [name, setName] = useState(station.name);
  const [host, setHost] = useState(station.printer_host ?? "");
  const [port, setPort] = useState(station.printer_port?.toString() ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

  const changed =
    name.trim() !== station.name ||
    host.trim() !== (station.printer_host ?? "") ||
    port.trim() !== (station.printer_port?.toString() ?? "");

  async function run(action: () => Promise<string | void>) {
    setBusy(true);
    setError(null);
    setNote(null);
    try {
      const done = await action();
      if (done) setNote(done);
    } catch (err) {
      setError(errorDetail(err));
    } finally {
      setBusy(false);
    }
  }

  const save = (event: FormEvent) => {
    event.preventDefault();
    const portNumber = port.trim() === "" ? null : Number(port);
    if (portNumber !== null && !Number.isInteger(portNumber)) {
      setError("The printer port is a number, usually 9100. Leave it empty if unsure.");
      return;
    }
    void run(async () => {
      await api.updateStation(station.id, {
        name,
        printer_host: host.trim() === "" ? null : host.trim(),
        printer_port: host.trim() === "" ? null : portNumber,
      });
      await onChanged();
      return "Saved.";
    });
  };

  return (
    <li>
      <Card title={station.name + (station.is_default ? " (default)" : "")}>
        <form onSubmit={save} className="grid gap-3 sm:grid-cols-[1fr_1fr_6rem]">
          <Field label="Station name" htmlFor={`${uid}-name`}>
            <input
              id={`${uid}-name`}
              value={name}
              onChange={(e) => setName(e.target.value)}
              maxLength={60}
              className={inputClass}
            />
          </Field>
          <Field
            label="Printer address"
            htmlFor={`${uid}-host`}
            hint="Leave empty for a station that only uses the kitchen screen."
          >
            <input
              id={`${uid}-host`}
              value={host}
              onChange={(e) => setHost(e.target.value)}
              placeholder="192.168.1.50"
              className={inputClass}
            />
          </Field>
          <Field label="Port" htmlFor={`${uid}-port`}>
            <input
              id={`${uid}-port`}
              value={port}
              onChange={(e) => setPort(e.target.value)}
              inputMode="numeric"
              placeholder="9100"
              className={inputClass}
            />
          </Field>
          <div className="flex flex-wrap items-center gap-2 sm:col-span-3">
            <button type="submit" disabled={busy || !changed} className={primaryButton}>
              Save
            </button>
            <button
              type="button"
              disabled={busy || changed || !station.has_printer}
              onClick={() =>
                run(async () => {
                  await api.printTest(station.id);
                  return `Test page sent to ${station.name}. Check it came out.`;
                })
              }
              className={smallButton}
              title={station.has_printer ? undefined : "Give this station a printer address first"}
            >
              Print a test page
            </button>
            {!station.is_default && (
              <button
                type="button"
                disabled={busy}
                onClick={() =>
                  run(async () => {
                    await api.updateStation(station.id, { is_default: true });
                    await onChanged();
                  })
                }
                className={smallButton}
              >
                Make the default
              </button>
            )}
            {!station.is_default && (
              <ConfirmButton
                label="Remove"
                question={`Remove ${station.name}? Its categories go back to the default station.`}
                confirmLabel="Remove"
                onConfirm={() =>
                  run(async () => {
                    await api.removeStation(station.id);
                    await onChanged();
                  })
                }
              />
            )}
          </div>
        </form>
        {station.is_default && (
          <p className="mt-2 text-xs text-muted">
            The default station gets every category that isn&apos;t sent elsewhere. To remove it,
            make another station the default first.
          </p>
        )}
        {error && (
          <div className="mt-3">
            <ErrorNote>{error}</ErrorNote>
          </div>
        )}
        {note && (
          <div className="mt-3">
            <Success>{note}</Success>
          </div>
        )}
      </Card>
    </li>
  );
}

function AddStation({
  api,
  locationId,
  onAdded,
}: {
  api: StationsApi;
  locationId: string;
  onAdded: () => Promise<void>;
}) {
  const uid = useId();
  const [name, setName] = useState("");
  const [host, setHost] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) {
      setError("Give the station a name, like Grill or Bar.");
      return;
    }
    setBusy(true);
    try {
      await api.addStation(locationId, {
        name,
        printer_host: host.trim() === "" ? null : host.trim(),
      });
      setName("");
      setHost("");
      setError(null);
      await onAdded();
    } catch (err) {
      setError(errorDetail(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Add a station">
      <form onSubmit={submit} className="grid gap-3 sm:grid-cols-2">
        <Field label="Name" htmlFor={`${uid}-name`}>
          <input
            id={`${uid}-name`}
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Grill"
            maxLength={60}
            className={inputClass}
          />
        </Field>
        <Field label="Printer address (optional)" htmlFor={`${uid}-host`}>
          <input
            id={`${uid}-host`}
            value={host}
            onChange={(e) => setHost(e.target.value)}
            placeholder="192.168.1.50"
            className={inputClass}
          />
        </Field>
        <div className="sm:col-span-2">
          <button type="submit" disabled={busy} className={primaryButton}>
            Add station
          </button>
        </div>
      </form>
      {error && (
        <div className="mt-3">
          <ErrorNote>{error}</ErrorNote>
        </div>
      )}
    </Card>
  );
}

function Categories({
  api,
  locationId,
  data,
  onChanged,
  onError,
}: {
  api: StationsApi;
  locationId: string;
  data: StationsOverview;
  onChanged: (next: StationsOverview) => void;
  onError: (message: string | null) => void;
}) {
  const uid = useId();
  const defaultName = data.stations.find((s) => s.is_default)?.name ?? "the default station";

  async function assign(category: string, stationId: string) {
    try {
      onChanged(await api.assignCategory(locationId, category, stationId || null));
      onError(null);
    } catch (err) {
      onError(errorDetail(err));
    }
  }

  return (
    <Card title="Which station makes what">
      {data.categories.length === 0 ? (
        <p className="text-sm text-muted">
          Your menu has no categories yet. Give dishes a category on the Menu page, then choose
          their station here.
        </p>
      ) : (
        <ul className="divide-y divide-border">
          {data.categories.map((row, index) => (
            <li key={row.category} className="flex flex-wrap items-center justify-between gap-2 py-2">
              <label htmlFor={`${uid}-${index}`} className="font-medium">
                {row.category}
                {!row.on_menu && (
                  <span className="ml-2 text-xs font-normal text-muted">not on the menu now</span>
                )}
              </label>
              <select
                id={`${uid}-${index}`}
                value={row.station_id ?? DEFAULT_STATION}
                onChange={(e) => void assign(row.category, e.target.value)}
                className={`${inputClass} !w-auto min-w-40`}
              >
                <option value={DEFAULT_STATION}>Default ({defaultName})</option>
                {data.stations
                  .filter((s) => !s.is_default)
                  .map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name}
                    </option>
                  ))}
              </select>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
