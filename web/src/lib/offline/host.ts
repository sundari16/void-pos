// Where the web till's offline layer lives in the page: it reads the per-till switch, opens
// the device store for the paired till, runs the layer while both say so, and tells the
// screens what to show. No React here, so all of it is unit tested; OfflineProvider.tsx only
// subscribes to it.
//
// With the switch off (the default) there is no layer: `actions` sends every call straight
// through, nothing is opened and nothing is stored. Nothing in this file touches `window`,
// `localStorage` or `indexedDB` until it is asked to from the browser (the provider hands
// them in as functions that answer null / undefined on the server).

import type { KeyValueStore } from "../till";
import { offlineActions, type Gate, type OfflineActions } from "./actions";
import { deleteIdbStore, openIdbStore, type IdbStore } from "./idbStore";
import { OfflineTill, type OfflineDeps, type OfflineStatus } from "./offlineTill";
import { offlineEnabled, setOfflineEnabled } from "./settings";
import type { SyncApi, SyncTill } from "./sync";

/** Which tills have saved actions in this browser that haven't been sent (device id -> the
 *  till's name and how many). Kept beside the switch so the till can warn about them even
 *  when their store isn't open: after an unpair, or with the switch off. */
export const WAITING_KEY = "voidpos:offline-waiting:v1";

export const CANT_SAVE_HERE =
  "This browser won't let the till save work on this device (private browsing, or storage " +
  "is blocked), so it can't keep working without the server. Use a normal browser window.";

export interface PairedTill extends SyncTill {
  deviceName: string;
}

export interface HostDeps {
  /** The browser's localStorage; null on the server or when storage is blocked. */
  storage: () => KeyValueStore | null;
  /** The browser's indexedDB; undefined on the server or when there is none. */
  indexedDB: () => IDBFactory | undefined;
  api: SyncApi;
  /** The paired till right now; null when unpaired. */
  till: () => PairedTill | null;
  seqAfter: OfflineDeps["seqAfter"];
  orderNumberAfter: OfflineDeps["orderNumberAfter"];
  onUnauthorized: OfflineDeps["onUnauthorized"];
  catchUp: OfflineDeps["catchUp"];
  /** A cross-tab lock for one till's syncs, where the browser has one. */
  lock?: (deviceId: string) => OfflineDeps["lock"];
}

/** Saved actions nobody is sending: another till's, or this till's with the switch off. */
export interface Stranded {
  deviceName: string;
  count: number;
  /** They belong to the till this browser is paired as now. */
  thisTill: boolean;
}

export interface HostState {
  /** The switch, as saved on this device. */
  enabled: boolean;
  /** The layer is running for the paired till. */
  active: boolean;
  /** Switched on, but it can't be used in this browser: why. */
  problem: string | null;
  /** The layer's status while it runs. */
  status: OfflineStatus | null;
  stranded: Stranded[];
}

export const OFF: HostState = {
  enabled: false,
  active: false,
  problem: null,
  status: null,
  stranded: [],
};

interface Running {
  deviceId: string;
  deviceName: string;
  till: OfflineTill;
  store: IdbStore;
  unsubscribe: () => void;
}

type WaitingMap = Record<string, { name: string; count: number }>;

export class OfflineHost {
  readonly actions: OfflineActions;
  private current: HostState = OFF;
  private readonly listeners = new Set<() => void>();
  private readonly orderWatchers = new Set<(orderIds: string[]) => void>();
  private running: Running | null = null;
  private opening: { deviceId: string; promise: Promise<OfflineTill | null> } | null = null;
  /** The till whose store wouldn't open: don't keep trying it on every action. */
  private unusable: string | null = null;
  /** The page that holds this host isn't showing (see pause). */
  private paused = false;

  constructor(private readonly deps: HostDeps) {
    const gate: Gate = { peek: () => this.peek(), ready: () => this.ready() };
    this.actions = offlineActions(gate);
  }

  // ---- what the screens read ---------------------------------------------------------

  state = (): HostState => this.current;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  /** Hear about orders a sync caught up with the server (whichever layer is running). */
  onOrders = (watcher: (orderIds: string[]) => void): (() => void) => {
    this.orderWatchers.add(watcher);
    return () => {
      this.orderWatchers.delete(watcher);
    };
  };

  /** The running layer, for the banner's buttons. */
  layer(): OfflineTill | null {
    return this.running?.till ?? null;
  }

  private enabled(): boolean {
    return !this.paused && offlineEnabled(this.deps.storage());
  }

  /** The till the layer should be running for: paired, and switched on. */
  private wanted(): PairedTill | null {
    return this.enabled() ? this.deps.till() : null;
  }

  private publish(): void {
    const till = this.deps.till();
    const status = this.running?.till.status() ?? null;
    if (this.running && status) {
      this.noteWaiting(this.running.deviceId, this.running.deviceName, status.entries.length);
    }
    const stranded: Stranded[] = [];
    for (const [deviceId, { name, count }] of Object.entries(this.waitingMap())) {
      if (count > 0 && deviceId !== this.running?.deviceId) {
        stranded.push({ deviceName: name, count, thisTill: deviceId === till?.deviceId });
      }
    }
    const enabled = this.enabled();
    const next: HostState = {
      enabled,
      active: this.running !== null,
      problem: enabled && till && this.unusable === till.deviceId ? CANT_SAVE_HERE : null,
      status,
      stranded,
    };
    if (sameState(this.current, next)) return;
    this.current = next;
    for (const listener of this.listeners) listener();
  }

  // ---- the record of saved actions, readable without opening a store ------------------

  private waitingMap(): WaitingMap {
    try {
      const raw = this.deps.storage()?.getItem(WAITING_KEY);
      const parsed: unknown = raw ? JSON.parse(raw) : null;
      return typeof parsed === "object" && parsed !== null ? (parsed as WaitingMap) : {};
    } catch {
      return {};
    }
  }

  private noteWaiting(deviceId: string, name: string, count: number): void {
    const storage = this.deps.storage();
    if (!storage) return;
    const map = this.waitingMap();
    if ((map[deviceId]?.count ?? 0) === count) return;
    if (count > 0) map[deviceId] = { name, count };
    else delete map[deviceId];
    try {
      if (Object.keys(map).length) storage.setItem(WAITING_KEY, JSON.stringify(map));
      else storage.removeItem(WAITING_KEY);
    } catch {
      // storage full or blocked: the warning is a convenience, the store is what matters
    }
  }

  // ---- the gate the actions go through ------------------------------------------------

  /** The layer for the paired till; null when offline working is off or can't be used
   *  here; undefined while its store is being opened. */
  private peek(): OfflineTill | null | undefined {
    const want = this.wanted();
    if (!want) return null;
    if (this.running?.deviceId === want.deviceId) return this.running.till;
    if (this.unusable === want.deviceId) return null;
    return undefined;
  }

  private ready(): Promise<OfflineTill | null> {
    const now = this.peek();
    if (now !== undefined) return Promise.resolve(now);
    const want = this.wanted();
    return want ? this.open(want) : Promise.resolve(null);
  }

  // ---- lifecycle ----------------------------------------------------------------------

  /** Match the layer to the switch and the paired till: call when either may have changed
   *  (the page loaded, the till was paired or unpaired, another tab flipped the switch). */
  refresh(): void {
    this.paused = false;
    const want = this.wanted();
    if (this.running && this.running.deviceId !== want?.deviceId) this.close();
    if (want && !this.running && this.unusable !== want.deviceId) void this.open(want);
    this.publish();
  }

  private open(want: PairedTill): Promise<OfflineTill | null> {
    if (this.opening?.deviceId === want.deviceId) return this.opening.promise;
    const promise = this.start(want).catch(() => null);
    this.opening = { deviceId: want.deviceId, promise };
    void promise.then(() => {
      if (this.opening?.promise === promise) this.opening = null;
      this.publish();
    });
    return promise;
  }

  private async start(want: PairedTill): Promise<OfflineTill | null> {
    if (this.running) this.close(); // another till's
    let store: IdbStore;
    try {
      store = await openIdbStore(want.deviceId, this.deps.indexedDB());
    } catch {
      this.unusable = want.deviceId;
      return null;
    }
    const till = new OfflineTill({
      store,
      api: this.deps.api,
      // Only ever this till's: a different pairing has its own store and its own layer.
      till: () => {
        const now = this.deps.till();
        return now && now.deviceId === want.deviceId ? now : null;
      },
      seqAfter: this.deps.seqAfter,
      orderNumberAfter: this.deps.orderNumberAfter,
      onUnauthorized: this.deps.onUnauthorized,
      catchUp: this.deps.catchUp,
      lock: this.deps.lock?.(want.deviceId),
    });
    try {
      await till.start();
    } catch {
      store.close();
      this.unusable = want.deviceId;
      return null;
    }
    // Switched off, unpaired or paired as another till while the store was opening.
    if (this.wanted()?.deviceId !== want.deviceId || this.running) {
      till.stop();
      store.close();
      return this.running?.deviceId === want.deviceId ? this.running.till : null;
    }
    this.running = {
      deviceId: want.deviceId,
      deviceName: want.deviceName,
      till,
      store,
      unsubscribe: both(
        till.subscribe(() => this.publish()),
        till.onOrders((ids) => {
          for (const watcher of this.orderWatchers) watcher(ids);
        }),
      ),
    };
    till.startLoop();
    return till;
  }

  private close(): void {
    const running = this.running;
    if (!running) return;
    this.running = null;
    running.unsubscribe();
    running.till.stop();
    running.store.close();
  }

  /** Flip the switch. Resolves to null when done, or to why it can't be done: turning it on
   *  needs a browser that lets the till save to the device; turning it off needs nothing
   *  left waiting (it would be stranded on this device). */
  async setEnabled(on: boolean): Promise<string | null> {
    const storage = this.deps.storage();
    if (!storage) return CANT_SAVE_HERE;
    if (on) {
      const till = this.deps.till();
      this.unusable = null;
      try {
        setOfflineEnabled(storage, true);
      } catch {
        return CANT_SAVE_HERE;
      }
      if (till && (await this.open(till)) === null && this.unusable === till.deviceId) {
        setOfflineEnabled(storage, false);
        this.unusable = null;
        this.publish();
        return CANT_SAVE_HERE;
      }
      this.publish();
      return null;
    }
    const running = this.running;
    if (running) {
      // Ask the store, not the last status: an action may have been saved a moment ago.
      const left = await running.store.entries().catch(() => null);
      if (left === null) return "The till couldn't check what is saved on this device. Try again.";
      const unsent = left.filter((e) => e.status === "pending").length;
      if (unsent > 0) {
        return `${count(unsent)} saved on this till ${unsent === 1 ? "hasn't" : "haven't"} been sent to the server yet. Turn this off once ${unsent === 1 ? "it has" : "they have"} gone.`;
      }
      if (left.length > 0) {
        return `The server refused ${count(left.length)} saved on this till. Look at ${left.length === 1 ? "it" : "them"} in the banner and remove ${left.length === 1 ? "it" : "them"} first.`;
      }
    }
    setOfflineEnabled(storage, false);
    this.unusable = null;
    if (running) {
      this.close();
      this.noteWaiting(running.deviceId, running.deviceName, 0);
      // Nothing is waiting, so nothing needs keeping: leave no copy of the menu or orders.
      void deleteIdbStore(running.deviceId, this.deps.indexedDB()).catch(() => undefined);
    }
    this.publish();
    return null;
  }

  /** The page that holds this host went away: stop the loop and let go of the store. What
   *  is saved stays saved; `refresh` picks it up again. */
  pause(): void {
    this.paused = true;
    this.close();
    this.publish();
  }
}

function both(a: () => void, b: () => void): () => void {
  return () => {
    a();
    b();
  };
}

/** "1 action", "3 actions". */
export function count(n: number): string {
  return `${n} action${n === 1 ? "" : "s"}`;
}

function sameState(a: HostState, b: HostState): boolean {
  return (
    a.enabled === b.enabled &&
    a.active === b.active &&
    a.problem === b.problem &&
    a.status === b.status &&
    a.stranded.length === b.stranded.length &&
    a.stranded.every((s, i) => {
      const t = b.stranded[i];
      return s.deviceName === t.deviceName && s.count === t.count && s.thisTill === t.thisTill;
    })
  );
}
