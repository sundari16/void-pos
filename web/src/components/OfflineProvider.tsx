"use client";

// Offline working for the paired till: holds the offline layer (lib/offline/host.ts) for
// the staff pages, shows its banner, and hands the order screen the actions to go through.
// With the per-till switch off (the default) it renders the page as it always was: no
// banner, no store, and `actions` are the plain calls.
//
// Everything here that touches the browser (localStorage, IndexedDB, window events) runs in
// an effect or behind a guard, so server rendering and the first client render show the
// page without any of it.

import { usePathname } from "next/navigation";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from "react";
import { PLAIN_ACTIONS, type OfflineActions } from "@/lib/offline/actions";
import {
  bannerMain,
  cameBackOnline,
  heldTickets,
  refusedProblems,
  seemsOnline,
  strandedText,
  warnBeforeLeaving,
} from "@/lib/offline/banner";
import { browserIndexedDB, tabLock } from "@/lib/offline/browser";
import { OFF, OfflineHost, WAITING_KEY, type HostState } from "@/lib/offline/host";
import { syncApi } from "@/lib/offline/net";
import { OFFLINE_KEY } from "@/lib/offline/settings";
import type { OrderResponse, TillMenu } from "@/lib/types";
import { browserStore } from "@/lib/till";
import { REVOKED_NOTICE, useTill } from "./TillProvider";

const TOAST_MS = 8_000;

interface OfflineValue {
  state: HostState;
  /** What the order screen calls instead of the API directly. */
  actions: OfflineActions;
  /** Whether the server can be reached, as far as the till knows. */
  online: boolean;
  /** Flip the per-till switch; resolves to why it couldn't be, or null. */
  setEnabled: (on: boolean) => Promise<string | null>;
  /** Tell the cashier why a tap was refused (shown at the foot of the screen). */
  refuse: (message: string) => void;
  /** Hear about orders the till has just caught up with the server. */
  onOrders: (watcher: (orderIds: string[]) => void) => () => void;
}

const NOTHING: OfflineValue = {
  state: OFF,
  actions: PLAIN_ACTIONS,
  online: true,
  setEnabled: () => Promise.resolve(null),
  refuse: () => undefined,
  onOrders: () => () => undefined,
};

const OfflineContext = createContext<OfflineValue>(NOTHING);

export function useOffline(): OfflineValue {
  return useContext(OfflineContext);
}

/** For the order screen: keep the order it shows on the till (so it can be carried on with
 *  offline), and hand back a fresh copy once a sync has caught it up with the server,
 *  unless `unconfirmed()` says a command for it is still waiting for its answer. Does
 *  nothing while offline working is off. */
export function useOrderKept(
  order: OrderResponse | null,
  unconfirmed: () => boolean,
  onFresh: (fresh: OrderResponse) => void,
): void {
  const { actions, onOrders, state } = useOffline();
  const latest = useRef({ unconfirmed, onFresh });
  latest.current = { unconfirmed, onFresh };
  // `active`: also when offline working has just been switched on with the order on screen.
  const active = state.active;
  useEffect(() => {
    if (order && active) actions.remember(order);
  }, [order, actions, active]);
  const orderId = order?.id;
  useEffect(() => {
    if (!orderId) return;
    return onOrders((ids) => {
      if (!ids.includes(orderId) || latest.current.unconfirmed()) return;
      void actions.localOrder(orderId).then((fresh) => {
        if (fresh) latest.current.onFresh(fresh);
      });
    });
  }, [orderId, onOrders, actions]);
}

/** For the order screen: make the till ready to carry on without the server as soon as
 *  offline working is on (the switch has just been turned on, perhaps with the server
 *  already away, or the page opened with it on). It keeps the menu on screen, and loads the
 *  tables if the till has never seen them. Does nothing while offline working is off. */
export function useTillReady(menu: TillMenu | null, loadTables: () => Promise<unknown>): void {
  const { actions, state } = useOffline();
  const active = state.active;
  useEffect(() => {
    if (menu && active) actions.prepare(menu, loadTables);
  }, [menu, active, actions, loadTables]);
}

/** Run `then` each time the till, having worked offline, hears from the server again: the
 *  screen loads afresh what it loaded, or couldn't, while the server was away. Never runs
 *  while offline working is off. */
export function useBackOnline(then: () => void): void {
  const { state } = useOffline();
  const before = useRef(state);
  const latest = useRef(then);
  latest.current = then;
  useEffect(() => {
    const back = cameBackOnline(before.current, state);
    before.current = state;
    if (back) latest.current();
  }, [state]);
}

const serverState = () => OFF;

/** The staff till's pages; the back office and the customer storefront are not the till. */
function isTillPage(pathname: string | null): boolean {
  return !["/admin", "/order", "/unsubscribe"].some((p) => pathname?.startsWith(p));
}

export function OfflineProvider({ children }: { children: ReactNode }) {
  const { till, ready, seqAfter, orderNumberAfter, unpair, catchUp } = useTill();
  const tillPage = isTillPage(usePathname());

  // The host reads the latest till and counters through this, without being rebuilt.
  const latest = useRef({ till, seqAfter, orderNumberAfter, unpair, catchUp });
  latest.current = { till, seqAfter, orderNumberAfter, unpair, catchUp };

  const [host] = useState(
    () =>
      new OfflineHost({
        storage: browserStore,
        indexedDB: browserIndexedDB,
        api: syncApi,
        till: () => {
          const t = latest.current.till;
          return t
            ? {
                token: t.token,
                deviceId: t.deviceId,
                deviceName: t.deviceName,
                locationId: t.locationId,
                timezone: t.timezone,
              }
            : null;
        },
        seqAfter: (lastSeq) => latest.current.seqAfter(lastSeq),
        orderNumberAfter: (next) => latest.current.orderNumberAfter(next),
        onUnauthorized: () => latest.current.unpair(REVOKED_NOTICE),
        catchUp: (lastSeq, lastOrderNumber) =>
          latest.current.catchUp(lastSeq, lastOrderNumber + 1),
        lock: tabLock,
      }),
  );
  const state = useSyncExternalStore(host.subscribe, host.state, serverState);

  // Match the layer to the switch and the paired till, and keep it in step with the world:
  // another tab flipping the switch, the tablet's network returning, the page shown again.
  const deviceId = till?.deviceId;
  useEffect(() => {
    if (!ready) return;
    if (!tillPage) {
      host.pause();
      return;
    }
    host.refresh();
    const onStorage = (e: StorageEvent) => {
      if (e.key === null || e.key === OFFLINE_KEY || e.key === WAITING_KEY) host.refresh();
    };
    const nudge = () => host.layer()?.wake();
    const shown = () => {
      if (document.visibilityState === "visible") nudge();
    };
    window.addEventListener("storage", onStorage);
    window.addEventListener("online", nudge);
    document.addEventListener("visibilitychange", shown);
    return () => {
      window.removeEventListener("storage", onStorage);
      window.removeEventListener("online", nudge);
      document.removeEventListener("visibilitychange", shown);
    };
  }, [host, ready, deviceId, tillPage]);
  useEffect(() => () => host.pause(), [host]);

  // While the server is away the page may not be able to load again: ask before leaving.
  const warn = warnBeforeLeaving(state);
  useEffect(() => {
    if (!warn) return;
    const ask = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", ask);
    return () => window.removeEventListener("beforeunload", ask);
  }, [warn]);

  const [toast, setToast] = useState<string | null>(null);
  useEffect(() => {
    if (!toast) return;
    const timer = setTimeout(() => setToast(null), TOAST_MS);
    return () => clearTimeout(timer);
  }, [toast]);
  const refuse = useCallback((message: string) => setToast(message), []);

  const value = useMemo<OfflineValue>(
    () => ({
      state,
      actions: host.actions,
      online: seemsOnline(state),
      setEnabled: (on) => host.setEnabled(on),
      refuse,
      onOrders: host.onOrders,
    }),
    [host, state, refuse],
  );

  return (
    <OfflineContext.Provider value={value}>
      {tillPage && <OfflineBanner host={host} state={state} />}
      {children}
      {toast && (
        <div className="pointer-events-none fixed inset-x-0 bottom-4 z-50 flex justify-center px-4">
          <button
            role="alert"
            onClick={() => setToast(null)}
            className="pointer-events-auto max-w-xl rounded-xl bg-foreground px-4 py-3 text-left text-sm font-medium text-background shadow-xl"
          >
            {toast}
          </button>
        </div>
      )}
    </OfflineContext.Provider>
  );
}

const BOX = "mb-4 rounded-xl border p-3 text-sm";
const AMBER =
  "border-amber-400 bg-amber-50 text-amber-900 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-200";
const SKY =
  "border-sky-400 bg-sky-50 text-sky-900 dark:border-sky-800 dark:bg-sky-950/40 dark:text-sky-200";
const RED =
  "border-red-300 bg-red-50 text-red-800 dark:border-red-900 dark:bg-red-950/40 dark:text-red-300";
const SMALL_BUTTON =
  "shrink-0 rounded-lg border border-current px-3 py-1.5 text-sm font-semibold disabled:opacity-50";

/** What the till has to say about working offline: nothing at all while offline working is
 *  off or the till is online with nothing waiting. */
function OfflineBanner({ host, state }: { host: OfflineHost; state: HostState }) {
  const [busy, setBusy] = useState(false);
  const status = state.status;
  const main = status ? bannerMain(status) : null;
  const refusedOnes = status ? refusedProblems(status) : [];
  const held = status ? heldTickets(status) : [];
  const notices = status?.notices ?? [];

  if (!main && !state.problem && state.stranded.length === 0 && refusedOnes.length === 0 && notices.length === 0) {
    return null;
  }

  async function syncNow() {
    setBusy(true);
    try {
      await host.layer()?.syncNow();
    } finally {
      setBusy(false);
    }
  }

  return (
    <div aria-live="polite">
      {state.problem && (
        <p role="alert" className={`${BOX} ${RED}`}>
          {state.problem}
        </p>
      )}
      {state.stranded.map((s) => (
        <p key={s.deviceName} role="alert" className={`${BOX} ${RED}`}>
          {strandedText(s)}
        </p>
      ))}
      {main && (
        <div role="status" className={`${BOX} ${main.tone === "offline" ? AMBER : SKY}`}>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p>
              <span className="font-semibold">{main.headline}</span> {main.detail}
            </p>
            <button
              onClick={() => void syncNow()}
              disabled={busy || status?.syncing}
              className={SMALL_BUTTON}
            >
              {busy && main.tone === "offline" ? "Trying…" : main.button}
            </button>
          </div>
          {held.length > 0 && (
            <ul className="mt-2 space-y-1.5">
              {held.map((h) => (
                <li key={h.eventId} className="flex flex-wrap items-center justify-between gap-3">
                  <span>{h.text} It will be tried again.</span>
                  <button onClick={() => void host.layer()?.discard(h.eventId)} className={SMALL_BUTTON}>
                    Stop trying
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      {refusedOnes.length > 0 && (
        <div role="alert" className={`${BOX} ${RED}`}>
          <p className="font-semibold">
            The server refused {refusedOnes.length === 1 ? "an action" : `${refusedOnes.length} actions`}{" "}
            saved on this till while it was offline.
          </p>
          <p>
            Write down what {refusedOnes.length === 1 ? "it was" : "they were"}, put{" "}
            {refusedOnes.length === 1 ? "it" : "them"} right on the order, then remove{" "}
            {refusedOnes.length === 1 ? "it" : "them"} from this list.
          </p>
          <ul className="mt-2 space-y-1.5">
            {refusedOnes.map((r) => (
              <li key={r.eventId} className="flex flex-wrap items-center justify-between gap-3">
                <span>{r.text}</span>
                <button onClick={() => void host.layer()?.discard(r.eventId)} className={SMALL_BUTTON}>
                  Remove
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
      {notices.length > 0 && (
        <div className={`${BOX} border-border bg-surface`}>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <ul className="space-y-1">
              {notices.map((n, i) => (
                <li
                  key={i}
                  className={n.kind === "info" ? "text-muted" : "font-medium text-red-700 dark:text-red-300"}
                >
                  {n.text}
                </li>
              ))}
            </ul>
            <button onClick={() => host.layer()?.dismissNotices()} className={SMALL_BUTTON}>
              Clear
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
