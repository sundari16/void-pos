// A stand-in for the browser's IndexedDB, for the tests only (vitest runs in Node, which has
// none). It models just what idbStore.ts uses, and the three properties that matter there:
// values are copied in and out (nothing is shared with the page's memory), a transaction's
// writes land together when it completes or not at all, and what was committed is still
// there for a fresh page. It is not a browser: see docs/offline-till.md for what was and
// wasn't exercised in one.

type Rows = Map<string, unknown>;
type Stores = Map<string, Rows>;

const GONE = Symbol("deleted");

interface View {
  get(key: string): unknown;
  set(key: string, value: unknown): void;
  delete(key: string): void;
  clear(): void;
  values(): unknown[];
}

class FakeRequest<T> {
  result!: T;
  error: Error | null = null;
  onsuccess: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onupgradeneeded: (() => void) | null = null;
}

class FakeTransaction {
  oncomplete: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onabort: (() => void) | null = null;
  error: Error | null = null;
  private readonly work: (() => void)[] = [];
  private readonly staged = new Map<string, Map<string, unknown>>();
  private readonly cleared = new Set<string>();
  private finished = false;

  constructor(
    private readonly stores: Stores,
    private readonly names: string[],
    private readonly writable: boolean,
  ) {
    // Runs once the code that opened it has queued its requests; requests queued from a
    // request's own callback keep it going, as in a browser.
    queueMicrotask(() => {
      while (this.work.length) this.work.shift()?.();
      if (!this.finished) this.commit();
    });
  }

  objectStore(name: string): FakeObjectStore {
    if (!this.names.includes(name) || !this.stores.has(name)) throw new Error("NotFoundError");
    return new FakeObjectStore(this, name);
  }

  abort(): void {
    if (this.finished) throw new Error("InvalidStateError");
    this.finished = true;
    this.onabort?.();
  }

  request<T>(name: string, write: boolean, run: (rows: View) => T): FakeRequest<T> {
    if (this.finished) throw new Error("TransactionInactiveError");
    if (write && !this.writable) throw new Error("ReadOnlyError");
    const request = new FakeRequest<T>();
    this.work.push(() => {
      if (this.finished) return;
      request.result = run(this.view(name));
      request.onsuccess?.();
    });
    return request;
  }

  /** The store as this transaction sees it: what is committed, under its own writes. */
  private view(name: string): View {
    const staged = this.staged.get(name) ?? new Map<string, unknown>();
    this.staged.set(name, staged);
    const committed = (): Rows =>
      this.cleared.has(name) ? new Map() : (this.stores.get(name) ?? new Map());
    return {
      get: (key) => {
        const value = staged.has(key) ? staged.get(key) : committed().get(key);
        return value === GONE ? undefined : value;
      },
      set: (key, value) => void staged.set(key, value),
      delete: (key) => void staged.set(key, GONE),
      clear: () => {
        this.cleared.add(name);
        staged.clear();
      },
      values: () => {
        const all = new Map(committed());
        for (const [key, value] of staged) all.set(key, value);
        return [...all.values()].filter((value) => value !== GONE);
      },
    };
  }

  private commit(): void {
    this.finished = true;
    for (const name of this.cleared) this.stores.get(name)?.clear();
    for (const [name, rows] of this.staged) {
      for (const [key, value] of rows) {
        if (value === GONE) this.stores.get(name)?.delete(key);
        else this.stores.get(name)?.set(key, value);
      }
    }
    this.oncomplete?.();
  }
}

class FakeObjectStore {
  constructor(
    private readonly tx: FakeTransaction,
    private readonly name: string,
  ) {}

  get(key: string): FakeRequest<unknown> {
    return this.tx.request(this.name, false, (rows) => {
      const value = rows.get(key);
      return value === undefined ? undefined : structuredClone(value);
    });
  }
  getAll(): FakeRequest<unknown[]> {
    return this.tx.request(this.name, false, (rows) => rows.values().map((v) => structuredClone(v)));
  }
  put(value: unknown, key: string): FakeRequest<string> {
    const copy = structuredClone(value); // throws for what a browser couldn't store
    return this.tx.request(this.name, true, (rows) => {
      rows.set(key, copy);
      return key;
    });
  }
  delete(key: string): FakeRequest<undefined> {
    return this.tx.request(this.name, true, (rows) => {
      rows.delete(key);
      return undefined;
    });
  }
  clear(): FakeRequest<undefined> {
    return this.tx.request(this.name, true, (rows) => {
      rows.clear();
      return undefined;
    });
  }
}

class FakeDatabase {
  onversionchange: (() => void) | null = null;
  private closed = false;

  constructor(private readonly stores: Stores) {}

  readonly objectStoreNames = { contains: (name: string): boolean => this.stores.has(name) };

  createObjectStore(name: string): void {
    this.stores.set(name, new Map());
  }

  transaction(names: string | string[], mode: string = "readonly"): FakeTransaction {
    if (this.closed) throw new Error("InvalidStateError: the database connection is closing");
    return new FakeTransaction(this.stores, [names].flat(), mode === "readwrite");
  }

  close(): void {
    this.closed = true;
  }
}

export class FakeIndexedDB {
  private disk = new Map<string, Stores>();
  /** Set to make the next open fail, as a browser that blocks storage does. */
  blocked = false;

  open(name: string): FakeRequest<FakeDatabase> {
    const request = new FakeRequest<FakeDatabase>();
    queueMicrotask(() => {
      if (this.blocked) {
        request.error = new Error("SecurityError: storage is blocked");
        request.onerror?.();
        return;
      }
      let stores = this.disk.get(name);
      const fresh = !stores;
      if (!stores) {
        stores = new Map();
        this.disk.set(name, stores);
      }
      request.result = new FakeDatabase(stores);
      if (fresh) request.onupgradeneeded?.();
      request.onsuccess?.();
    });
    return request;
  }

  deleteDatabase(name: string): FakeRequest<undefined> {
    const request = new FakeRequest<undefined>();
    queueMicrotask(() => {
      this.disk.delete(name);
      request.onsuccess?.();
    });
    return request;
  }

  /** The databases that exist. */
  names(): string[] {
    return [...this.disk.keys()];
  }

  /** What the browser finds after it was closed and opened again: everything committed,
   *  and nothing that only lived in the old page's memory. */
  restarted(): FakeIndexedDB {
    const next = new FakeIndexedDB();
    next.disk = structuredClone(this.disk);
    return next;
  }

  /** For handing to code that expects the browser's own type. */
  asFactory(): IDBFactory {
    return this as unknown as IDBFactory;
  }
}
