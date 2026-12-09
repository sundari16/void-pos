// The web till's store in the browser's IndexedDB, so actions saved while the server is out
// of reach (and the till's copy of recent orders) survive a reload of the page, the browser
// being closed, or the tablet restarting. The mobile till keeps the same store in SQLite
// (mobile/src/offline/sqliteStore.ts); the engine only sees the TillStore interface.
//
// One database per paired till (its device id is in the name), so pairing the browser as a
// different till never touches what another pairing still has waiting. Every write commits
// in one transaction and is flushed to disk before it is reported done ("strict"), because
// an action the cashier was told is saved must still be there after a power cut.

import type { OrderResponse } from "../types";
import { type OutboxEntry, type TillStore } from "./store";

const VERSION = 1;
const OUTBOX = "outbox"; // event id -> OutboxEntry
const ORDERS = "orders"; // order id -> the order as the till last knew it
const META = "meta"; // key -> string (the pull cursor, the last menu, ...)

const STRICT: IDBTransactionOptions = { durability: "strict" };

export function dbName(deviceId: string): string {
  return `voidpos-till-${deviceId}`;
}

function failure(error: unknown, what: string): Error {
  return error instanceof Error ? error : new Error(what);
}

function result<T>(request: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(failure(request.error, "the till's store couldn't be read"));
  });
}

function committed(tx: IDBTransaction): Promise<void> {
  return new Promise((resolve, reject) => {
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(failure(tx.error, "the till's store couldn't be written"));
    tx.onabort = () => reject(failure(tx.error, "the till's store couldn't be written"));
  });
}

export class IdbStore implements TillStore {
  constructor(private readonly db: IDBDatabase) {
    // Another tab deleting or upgrading the database: let go rather than block it.
    db.onversionchange = () => db.close();
  }

  private read<T>(store: string, work: (s: IDBObjectStore) => IDBRequest<T>): Promise<T> {
    try {
      return result(work(this.db.transaction(store, "readonly").objectStore(store)));
    } catch (err) {
      return Promise.reject(failure(err, "the till's store couldn't be read"));
    }
  }

  /** One transaction: everything `work` asks for is saved, or none of it is. */
  private write(stores: string[], work: (tx: IDBTransaction) => void): Promise<void> {
    let tx: IDBTransaction;
    try {
      tx = this.db.transaction(stores, "readwrite", STRICT);
    } catch (err) {
      return Promise.reject(failure(err, "the till's store couldn't be written"));
    }
    const done = committed(tx);
    try {
      work(tx);
    } catch (err) {
      done.catch(() => undefined);
      try {
        tx.abort();
      } catch {
        // already finished or aborted
      }
      return Promise.reject(failure(err, "the till's store couldn't be written"));
    }
    return done;
  }

  async entries(): Promise<OutboxEntry[]> {
    const all = await this.read<OutboxEntry[]>(OUTBOX, (s) => s.getAll());
    return all.sort(
      (a, b) => a.event.seq - b.event.seq || (a.event.event_id < b.event.event_id ? -1 : 1),
    );
  }

  saveEntry(entry: OutboxEntry): Promise<void> {
    return this.write([OUTBOX], (tx) => {
      tx.objectStore(OUTBOX).put(entry, entry.event.event_id);
    });
  }

  async removeEntries(eventIds: string[]): Promise<void> {
    if (eventIds.length === 0) return;
    await this.write([OUTBOX], (tx) => {
      for (const id of eventIds) tx.objectStore(OUTBOX).delete(id);
    });
  }

  async order(id: string): Promise<OrderResponse | null> {
    return (await this.read<OrderResponse | undefined>(ORDERS, (s) => s.get(id))) ?? null;
  }

  orders(): Promise<OrderResponse[]> {
    return this.read<OrderResponse[]>(ORDERS, (s) => s.getAll());
  }

  async saveOrders(orders: OrderResponse[]): Promise<void> {
    if (orders.length === 0) return;
    await this.write([ORDERS], (tx) => {
      for (const order of orders) tx.objectStore(ORDERS).put(order, order.id);
    });
  }

  /** The queued action and the order it changed, saved together or not at all. */
  record(entry: OutboxEntry, order: OrderResponse | null): Promise<void> {
    return this.write([OUTBOX, ORDERS], (tx) => {
      tx.objectStore(OUTBOX).put(entry, entry.event.event_id);
      if (order) tx.objectStore(ORDERS).put(order, order.id);
    });
  }

  async meta(key: string): Promise<string | null> {
    return (await this.read<string | undefined>(META, (s) => s.get(key))) ?? null;
  }

  setMeta(key: string, value: string | null): Promise<void> {
    return this.write([META], (tx) => {
      if (value === null) tx.objectStore(META).delete(key);
      else tx.objectStore(META).put(value, key);
    });
  }

  pruneOrders(businessDate: string, keep: Set<string>): Promise<void> {
    return this.write([ORDERS], (tx) => {
      const store = tx.objectStore(ORDERS);
      const all = store.getAll() as IDBRequest<OrderResponse[]>;
      all.onsuccess = () => {
        for (const order of all.result) {
          if (order.business_date < businessDate && !keep.has(order.id)) store.delete(order.id);
        }
      };
    });
  }

  clear(): Promise<void> {
    return this.write([OUTBOX, ORDERS, META], (tx) => {
      for (const name of [OUTBOX, ORDERS, META]) tx.objectStore(name).clear();
    });
  }

  close(): void {
    this.db.close();
  }
}

function factoryOrThrow(factory: IDBFactory | undefined): IDBFactory {
  if (!factory) throw new Error("this browser has no IndexedDB");
  return factory;
}

/** Open (creating it the first time) the store of the till paired as `deviceId`. Rejects
 *  when the browser has no IndexedDB or won't let this page use it (private browsing in
 *  some browsers, storage blocked by policy). */
export function openIdbStore(
  deviceId: string,
  factory: IDBFactory | undefined = globalThis.indexedDB,
): Promise<IdbStore> {
  return new Promise((resolve, reject) => {
    let request: IDBOpenDBRequest;
    try {
      request = factoryOrThrow(factory).open(dbName(deviceId), VERSION);
    } catch (err) {
      reject(failure(err, "the till's store couldn't be opened"));
      return;
    }
    request.onupgradeneeded = () => {
      const db = request.result;
      for (const name of [OUTBOX, ORDERS, META]) {
        if (!db.objectStoreNames.contains(name)) db.createObjectStore(name);
      }
    };
    request.onsuccess = () => resolve(new IdbStore(request.result));
    request.onerror = () => reject(failure(request.error, "the till's store couldn't be opened"));
  });
}

/** Remove a till's store altogether (offline working switched off with nothing waiting). */
export function deleteIdbStore(
  deviceId: string,
  factory: IDBFactory | undefined = globalThis.indexedDB,
): Promise<void> {
  return new Promise((resolve, reject) => {
    let request: IDBOpenDBRequest;
    try {
      request = factoryOrThrow(factory).deleteDatabase(dbName(deviceId));
    } catch (err) {
      reject(failure(err, "the till's store couldn't be removed"));
      return;
    }
    request.onsuccess = () => resolve();
    request.onerror = () => reject(failure(request.error, "the till's store couldn't be removed"));
  });
}
