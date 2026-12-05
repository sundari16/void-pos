"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "@/lib/api";
import { friendlyError, runCommand, type Pending } from "@/lib/commands";
import {
  destination,
  newTickets,
  sourceLabel,
  urgency,
  waitMinutes,
  type Urgency,
} from "@/lib/kitchen";
import {
  ALL_STATIONS,
  createStationsApi,
  saveStation,
  savedStation,
  type Station,
} from "@/lib/stations";
import type { CommandIn, KitchenTicket } from "@/lib/types";
import { PairTill } from "@/components/PairTill";
import { REVOKED_NOTICE, useTill } from "@/components/TillProvider";

const POLL_MS = 5000;
const stationsApi = (token: string) => createStationsApi(token);

const BORDER: Record<Urgency, string> = {
  fresh: "border-border",
  due: "border-amber-400",
  late: "border-red-500",
};

const WAIT: Record<Urgency, string> = {
  fresh: "text-muted",
  due: "text-amber-600 dark:text-amber-400",
  late: "text-red-600 dark:text-red-400",
};

/** Two short tones for a new ticket. */
function ring(audio: AudioContext) {
  for (const offset of [0, 0.25]) {
    const tone = audio.createOscillator();
    const gain = audio.createGain();
    tone.frequency.value = 880;
    gain.gain.value = 0.2;
    tone.connect(gain).connect(audio.destination);
    tone.start(audio.currentTime + offset);
    tone.stop(audio.currentTime + offset + 0.15);
  }
}

/** The kitchen screen: every order the kitchen has been sent and hasn't finished, the
 *  longest-waiting first. Open it on any screen in the kitchen, paired like a till. */
export default function KitchenPage() {
  const { till, ready, command, seqAfter, unpair } = useTill();
  const [tickets, setTickets] = useState<KitchenTicket[] | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<ReadonlySet<string>>(new Set());
  const [soundOn, setSoundOn] = useState(false);
  // With several kitchen stations this screen can show just one station's lines; the pick
  // is remembered on this device. Null until it has been read.
  const [stations, setStations] = useState<Station[]>([]);
  const [choice, setChoice] = useState<string | null>(null);
  // Browsers only allow sound after a tap, so the context is made by the sound button.
  const audio = useRef<AudioContext | null>(null);
  const onScreen = useRef<Set<string> | null>(null); // null until the first look
  const pending = useRef(new Map<string, Pending<CommandIn>>());

  const token = till?.token;
  const locationId = till?.locationId;

  const station = choice !== null && choice !== ALL_STATIONS ? choice : null;

  const load = useCallback(async () => {
    if (!token || !locationId || choice === null) return;
    try {
      const next = station
        ? await stationsApi(token).stationKitchen(locationId, station)
        : await api.kitchen(token, locationId);
      if (onScreen.current && audio.current && newTickets(onScreen.current, next).length > 0) {
        ring(audio.current);
      }
      onScreen.current = new Set(next.map((ticket) => ticket.order_id));
      setTickets(next);
      setNow(Date.now());
      setError(null);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) unpair(REVOKED_NOTICE);
      else setError(friendlyError(err));
    }
  }, [token, locationId, choice, station, unpair]);

  // Which stations there are, and the one this device picked last. A venue without
  // stations gets no picker, and the screen is as it always was.
  useEffect(() => {
    if (!token || !locationId) return;
    let live = true;
    stationsApi(token)
      .screenStations(locationId)
      .then((list) => {
        if (!live) return;
        setStations(list);
        setChoice(savedStation(window.localStorage, locationId, list));
      })
      .catch(() => {
        if (live) setChoice(ALL_STATIONS);
      });
    return () => {
      live = false;
    };
  }, [token, locationId]);

  function pick(next: string) {
    if (!locationId) return;
    saveStation(window.localStorage, locationId, next);
    onScreen.current = null; // a different list isn't "new tickets"
    setTickets(null);
    setChoice(next);
  }

  useEffect(() => {
    load();
    const timer = setInterval(load, POLL_MS);
    return () => clearInterval(timer);
  }, [load]);

  async function done(orderId: string) {
    if (!till) return;
    const slotKey = `${station ?? ""}|${orderId}`; // a retry must hit the same endpoint
    let slot = pending.current.get(slotKey);
    if (!slot) {
      slot = { current: null };
      pending.current.set(slotKey, slot);
    }
    setBusy((ids) => new Set(ids).add(orderId));
    try {
      await runCommand({
        pending: slot,
        build: command,
        send: (body) =>
          station
            ? stationsApi(till.token).stationReady(orderId, station, body)
            : api.markReady(till.token, orderId, body),
        seqAfter,
        onUnauthorized: () => unpair(REVOKED_NOTICE),
      });
      pending.current.delete(slotKey);
      onScreen.current?.delete(orderId); // more items for it later ring again
      setTickets((current) => current?.filter((t) => t.order_id !== orderId) ?? null);
      setError(null);
    } catch (err) {
      setError(friendlyError(err));
    } finally {
      setBusy((ids) => {
        const next = new Set(ids);
        next.delete(orderId);
        return next;
      });
    }
  }

  function toggleSound() {
    if (audio.current) {
      void audio.current.close();
      audio.current = null;
      setSoundOn(false);
      return;
    }
    audio.current = new AudioContext();
    ring(audio.current); // what a new ticket will sound like
    setSoundOn(true);
  }

  if (!ready) return <p className="text-sm text-muted">Loading…</p>;
  if (!till) return <PairTill />;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-semibold">
          Kitchen
          {tickets && (
            <span className="ml-2 text-base font-normal text-muted">
              {tickets.length} waiting
            </span>
          )}
        </h1>
        <button
          onClick={toggleSound}
          className="rounded-md border border-border px-3 py-1.5 text-sm font-medium hover:bg-surface"
        >
          {soundOn ? "Sound on" : "Turn sound on"}
        </button>
      </div>

      {stations.length > 0 && (
        <div role="group" aria-label="Station" className="flex flex-wrap gap-2">
          {[{ id: ALL_STATIONS, name: "All" }, ...stations].map((s) => (
            <button
              key={s.id}
              onClick={() => pick(s.id)}
              aria-pressed={(choice ?? ALL_STATIONS) === s.id}
              className={`rounded-md border px-4 py-2 text-sm font-medium ${
                (choice ?? ALL_STATIONS) === s.id
                  ? "border-accent bg-accent text-white"
                  : "border-border hover:bg-surface"
              }`}
            >
              {s.name}
            </button>
          ))}
        </div>
      )}

      {error && (
        <p className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-700 dark:border-red-900 dark:bg-red-950/40 dark:text-red-300">
          {error}
        </p>
      )}

      {tickets === null && !error && <p className="text-sm text-muted">Loading…</p>}

      {tickets?.length === 0 && (
        <p className="rounded-2xl border border-border bg-surface p-6 text-center text-muted">
          Nothing waiting. Orders appear here when a till sends them to the kitchen.
        </p>
      )}

      {tickets && tickets.length > 0 && (
        <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {tickets.map((ticket) => (
            <Ticket
              key={ticket.order_id}
              ticket={ticket}
              now={now}
              busy={busy.has(ticket.order_id)}
              onDone={() => done(ticket.order_id)}
            />
          ))}
        </ul>
      )}
    </div>
  );
}

function Ticket({
  ticket,
  now,
  busy,
  onDone,
}: {
  ticket: KitchenTicket;
  now: number;
  busy: boolean;
  onDone: () => void;
}) {
  const minutes = waitMinutes(ticket.sent_at, now);
  const level = urgency(minutes);
  const source = ticket.delivery_app?.label ?? sourceLabel(ticket.channel);

  return (
    <li className={`flex flex-col rounded-2xl border-2 bg-surface p-4 ${BORDER[level]}`}>
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="text-2xl font-semibold tabular-nums">#{ticket.order_number}</div>
          <div className="font-medium">{destination(ticket)}</div>
        </div>
        <div className="text-right">
          <div className={`text-lg font-semibold tabular-nums ${WAIT[level]}`}>{minutes} min</div>
          <div className="mt-1 flex flex-wrap justify-end gap-1">
            {ticket.added && <Tag>Added</Tag>}
            {source && <Tag>{source}</Tag>}
          </div>
        </div>
      </div>

      <ul className="my-3 flex-1 space-y-2 border-y border-border py-3">
        {ticket.lines.map((line) => {
          const where = [
            line.seat_number !== null ? `Seat ${line.seat_number}` : null,
            line.course_number !== null ? `Course ${line.course_number}` : null,
          ].filter(Boolean);
          return (
            <li key={line.id}>
              <div className="flex gap-2 text-lg font-medium leading-snug">
                <span className="tabular-nums">{line.quantity}×</span>
                <span>{line.name}</span>
              </div>
              {where.length > 0 && (
                <div className="pl-7 text-sm text-muted">{where.join(" · ")}</div>
              )}
              {line.modifiers.map((modifier, index) => (
                <div key={index} className={`${modifier.depth === 2 ? "pl-12" : "pl-7"} text-muted`}>
                  {modifier.quantity > 1 ? `${modifier.quantity}× ` : ""}
                  {modifier.name}
                </div>
              ))}
            </li>
          );
        })}
      </ul>

      {ticket.customer_note && (
        <p className="mb-3 rounded-md bg-amber-50 p-2 text-sm text-amber-900 dark:bg-amber-950/40 dark:text-amber-200">
          {ticket.customer_note}
        </p>
      )}

      <button
        onClick={onDone}
        disabled={busy}
        className="w-full rounded-xl bg-accent px-4 py-3 text-lg font-semibold text-white disabled:opacity-40"
      >
        {busy ? "Marking…" : "Done"}
      </button>
    </li>
  );
}

function Tag({ children }: { children: React.ReactNode }) {
  return (
    <span className="rounded-md bg-background px-2 py-0.5 text-xs font-semibold uppercase tracking-wide">
      {children}
    </span>
  );
}
