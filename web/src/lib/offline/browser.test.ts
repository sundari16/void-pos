// The pieces of offline working that touch the browser (localStorage, IndexedDB, fetch's
// time limit, the cross-tab lock): each is safe where there is no browser at all (Next.js
// renders these pages on the server first), and with the switch off the till's requests
// are plain fetch, exactly as they were.
//
// vitest runs these in Node: no window, no localStorage, no indexedDB.

import { afterEach, describe, expect, it, vi } from "vitest";
import type { KeyValueStore } from "../till";
import { browserStore } from "../till";
import { browserIndexedDB, tabLock } from "./browser";
import { OFF, OfflineHost } from "./host";
import { syncApi, tillApi } from "./net";
import { OFFLINE_KEY, offlineEnabled, setOfflineEnabled } from "./settings";
import { FakeServer } from "./webTestkit";

afterEach(() => {
  vi.unstubAllGlobals();
});

function storageWith(values: Record<string, string>): KeyValueStore {
  const map = new Map(Object.entries(values));
  return {
    getItem: (key) => map.get(key) ?? null,
    setItem: (key, value) => void map.set(key, value),
    removeItem: (key) => void map.delete(key),
  };
}

/** A fetch that records what it was called with and answers 200 {}. */
function stubFetch() {
  const calls: { input: string; init?: RequestInit }[] = [];
  vi.stubGlobal("fetch", async (input: string, init?: RequestInit) => {
    calls.push({ input, init });
    return new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } });
  });
  return calls;
}

describe("where there is no browser (server rendering)", () => {
  it("has no window, storage or IndexedDB to find, and says so instead of throwing", () => {
    expect(typeof window).toBe("undefined");
    expect(browserStore()).toBeNull();
    expect(browserIndexedDB()).toBeUndefined();
    expect(offlineEnabled(browserStore())).toBe(false);
  });

  it("the host built from those pieces is simply off", async () => {
    const server = new FakeServer();
    const host = new OfflineHost({
      storage: browserStore,
      indexedDB: browserIndexedDB,
      api: server.api,
      till: () => null,
      seqAfter: (n) => n + 1,
      orderNumberAfter: (n) => n,
      onUnauthorized: () => undefined,
      catchUp: () => undefined,
      lock: tabLock,
    });
    expect(host.state()).toBe(OFF);
    host.refresh();
    host.pause();
    expect(host.state()).toBe(OFF);
    expect(await host.actions.direct("refused", async () => "straight through")).toBe("straight through");
    expect(await host.setEnabled(true)).toMatch(/can't keep working without the server/);
  });
});

describe("the switch", () => {
  it("is off unless it was turned on, and a blocked storage counts as off", () => {
    const store = storageWith({});
    expect(offlineEnabled(store)).toBe(false);
    setOfflineEnabled(store, true);
    expect(store.getItem(OFFLINE_KEY)).toBe("on");
    expect(offlineEnabled(store)).toBe(true);
    setOfflineEnabled(store, false);
    expect(store.getItem(OFFLINE_KEY)).toBeNull();
    expect(offlineEnabled(storageWith({ [OFFLINE_KEY]: "yes please" }))).toBe(false);
    const blocked: KeyValueStore = {
      getItem: () => {
        throw new Error("SecurityError");
      },
      setItem: () => undefined,
      removeItem: () => undefined,
    };
    expect(offlineEnabled(blocked)).toBe(false);
    expect(offlineEnabled(null)).toBe(false);
  });
});

describe("the till's requests", () => {
  it("are plain fetch while the switch is off: no time limit, nothing added", async () => {
    const calls = stubFetch();
    await tillApi.me("tok"); // no window at all
    vi.stubGlobal("window", { localStorage: storageWith({}) });
    await tillApi.me("tok"); // a browser, the switch never touched
    expect(calls).toHaveLength(2);
    for (const call of calls) {
      expect(call.input).toBe("/api/devices/me");
      expect(call.init).toEqual({ method: "GET", headers: { Authorization: "Bearer tok" }, body: undefined });
      expect(call.init && "signal" in call.init).toBe(false);
    }
  });

  it("get a time limit only once the switch is on", async () => {
    const calls = stubFetch();
    vi.stubGlobal("window", { localStorage: storageWith({ [OFFLINE_KEY]: "on" }) });
    await tillApi.me("tok");
    expect(calls[0].init?.signal).toBeInstanceOf(AbortSignal);
    expect(calls[0].init?.signal?.aborted).toBe(false);
  });

  it("the sync loop's own requests always have one", async () => {
    const calls = stubFetch();
    await syncApi.me("tok");
    expect(calls[0].init?.signal).toBeInstanceOf(AbortSignal);
  });
});

/** Web Locks as a browser has them, for runtimes that don't (CI's Node): a lock asked for
 *  with ifAvailable is granted when nobody holds that name, and refused (null) otherwise. */
function fakeLocks() {
  const held = new Set<string>();
  return {
    held,
    async request<T>(name: string, options: { ifAvailable?: boolean }, work: (lock: object | null) => Promise<T>): Promise<T> {
      if (!options.ifAvailable) throw new Error("the till only ever asks with ifAvailable");
      if (held.has(name)) return work(null);
      held.add(name);
      try {
        return await work({ name });
      } finally {
        held.delete(name);
      }
    },
  };
}

const twoTabs = async () => {
  const lock = tabLock("01JDEV00000000000000000001");
  if (!lock) throw new Error("no lock to test with");
  const outcome = await lock(async () => {
    const sameTill = await tabLock("01JDEV00000000000000000001")?.(async () => "ran");
    const otherTill = await tabLock("01JDEV00000000000000000002")?.(async () => "ran");
    return { sameTill, otherTill };
  });
  // Released once the first is done.
  return { ...outcome, afterwards: await lock(async () => "ran") };
};

describe("one sync at a time across tabs", () => {
  it("a second tab of the same till skips its turn; another till is not held up", async () => {
    const locks = fakeLocks();
    vi.stubGlobal("navigator", { locks });
    expect(await twoTabs()).toEqual({ sameTill: null, otherTill: "ran", afterwards: "ran" });
    expect(locks.held.size).toBe(0);
  });

  it("names the lock after the till, so two tills in one browser never share it", async () => {
    const asked: string[] = [];
    vi.stubGlobal("navigator", {
      locks: {
        request: async (name: string, _o: unknown, work: (lock: object | null) => Promise<unknown>) => {
          asked.push(name);
          return work({});
        },
      },
    });
    await tabLock("01JDEV00000000000000000001")?.(async () => undefined);
    expect(asked).toEqual(["voidpos-sync-01JDEV00000000000000000001"]);
  });

  // Node has had real Web Locks only since v24: where they exist, the same holds for them.
  const realLocks = typeof navigator !== "undefined" && "locks" in navigator && !!navigator.locks;
  it.runIf(realLocks)("holds with the runtime's own Web Locks too", async () => {
    expect(await twoTabs()).toEqual({ sameTill: null, otherTill: "ran", afterwards: "ran" });
  });

  it("is simply not used where the browser has no Web Locks", () => {
    vi.stubGlobal("navigator", {});
    expect(tabLock("01JDEV00000000000000000001")).toBeUndefined();
  });
});
