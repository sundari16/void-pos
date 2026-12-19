// The web till's offline layer, for one paired till with offline working switched on.
//
// It sits between the order screen and the server. While the server answers, every action
// goes to it through the same route as before. When an action can't reach the server
// (reach.ts says what that means), the till goes offline: an action the till may take on its
// own (plans.ts) is saved on the device with the ids it already minted, and the order is
// shown as the server will have it; anything else is refused with a plain reason.
// A loop keeps trying the server; once it answers, what was saved is pushed in the order it
// happened (placements first, kitchen sends through their own route so the ticket prints),
// each order is refreshed from the server, and the till is online again. Everything pushed
// carries its own id, so pushing it twice changes nothing.
//
// The queueing, projection and replay are the mobile till's engine (sync.ts and friends,
// generated from mobile/src/offline); this file is only how the web till drives it.

import { ApiError } from "../api";
import { runCommand, type RunOptions } from "../commands";
import type {
  CommandIn,
  DiningTable,
  OrderResponse,
  OrderSummary,
  TableStatus,
  TillMenu,
} from "../types";
import { businessDate, seedOccurred, type TillIdentity } from "./events";
import { localTables, mergeOpenOrders, tablesOnly } from "./openOrders";
import type { Plan, Recorder } from "./plans";
import { summaryOf } from "./projection";
import { isUnreachable } from "./reach";
import { entryOrderId, type OutboxEntry, type TillStore } from "./store";
import { queuedCounters, TillSync, type Notice, type SyncApi, type SyncTill } from "./sync";

export const ONLINE_EVERY_MS = 20_000;
export const OFFLINE_EVERY_MS = 8_000;
const MAX_NOTICES = 20;
const MENU_KEY = "menu";
const TABLES_KEY = "tables";

export const SYNC_PENDING =
  "This order has changes saved on this till that haven't reached the server yet. Try again in a moment.";
export const NOT_SAVED_HERE =
  "This till doesn't have that order saved. Open it once the till is back online.";
export const NOT_SAVED =
  "The server can't be reached and this till couldn't save the action on this device, so it " +
  "has NOT been taken. Tap again to retry.";
export const NO_FLOOR =
  "The tables can't be shown while the till is offline: this till hasn't seen them yet. " +
  "Type the table on the order instead.";
export const NO_MENU =
  "This till hasn't saved the menu yet. It will show as soon as the server is back.";

/** An action refused because the till is offline (or the order's saved changes haven't
 *  reached the server yet): not an error of the server's, and nothing was sent. */
export function refusedOffline(message: string): ApiError {
  return new ApiError(0, "needs_server", message);
}

export interface OfflineDeps {
  store: TillStore;
  api: SyncApi;
  till: () => SyncTill | null;
  /** Carry the till's seq on past the server's last one; returns a fresh seq. */
  seqAfter: (lastSeq: number) => number;
  /** Carry the till's order numbers on from the server's next free one; returns one. */
  orderNumberAfter: (next: number) => number;
  onUnauthorized: () => void;
  /** Move the till's counters past what is already saved to send (never back). */
  catchUp: (lastSeq: number, lastOrderNumber: number) => void;
  /** Run a sync while no other tab of this till is running one; null when another is (two
   *  tabs share the saved actions, and sending them from both at once helps nobody). */
  lock?: <T>(task: () => Promise<T>) => Promise<T | null>;
}

export interface OfflineStatus {
  /** The server answered the last time the till tried it (true until it's tried). */
  online: boolean;
  /** The server has answered at least once since this page opened: until then `online` is
   *  only an assumption, and the banner mustn't claim the till is "back online". */
  answered: boolean;
  syncing: boolean;
  /** Everything saved on the till: waiting to be sent, or refused by the server. */
  entries: OutboxEntry[];
  /** What the last syncs had to say (a ticket printed, a change lost to another till). */
  notices: Notice[];
  /** Order id -> order number, for the saved actions that have a problem to show. */
  orderNumbers: Record<string, number>;
}

export function waiting(status: OfflineStatus): OutboxEntry[] {
  return status.entries.filter((e) => e.status === "pending");
}

export function refused(status: OfflineStatus): OutboxEntry[] {
  return status.entries.filter((e) => e.status === "failed");
}

export class OfflineTill {
  readonly sync: TillSync;
  private readonly api: SyncApi;
  private current: OfflineStatus = {
    online: true,
    answered: false,
    syncing: false,
    entries: [],
    notices: [],
    orderNumbers: {},
  };
  private readonly watchers = new Set<() => void>();
  private readonly orderWatchers = new Set<(orderIds: string[]) => void>();
  private running: Promise<boolean> | null = null;
  /** Orders the sync now running is sending changes for and refreshing from the server. */
  private readonly settling = new Set<string>();
  /** An action was saved while a sync was running, which may not have seen it. */
  private missed = false;
  /** The menu last kept on the till, to not write the very same one again. */
  private lastMenu: TillMenu | null = null;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private looping = false;
  private stopped = false;

  constructor(private readonly deps: OfflineDeps) {
    this.api = this.watched(deps.api);
    this.sync = new TillSync({
      store: deps.store,
      api: this.api,
      till: deps.till,
      seqAfter: deps.seqAfter,
      orderNumberAfter: deps.orderNumberAfter,
      onUnauthorized: deps.onUnauthorized,
      today: () => businessDate(deps.till()?.timezone ?? "Australia/Brisbane"),
    });
  }

  // ---- state -------------------------------------------------------------------------

  status(): OfflineStatus {
    return this.current;
  }

  /** Hear about any change of status. */
  subscribe(watcher: () => void): () => void {
    this.watchers.add(watcher);
    return () => {
      this.watchers.delete(watcher);
    };
  }

  /** Hear about orders a sync caught up with the server. */
  onOrders(watcher: (orderIds: string[]) => void): () => void {
    this.orderWatchers.add(watcher);
    return () => {
      this.orderWatchers.delete(watcher);
    };
  }

  private set(patch: Partial<OfflineStatus>): void {
    this.current = { ...this.current, ...patch };
    for (const watcher of this.watchers) watcher();
  }

  private async refresh(): Promise<void> {
    const next = await this.deps.store.entries();
    if (sameEntries(this.current.entries, next)) return;
    this.set({ entries: next, orderNumbers: await this.numbersFor(next) });
  }

  /** The order numbers of the saved actions the banner has something to say about: the
   *  ones the server refused, or answered with a problem (a printer that is off). */
  private async numbersFor(entries: OutboxEntry[]): Promise<Record<string, number>> {
    const numbers: Record<string, number> = {};
    for (const entry of entries) {
      const id = entryOrderId(entry);
      if (!id || id in numbers || (entry.status === "pending" && entry.error === null)) continue;
      const order = await this.deps.store.order(id).catch(() => null);
      if (order) numbers[id] = order.order_number;
    }
    return numbers;
  }

  /** The server answered (even to refuse): the till is online. */
  private heard(): void {
    if (this.current.online && this.current.answered) return;
    const wasOffline = !this.current.online;
    this.set({ online: true, answered: true });
    if (wasOffline) this.wake(); // send what was saved now, not at the next tick
  }

  /** A request couldn't reach the server: work offline and keep trying it. */
  private lost(): void {
    if (!this.current.online) return;
    this.set({ online: false });
    this.schedule(OFFLINE_EVERY_MS);
  }

  private note(err: unknown): void {
    if (isUnreachable(err)) this.lost();
    else if (err instanceof ApiError && err.status !== 0) this.heard();
  }

  /** The engine's calls, each one also telling the till whether the server is there. */
  private watched(api: SyncApi): SyncApi {
    const watch =
      <A extends unknown[], R>(call: (...args: A) => Promise<R>) =>
      async (...args: A): Promise<R> => {
        try {
          const answer = await call(...args);
          this.heard();
          return answer;
        } catch (err) {
          this.note(err);
          throw err;
        }
      };
    return {
      syncPush: watch((token, events) => api.syncPush(token, events)),
      syncPull: watch((token, cursor, limit) => api.syncPull(token, cursor, limit)),
      sendToKitchen: watch((token, orderId, body) => api.sendToKitchen(token, orderId, body)),
      getOrder: watch((token, orderId) => api.getOrder(token, orderId)),
      me: watch((token) => api.me(token)),
    };
  }

  // ---- lifecycle ---------------------------------------------------------------------

  /** Read what a previous session left: carry the event clock and the till's counters past
   *  it, and forget orders too old to matter. */
  async start(): Promise<void> {
    const all = await this.deps.store.entries();
    for (const entry of all) seedOccurred(entry.event.occurred_at);
    const { lastSeq, lastOrderNumber } = queuedCounters(all);
    this.deps.catchUp(lastSeq, lastOrderNumber);
    await this.sync.prune();
    this.set({ entries: all, orderNumbers: await this.numbersFor(all) });
  }

  /** Keep in step with the server: often while offline (to notice it coming back), less
   *  often online. */
  startLoop(): void {
    this.looping = true;
    this.schedule(0);
  }

  stop(): void {
    this.stopped = true;
    this.looping = false;
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
  }

  /** Sync as soon as possible. */
  wake(): void {
    this.schedule(0);
  }

  private schedule(ms: number): void {
    if (!this.looping || this.stopped) return;
    if (this.timer) clearTimeout(this.timer);
    this.timer = setTimeout(() => {
      this.timer = null;
      void this.syncNow().then((reached) => {
        if (this.timer === null) this.schedule(reached ? ONLINE_EVERY_MS : OFFLINE_EVERY_MS);
      });
    }, ms);
  }

  // ---- catching up -------------------------------------------------------------------

  /** Sync now; resolves to whether the server was reached and took everything it could. */
  syncNow(): Promise<boolean> {
    this.running ??= this.alone().finally(() => {
      this.running = null;
      // What was saved while it ran goes now that the server is there, not at the next tick.
      if (this.missed && this.current.online) this.wake();
      this.missed = false;
    });
    return this.running;
  }

  private async alone(): Promise<boolean> {
    if (!this.deps.lock) return this.runSync();
    const reached = await this.deps.lock(() => this.runSync());
    if (reached !== null) return reached;
    // Another tab is sending: show what it has got through, and look again next time.
    await this.refresh().catch(() => undefined);
    return this.current.online;
  }

  private async runSync(): Promise<boolean> {
    if (this.stopped) return false;
    this.set({ syncing: true });
    try {
      // What this till saved goes first; with nothing saved, the pull is the check that the
      // server is there (every call says so through `watched`).
      let pushed = true;
      const queued = await this.sync.pending();
      if (queued.length > 0) {
        for (const entry of queued) this.settling.add(entryOrderId(entry) ?? "");
        const drained = await this.sync.drain().finally(() => this.settling.clear());
        pushed = drained.reached;
        if (drained.notices.length) {
          this.set({ notices: [...drained.notices, ...this.current.notices].slice(0, MAX_NOTICES) });
        }
        await this.refresh();
        this.tell(drained.touched);
        // Unreachable, or unpaired by the server's answer: nothing more to try now.
        if (!this.current.online || this.deps.till() === null) return false;
      }
      const pulled = await this.sync.pull();
      return this.current.online && pushed && pulled.reached;
    } catch {
      return false; // the device store failed: try again at the next tick
    } finally {
      await this.refresh().catch(() => undefined);
      this.set({ syncing: false });
    }
  }

  private tell(orderIds: string[]): void {
    if (orderIds.length) for (const watcher of this.orderWatchers) watcher(orderIds);
  }

  /** Forget a saved action for good: one the server refused, once the cashier has seen it,
   *  or a kitchen ticket that keeps failing to print. The order is then shown as the server
   *  has it (without that action), if the server can be asked. */
  async discard(eventId: string): Promise<void> {
    const entry = this.current.entries.find((e) => e.event.event_id === eventId);
    const orderId = entry ? entryOrderId(entry) : null;
    await this.sync.discard(eventId);
    await this.refresh();
    const till = this.deps.till();
    if (!orderId || !till || !this.current.online || (await this.hasQueued(orderId))) return;
    try {
      await this.sync.remember(await this.api.getOrder(till.token, orderId));
      this.tell([orderId]);
    } catch {
      // Not on the server, or the server is away: the next sync catches up.
    }
  }

  dismissNotices(): void {
    if (this.current.notices.length) this.set({ notices: [] });
  }

  /** Say something in the till's banner (an action refused because the till is offline). */
  notify(notice: Notice): void {
    const rest = this.current.notices.filter((n) => n.text !== notice.text);
    this.set({ notices: [notice, ...rest].slice(0, MAX_NOTICES) });
  }

  // ---- actions -----------------------------------------------------------------------

  private async hasQueued(orderId: string): Promise<boolean> {
    return (await this.sync.pending(orderId)).length > 0;
  }

  private recorder(): Recorder {
    const till = this.deps.till();
    if (!till) throw new Error("This till isn't paired.");
    const identity: TillIdentity = {
      deviceId: till.deviceId,
      locationId: till.locationId,
      timezone: till.timezone,
    };
    return {
      identity,
      record: async (kind, orderId, fallback, build) => {
        const view = await this.sync.record(kind, orderId, fallback, build);
        if (this.running) this.missed = true;
        await this.refresh().catch(() => undefined); // it is saved; the count catches up
        // Online but saved behind earlier changes: push now rather than at the next tick.
        if (this.current.online) this.wake();
        return view;
      },
    };
  }

  /** Run a till command: through its route while the server answers; saved on the till, as
   *  its plan says, when the server can't be reached. A command whose plan can't be saved
   *  (it needs the server) is refused offline, and waits for the order's saved changes to
   *  be sent first. Retries keep their ids exactly as before (commands.ts). */
  async run<B extends CommandIn, R, Q = never>(
    o: RunOptions<B, R>,
    plan?: Plan<NoInfer<B>, Q>,
  ): Promise<R | Q> {
    if (!plan || this.stopped) return runCommand(o);
    const orderId = plan.orderId;
    let queuedHere: boolean;
    try {
      // A sync that is sending this order's saved changes finishes first, so the server's
      // answer to this action is never overtaken by an older copy of the order. Not while
      // the server is known to be away: that sync is one more try to reach it, which can
      // take as long as the request's time limit, and the action is saved (or refused) on
      // the till without it. A tap must never wait on that try.
      if (this.current.online && orderId !== null && this.settling.has(orderId) && this.running) {
        await this.running;
      }
      queuedHere = orderId !== null && (await this.hasQueued(orderId));
    } catch {
      return runCommand(o); // the device store can't be read: the till as it is without it
    }
    const offline = !this.current.online;
    const save = plan.save;
    if (!save) {
      // A fresh one waits for the server, and for this order's saved changes to get there.
      // An unconfirmed earlier attempt may have reached the server: that one is always
      // resent as it was.
      if (offline && (o.pending.current === null || queuedHere)) throw refusedOffline(plan.refusal);
      if (orderId !== null && queuedHere) {
        await this.syncNow();
        if (await this.hasQueued(orderId)) throw new ApiError(409, "sync_pending", SYNC_PENDING);
      }
    }
    // Behind this order's earlier saved changes, or with the server known to be away, save
    // without trying the route first.
    const saveFirst = save !== undefined && (offline || queuedHere);
    // Nothing of this command can have reached the server unless an earlier attempt, or
    // the one below, went out.
    let neverSent = o.pending.current === null;
    const saved: { answer?: Q } = {};
    const keep = async (body: B): Promise<null> => {
      try {
        if (!save) throw new Error("this action can't be saved on the till");
        saved.answer = await save(this.recorder(), body);
      } catch (err) {
        if (!(err instanceof ApiError)) {
          // The device store failed. Keep the ids (status 0 is retryable), so the next tap
          // sends or saves the very same action.
          throw new ApiError(0, "not_saved", NOT_SAVED);
        }
        // The engine found it needs the server after all: with nothing sent there is
        // nothing to resend, so let the cashier start again once the till is online.
        if (err.code === "needs_server" && neverSent) o.pending.current = null;
        throw err;
      }
      return null;
    };
    const answer = await runCommand<B, R | null>({
      ...o,
      send: async (body) => {
        if (saveFirst) return keep(body);
        try {
          neverSent = false;
          const result = await o.send(body);
          this.heard();
          return result;
        } catch (err) {
          this.note(err);
          if (!isUnreachable(err) || !save) throw err;
          return keep(body);
        }
      },
    });
    return "answer" in saved ? (saved.answer as Q) : (answer as R);
  }

  /** Something only the server can do, outside the commands (a receipt, the sold-out switch,
   *  a delivery-app code check, starting a card payment): refused with `refusal` while the
   *  till is offline. Given an order, it also waits for that order's saved changes to reach
   *  the server first. */
  async direct<T>(refusal: string, call: () => Promise<T>, orderId?: string): Promise<T> {
    if (this.stopped) return call();
    if (!this.current.online) throw refusedOffline(refusal);
    if (orderId !== undefined && (await this.hasQueued(orderId).catch(() => false))) {
      await this.syncNow();
      if (!this.current.online) throw refusedOffline(refusal);
      if (await this.hasQueued(orderId).catch(() => false)) {
        throw new ApiError(409, "sync_pending", SYNC_PENDING);
      }
    }
    try {
      const answer = await call();
      this.heard();
      return answer;
    } catch (err) {
      this.note(err);
      throw err;
    }
  }

  /** Keep the order the screen is showing on the till (with its saved changes folded in),
   *  to carry on with offline. The screen's copy can be older than the till's: another till
   *  added to the order and this till pulled that since. Then the till's copy stays. */
  remember(order: OrderResponse): void {
    if (this.stopped) return;
    void (async () => {
      const held = await this.deps.store.order(order.id);
      if (held && knowsMore(held, order)) return;
      await this.sync.remember(order);
    })().catch(() => undefined);
  }

  localOrder(orderId: string): Promise<OrderResponse | null> {
    return this.deps.store.order(orderId);
  }

  /** Open an order: the server's copy while it answers and nothing of the order's is waiting
   *  to be sent; otherwise the copy on this till. */
  async openOrder(orderId: string, fetch: () => Promise<OrderResponse>): Promise<OrderResponse> {
    if (this.stopped) return fetch();
    let queuedHere: boolean;
    try {
      queuedHere = await this.hasQueued(orderId);
    } catch {
      return fetch(); // the device store can't be read: the till as it is without it
    }
    if (this.current.online && !queuedHere) {
      let fetched: OrderResponse | null = null;
      try {
        fetched = await fetch();
        this.heard();
      } catch (err) {
        this.note(err);
        if (!isUnreachable(err)) throw err;
      }
      if (fetched) {
        const order = fetched;
        return this.sync.remember(order).catch(() => order);
      }
    }
    const local = await this.deps.store.order(orderId);
    if (!local) throw new Error(NOT_SAVED_HERE);
    return local;
  }

  /** The Open orders list: the server's, with this till's own copy of orders it has changes
   *  waiting for; only this till's copies while the server is away. */
  async openOrders(fetch: () => Promise<OrderSummary[]>): Promise<OrderSummary[]> {
    if (this.stopped) return fetch();
    if (this.current.online) {
      let server: OrderSummary[] | null = null;
      try {
        server = await fetch();
        this.heard();
      } catch (err) {
        this.note(err);
        if (!isUnreachable(err)) throw err;
      }
      if (server) {
        const queued = new Set(waiting(this.current).map((e) => entryOrderId(e) ?? ""));
        if (queued.size === 0) return server;
        const local = await this.sync.openOrders().catch(() => []);
        return mergeOpenOrders(server, local, queued);
      }
    }
    return (await this.sync.openOrders()).map(summaryOf);
  }

  /** The floor: the server's while it answers; otherwise the tables the till last saw, with
   *  the open orders it holds. */
  async tables(fetch: () => Promise<TableStatus[]>): Promise<TableStatus[]> {
    if (this.stopped) return fetch();
    if (this.current.online) {
      try {
        const server = await fetch();
        this.heard();
        void this.deps.store
          .setMeta(TABLES_KEY, JSON.stringify(tablesOnly(server)))
          .catch(() => undefined);
        return server;
      } catch (err) {
        this.note(err);
        if (!isUnreachable(err)) throw err;
      }
    }
    const kept = await this.kept<DiningTable[]>(TABLES_KEY);
    if (!kept) throw refusedOffline(NO_FLOOR);
    return localTables(kept, await this.sync.openOrders());
  }

  /** The menu: fresh from the server while it answers (and kept on the till); the copy
   *  kept last time when it doesn't. */
  async menu(fetch: () => Promise<TillMenu>): Promise<TillMenu> {
    if (this.stopped) return fetch();
    try {
      const menu = await fetch();
      this.heard();
      this.keepMenu(menu);
      return menu;
    } catch (err) {
      this.note(err);
      if (!isUnreachable(err)) throw err;
      const kept = await this.kept<TillMenu>(MENU_KEY);
      if (!kept) throw refusedOffline(NO_MENU);
      this.lastMenu = kept;
      return kept;
    }
  }

  private keepMenu(menu: TillMenu): void {
    if (menu === this.lastMenu) return;
    this.lastMenu = menu;
    void this.deps.store.setMeta(MENU_KEY, JSON.stringify(menu)).catch(() => {
      if (this.lastMenu === menu) this.lastMenu = null;
    });
  }

  /** Make the till ready to carry on without the server from the moment offline working is
   *  switched on, not from the next time the screen happens to load something: keep the
   *  menu the screen is showing (the server may already be away), and fetch the table
   *  layout if the till has never seen it. */
  prepare(menu: TillMenu, loadTables: () => Promise<unknown>): void {
    if (this.stopped) return;
    this.keepMenu(menu);
    void (async () => {
      if (this.current.online && (await this.kept(TABLES_KEY)) === null) await loadTables();
    })().catch(() => undefined);
  }

  private async kept<T>(key: string): Promise<T | null> {
    try {
      const raw = await this.deps.store.meta(key);
      return raw ? (JSON.parse(raw) as T) : null;
    } catch {
      return null;
    }
  }
}

/** `held` has a line, payment or refund that `shown` hasn't. Those are only ever added to
 *  an order (an item taken off stays, marked removed), so `shown` is the older copy. */
export function knowsMore(held: OrderResponse, shown: OrderResponse): boolean {
  const lacks = (have: string[], want: string[]) => {
    const known = new Set(have);
    return want.some((id) => !known.has(id));
  };
  return (
    lacks(shown.lines.map((l) => l.id), held.lines.map((l) => l.id)) ||
    lacks(shown.payments.map((p) => p.payment_id), held.payments.map((p) => p.payment_id)) ||
    lacks(shown.refunds.map((r) => r.refund_id), held.refunds.map((r) => r.refund_id))
  );
}

function sameEntries(a: OutboxEntry[], b: OutboxEntry[]): boolean {
  return (
    a.length === b.length &&
    a.every((e, i) => {
      const f = b[i];
      return (
        e.event.event_id === f.event.event_id &&
        e.event.seq === f.event.seq &&
        e.status === f.status &&
        e.attempts === f.attempts
      );
    })
  );
}
