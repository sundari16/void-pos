// The per-till switch and what hangs off it: with the switch off (the default) the till is
// exactly the till it was, with nothing opened and nothing stored; turning it on needs a
// browser that can save to the device; turning it off needs nothing left waiting; and saved
// actions are never silently left behind by an unpair or a reload.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../api";
import { friendlyError } from "../commands";
import type { KeyValueStore } from "../till";
import type { TableStatus, TillMenu } from "../types";
import { PLAIN_ACTIONS } from "./actions";
import { cameBackOnline } from "./banner";
import { FakeIndexedDB } from "./fakeIdb";
import { CANT_SAVE_HERE, OFF, OfflineHost, WAITING_KEY, type PairedTill } from "./host";
import { dbName } from "./idbStore";
import { NO_MENU, OFFLINE_EVERY_MS, waiting } from "./offlineTill";
import { REFUSED, wasQueued, type QueuedOrder } from "./plans";
import { OFFLINE_KEY, offlineEnabled } from "./settings";
import { TILL } from "./testkit";
import { dish, FakeServer, refusal, testTill, type TestTill } from "./webTestkit";

class FakeStorage implements KeyValueStore {
  readonly map = new Map<string, string>();
  getItem(key: string): string | null {
    return this.map.get(key) ?? null;
  }
  setItem(key: string, value: string): void {
    this.map.set(key, value);
  }
  removeItem(key: string): void {
    this.map.delete(key);
  }
}

const FRONT: PairedTill = { ...TILL, deviceName: "Front till" };
const BAR: PairedTill = { ...TILL, deviceId: "01JDEV00000000000000000002", deviceName: "Bar till" };

interface Rig {
  host: OfflineHost;
  server: FakeServer;
  idb: FakeIndexedDB;
  storage: FakeStorage;
  t: TestTill;
  pair(till: PairedTill | null): void;
}

const hosts: OfflineHost[] = [];

function rig(
  opts: {
    server?: FakeServer;
    idb?: FakeIndexedDB | null;
    storage?: FakeStorage | null;
    tag?: string;
    counters?: { nextSeq: number; nextOrderNumber: number };
  } = {},
): Rig {
  const server = opts.server ?? new FakeServer();
  const idb = opts.idb === undefined ? new FakeIndexedDB() : opts.idb;
  const storage = opts.storage === undefined ? new FakeStorage() : opts.storage;
  let paired: PairedTill | null = FRONT;
  const t = testTill({
    server,
    tag: opts.tag,
    counters: opts.counters,
    run: (o, plan) => host.actions.run(o, plan),
  });
  const host: OfflineHost = new OfflineHost({
    storage: () => storage,
    indexedDB: () => idb?.asFactory(),
    api: server.api,
    till: () => paired,
    ...t.wiring,
  });
  hosts.push(host);
  return {
    host,
    server,
    idb: idb as FakeIndexedDB,
    storage: storage as FakeStorage,
    t,
    pair: (till) => {
      paired = till;
    },
  };
}

/** Let the store's work (microtasks only: the timers are held still) finish. */
async function settle(): Promise<void> {
  for (let i = 0; i < 50; i += 1) await Promise.resolve();
}

const dosa = (id: string) => dish(id, "Masala Dosa", 1850);

/** A service's worth of actions, and what each one answered or failed with. */
async function service(t: TestTill): Promise<unknown[]> {
  const said: unknown[] = [];
  const attempt = async (what: () => Promise<unknown>) => {
    try {
      said.push(await what());
    } catch (err) {
      said.push(String(err));
    }
  };
  let order = await t.place([dosa("L1"), dish("L2", "Mango Lassi", 650)], { table: "7" });
  said.push(order);
  await attempt(async () => (order = await t.add(order, [dish("L3", "Garlic Naan", 450)])));
  await attempt(() => t.kitchen(order));
  await attempt(() => t.voidOrder(order)); // no PIN: the server says 403
  await attempt(() => t.adjust(order, "discount")); // no PIN: 403
  await attempt(() => t.pay(order, "external", 1000));
  await attempt(() => t.pay(order, "cash", order.balance_cents - 1000));
  await attempt(() => t.pay(order, "cash", 100)); // already paid: 409
  return said;
}

const MENU = {
  timezone: "Australia/Brisbane",
  items: [{ id: "I1", name: "Masala Dosa" }],
  groups: [],
} as unknown as TillMenu;
const FLOOR: TableStatus[] = [
  { id: "T7", location_id: FRONT.locationId, label: "7", area: null, seats: 4, orders: [] },
];

/** What the order screen does with its menu, written out without React (page.tsx with the
 *  hooks useTillReady and useBackOnline of OfflineProvider.tsx): it loads the menu when the
 *  page opens, hands the one it shows to the till whenever offline working is on, and loads
 *  it again each time the till comes back online. */
function screen(r: Rig) {
  const view = { menu: null as TillMenu | null, error: null as string | null, loads: 0 };
  const fetchTables = vi.fn(async () => {
    await r.server.api.me(); // any request: it fails when the server is away
    return FLOOR;
  });
  const loadTables = () => r.host.actions.tables(fetchTables);
  const ready = () => {
    if (view.menu && r.host.state().active) r.host.actions.prepare(view.menu, loadTables);
  };
  const load = async () => {
    view.loads += 1;
    try {
      view.menu = await r.host.actions.menu(() => r.server.api.tillMenu());
      view.error = null;
    } catch (err) {
      view.error = friendlyError(err);
    }
    ready();
  };
  let before = r.host.state();
  r.host.subscribe(() => {
    const now = r.host.state();
    const [back, switchedOn] = [cameBackOnline(before, now), !before.active && now.active];
    before = now;
    if (switchedOn) ready();
    if (back) void load();
  });
  return { view, load, loadTables, fetchTables };
}

beforeEach(() => {
  // The layer's own loop stays still unless a test moves the clock.
  vi.useFakeTimers();
});

afterEach(() => {
  for (const host of hosts.splice(0)) host.pause();
  vi.useRealTimers();
});

describe("with the switch off (the default)", () => {
  it("is off, and nothing is opened or stored", async () => {
    const r = rig();
    r.host.refresh();
    await settle();
    expect(r.host.state()).toBe(OFF);
    expect(r.host.layer()).toBeNull();
    expect(r.idb.names()).toEqual([]);
    expect([...r.storage.map.keys()]).toEqual([]);
  });

  it("every action is the call it always was: same requests, same answers, same errors", async () => {
    const before = testTill({ run: PLAIN_ACTIONS.run }); // the till without any of this
    const off = rig();
    off.host.refresh();
    const [was, now] = [await service(before), await service(off.t)];
    expect(now).toEqual(was);
    expect(off.server.requests).toEqual(before.server.requests);
    expect([...off.server.log.keys()]).toEqual([...before.server.log.keys()]);
    expect(off.server.tickets).toEqual(before.server.tickets);
    expect(off.t.pending).toEqual(before.pending);
    // The script did what it was meant to: a ticket, two payments, three refusals.
    expect(was.filter((s) => typeof s === "string")).toHaveLength(3);
    expect(before.server.tickets).toHaveLength(1);
    // And nothing was kept on the device.
    expect(off.idb.names()).toEqual([]);
    expect([...off.storage.map.keys()]).toEqual([]);
    expect(off.host.state()).toBe(OFF);
  });

  it("an outage is the error it always was: nothing saved, and the retry is the same action", async () => {
    const r = rig();
    r.server.mode = "network";
    const err = await refusal(r.t.place([dosa("L1")]));
    expect([err.status, err.code]).toEqual([0, "network_error"]);
    const held = r.t.pending.place.current;
    expect(held).not.toBeNull();
    expect(r.idb.names()).toEqual([]);
    expect(r.host.state()).toBe(OFF);

    r.server.mode = "up";
    const order = await r.t.place([dosa("ignored")]);
    expect([order.id, order.lines.map((l) => l.id)]).toEqual([held?.order_id, ["L1"]]);
    expect(r.server.events("order.placed")).toHaveLength(1);
  });

  it("lists, the menu and server-only calls go straight to the server", async () => {
    const r = rig();
    const order = await r.t.place([dosa("L1")]);
    const { actions } = r.host;
    const fetched = vi.fn(async () => "the server's answer");
    expect(await actions.direct(REFUSED.receipt, fetched, order.id)).toBe("the server's answer");
    const failing = () => Promise.reject(new Error("as it failed before"));
    await expect(actions.direct(REFUSED.card, failing)).rejects.toThrow("as it failed before");
    expect(await actions.openOrders(() => r.server.api.openOrders())).toHaveLength(1);
    expect(await actions.menu(() => r.server.api.tillMenu())).toBe(r.server.menu);
    expect(await actions.tables(async () => [])).toEqual([]);
    expect((await actions.openOrder(order.id, () => r.server.api.getOrder("tok", order.id))).id).toBe(order.id);
    // Even with the server away, nothing is answered from the device: there is nothing on it.
    r.server.mode = "network";
    await expect(actions.openOrders(() => r.server.api.openOrders())).rejects.toMatchObject({ code: "network_error" });
    await expect(actions.direct(REFUSED.clock, () => r.server.api.me())).rejects.toMatchObject({ code: "network_error" });
    actions.remember(order);
    await settle();
    expect(await actions.localOrder(order.id)).toBeNull();
    expect(r.idb.names()).toEqual([]);
  });
});

describe("a till whose switch was turned on a moment ago", () => {
  it("still has its menu, its tables and its orders after a reload with the server away", async () => {
    const r = rig();
    r.server.menu = MENU;
    r.host.refresh(); // the page opens with the switch off
    const s = screen(r);
    await s.load();
    expect(r.idb.names()).toEqual([]);

    expect(await r.host.setEnabled(true)).toBeNull(); // Till settings: tick, Close
    await settle();
    r.server.mode = 500; // the API stops; the web server's proxy answers for it
    const order = await r.t.place([dosa("L1")], { table: "7" });
    const sent = (await r.t.kitchen(order)) as QueuedOrder;
    expect(wasQueued(sent)).toBe(true);
    await r.t.pay(sent.order, "cash", 1000);

    // Reload the page: a new host over the same browser.
    r.host.pause();
    const again = rig({ server: r.server, idb: r.idb, storage: r.storage, tag: "B", counters: r.t.counters });
    again.host.refresh();
    const after = screen(again);
    await after.load();
    expect(after.view).toEqual({ menu: MENU, error: null, loads: 1 });
    expect(again.host.state().status).toMatchObject({ online: false });
    const floor = await after.loadTables();
    expect(floor.map((f) => [f.label, f.orders.map((o) => o.id)])).toEqual([["7", [order.id]]]);
    expect(s.fetchTables).toHaveBeenCalledTimes(1); // learnt once, at switch-on
  });

  it("learns the venue's open orders with its first sync, which starts with the switch", async () => {
    const r = rig();
    // An order another till rang up earlier, still open.
    const other = testTill({
      server: r.server,
      tag: "X",
      run: PLAIN_ACTIONS.run,
      counters: { nextSeq: 500, nextOrderNumber: 5001 },
    });
    const theirs = await other.place([dosa("X1")], { table: "3" });
    r.host.refresh();
    expect(await r.host.setEnabled(true)).toBeNull();
    await vi.advanceTimersByTimeAsync(0); // nobody waits for the next tick
    await settle();

    r.server.mode = 500;
    const list = await r.host.actions.openOrders(() => r.server.api.openOrders());
    expect(list.map((o) => [o.id, o.table_label])).toEqual([[theirs.id, "3"]]);
    // ...and it can be carried on with here.
    const open = await r.host.actions.openOrder(theirs.id, () => r.server.api.getOrder("tok", theirs.id));
    const more = await r.t.add(open, [dish("X2", "Garlic Naan", 450)]);
    expect(more.lines.map((l) => l.id)).toEqual(["X1", "X2"]);
    expect(more.total_cents).toBe(1850 + 450);
  });

  it("keeps the menu on screen even when the server was already away at switch-on", async () => {
    const r = rig();
    r.server.menu = MENU;
    r.host.refresh();
    const s = screen(r);
    await s.load();
    r.server.mode = "network"; // the outage is why the switch is being turned on
    expect(await r.host.setEnabled(true)).toBeNull();
    await settle();
    expect(r.host.state().status).toMatchObject({ online: false }); // and the banner is up
    await r.t.place([dosa("L1")]);

    r.host.pause();
    const again = rig({ server: r.server, idb: r.idb, storage: r.storage, tag: "B", counters: r.t.counters });
    again.host.refresh();
    const after = screen(again);
    await after.load();
    expect(after.view).toMatchObject({ menu: MENU, error: null });
  });
});

describe("a till opened with the server away and no menu saved", () => {
  it("says so in plain words, and loads the menu by itself once the server is back", async () => {
    const storage = new FakeStorage();
    storage.setItem(OFFLINE_KEY, "on");
    const r = rig({ storage });
    r.server.menu = MENU;
    r.server.mode = 500;
    r.host.refresh();
    const s = screen(r);
    await s.load();
    expect(s.view).toEqual({ menu: null, error: NO_MENU, loads: 1 });
    expect(r.host.state().status).toMatchObject({ online: false });

    await vi.advanceTimersByTimeAsync(OFFLINE_EVERY_MS); // still away: nothing changes
    await settle();
    expect(s.view).toEqual({ menu: null, error: NO_MENU, loads: 1 });

    r.server.mode = "up"; // nobody touches the till
    await vi.advanceTimersByTimeAsync(OFFLINE_EVERY_MS);
    await settle();
    expect(r.host.state().status).toMatchObject({ online: true });
    expect(s.view).toEqual({ menu: MENU, error: null, loads: 2 });

    // And that menu is now kept: the next outage has it.
    r.server.mode = 500;
    expect(await r.host.actions.menu(() => r.server.api.tillMenu())).toEqual(MENU);
  });

  it("with the switch off the error is the server's own, word for word, and nothing is kept", async () => {
    const r = rig();
    r.host.refresh();
    const s = screen(r);
    const raw = new ApiError(500, "http_500", "Internal Server Error");
    expect(await refusal(r.host.actions.menu(() => Promise.reject(raw)))).toBe(raw);
    expect(friendlyError(raw)).toBe("Internal Server Error");
    r.host.actions.prepare(MENU, s.loadTables);
    await settle();
    expect(s.fetchTables).not.toHaveBeenCalled();
    expect(r.idb.names()).toEqual([]);
    expect(r.host.state()).toBe(OFF);
  });
});

describe("with the switch on and the server answering", () => {
  it("the till works through the same routes, with the same answers, and queues nothing", async () => {
    const before = testTill({ run: PLAIN_ACTIONS.run });
    const on = rig();
    expect(await on.host.setEnabled(true)).toBeNull();
    const [was, now] = [await service(before), await service(on.t)];
    expect(now).toEqual(was);
    expect(on.server.requests).toEqual(before.server.requests);
    expect(on.server.tickets).toEqual(before.server.tickets);
    expect(on.t.pending).toEqual(before.pending);
    const status = on.host.state().status;
    expect([status?.online, status?.entries.length]).toEqual([true, 0]);
  });
});

describe("turning it on", () => {
  it("is remembered on this device, and the till then keeps working through an outage", async () => {
    const r = rig();
    const seen: boolean[] = [];
    r.host.subscribe(() => seen.push(r.host.state().active));
    expect(await r.host.setEnabled(true)).toBeNull();
    expect(r.storage.getItem(OFFLINE_KEY)).toBe("on");
    expect(r.idb.names()).toEqual([dbName(FRONT.deviceId)]);
    expect(r.host.state()).toMatchObject({ enabled: true, active: true, problem: null, stranded: [] });
    expect(seen.at(-1)).toBe(true);

    r.server.mode = "network";
    const order = await r.t.place([dosa("L1")]);
    expect(order.state).toBe("open");
    const status = r.host.state().status;
    expect([status?.online, status && waiting(status).length]).toEqual([false, 1]);
    // The count is also noted beside the switch, so it can be warned about later.
    expect(JSON.parse(r.storage.getItem(WAITING_KEY) ?? "{}")).toEqual({
      [FRONT.deviceId]: { name: "Front till", count: 1 },
    });
  });

  it("is refused, in plain words, where the browser can't save to the device", async () => {
    const blocked = new FakeIndexedDB();
    blocked.blocked = true;
    for (const r of [rig({ idb: blocked }), rig({ idb: null })]) {
      expect(await r.host.setEnabled(true)).toBe(CANT_SAVE_HERE);
      expect(offlineEnabled(r.storage)).toBe(false);
      expect(r.host.state()).toMatchObject({ enabled: false, active: false });
      // ...and the till is the plain till: an outage is an error, not a silent "saved".
      r.server.mode = "network";
      expect((await refusal(r.t.place([dosa("L1")]))).code).toBe("network_error");
    }
    const noStorage = rig({ storage: null });
    expect(await noStorage.host.setEnabled(true)).toBe(CANT_SAVE_HERE);
    expect(noStorage.host.state()).toBe(OFF);
  });

  it("says so in the banner when it was on but the browser has stopped allowing it", async () => {
    const storage = new FakeStorage();
    storage.setItem(OFFLINE_KEY, "on");
    const blocked = new FakeIndexedDB();
    blocked.blocked = true;
    const r = rig({ storage, idb: blocked });
    r.host.refresh();
    await settle();
    expect(r.host.state()).toMatchObject({ enabled: true, active: false, problem: CANT_SAVE_HERE });
    // Not working offline, and not pretending to: the plain till.
    r.server.mode = "network";
    expect((await refusal(r.t.place([dosa("L1")]))).code).toBe("network_error");
  });

  it("waits for the store to open rather than letting an action slip past it", async () => {
    const storage = new FakeStorage();
    storage.setItem(OFFLINE_KEY, "on");
    const r = rig({ storage });
    r.server.mode = "network";
    // The very first tap after the page loads, before anything has been opened.
    const order = await r.t.place([dosa("L1")]);
    expect(order.state).toBe("open");
    expect(r.host.state().active).toBe(true);
    expect(await r.host.layer()?.localOrder(order.id)).not.toBeNull();
  });

  it("does nothing on the server, where there is no browser at all", async () => {
    const r = rig({ storage: null, idb: null });
    r.host.refresh();
    await settle();
    expect(r.host.state()).toBe(OFF);
    const order = await r.t.place([dosa("L1")]);
    expect(order.state).toBe("open");
    r.host.pause();
    expect(r.host.state()).toBe(OFF);
  });
});

describe("turning it off", () => {
  it("is refused while anything saved hasn't reached the server, and says how many", async () => {
    const r = rig();
    await r.host.setEnabled(true);
    r.server.mode = "network";
    const order = await r.t.place([dosa("L1")]);
    expect(await r.host.setEnabled(false)).toBe(
      "1 action saved on this till hasn't been sent to the server yet. Turn this off once it has gone.",
    );
    const sent = (await r.t.kitchen(order)) as QueuedOrder;
    await r.t.pay(sent.order, "cash");
    expect(await r.host.setEnabled(false)).toBe(
      "3 actions saved on this till haven't been sent to the server yet. Turn this off once they have gone.",
    );
    expect(r.host.state()).toMatchObject({ enabled: true, active: true });

    r.server.mode = "up";
    await r.host.layer()?.syncNow();
    expect(await r.host.setEnabled(false)).toBeNull();
    await settle();
    expect(r.host.state()).toEqual(OFF);
    expect(offlineEnabled(r.storage)).toBe(false);
    // Nothing is left on the device: no store, no note of anything waiting.
    expect(r.idb.names()).toEqual([]);
    expect([...r.storage.map.keys()]).toEqual([]);
    // And the till is the plain till again.
    r.server.mode = "network";
    expect((await refusal(r.t.place([dosa("L9")]))).code).toBe("network_error");
  });

  it("is refused while an action the server refused is still to be looked at", async () => {
    const r = rig();
    await r.host.setEnabled(true);
    const order = await r.t.place([dosa("L1")]);
    r.server.mode = "network";
    await r.t.pay(order, "cash");
    r.server.mode = "up";
    r.server.reject = (e) => (e.type === "order.paid" ? { detail: "the order was voided", code: "order_voided" } : null);
    await r.host.layer()?.syncNow();
    expect(await r.host.setEnabled(false)).toBe(
      "The server refused 1 action saved on this till. Look at it in the banner and remove it first.",
    );
    const bad = r.host.state().status?.entries[0];
    await r.host.layer()?.discard(bad?.event.event_id ?? "");
    expect(await r.host.setEnabled(false)).toBeNull();
  });
});

describe("saved actions are never silently left behind", () => {
  async function withThreeWaiting(): Promise<Rig & { orderId: string }> {
    const r = rig();
    await r.host.setEnabled(true);
    r.server.mode = "network";
    const order = await r.t.place([dosa("L1")]);
    const sent = (await r.t.kitchen(order)) as QueuedOrder;
    expect(wasQueued(sent)).toBe(true);
    await r.t.pay(sent.order, "cash");
    return { ...r, orderId: order.id };
  }

  it("a reload finds them, shows them, and sends them once", async () => {
    const r = await withThreeWaiting();
    r.host.pause(); // the page goes away

    const again = rig({
      server: r.server,
      storage: r.storage,
      idb: r.idb.restarted(),
      tag: "B",
      counters: { nextSeq: 1, nextOrderNumber: 1001 },
    });
    again.host.refresh();
    await settle();
    const status = again.host.state().status;
    expect(status && waiting(status).map((e) => e.event.type)).toEqual(["order.placed", "order.sent", "order.paid"]);
    expect(again.t.counters).toEqual({ nextSeq: 4, nextOrderNumber: 1002 });

    r.server.mode = "up";
    await vi.advanceTimersByTimeAsync(0); // the loop's first look at the server
    await settle();
    expect(again.host.state().status).toMatchObject({ online: true, entries: [] });
    expect(r.server.tickets).toEqual([`ORDER ${r.orderId} L1`]);
    expect(r.server.orders.get(r.orderId)).toMatchObject({ state: "paid", balance_cents: 0 });
    expect(r.storage.getItem(WAITING_KEY)).toBeNull();
  });

  it("an unpair leaves them in the browser and says so; pairing as that till again sends them", async () => {
    const r = await withThreeWaiting();
    r.pair(null);
    r.host.refresh();
    expect(r.host.state()).toMatchObject({
      active: false,
      stranded: [{ deviceName: "Front till", count: 3, thisTill: false }],
    });
    expect(r.idb.names()).toEqual([dbName(FRONT.deviceId)]);

    // Paired as a different till: that one gets its own store; the warning stays.
    r.pair(BAR);
    r.host.refresh();
    await settle();
    expect(r.host.state()).toMatchObject({
      active: true,
      stranded: [{ deviceName: "Front till", count: 3, thisTill: false }],
    });
    expect(r.host.state().status?.entries).toEqual([]);
    expect(r.idb.names().sort()).toEqual([dbName(FRONT.deviceId), dbName(BAR.deviceId)].sort());

    r.pair(FRONT);
    r.host.refresh();
    await settle();
    expect(r.host.state().stranded).toEqual([]);
    expect(r.host.state().status?.entries).toHaveLength(3);
    r.server.mode = "up";
    await r.host.layer()?.syncNow();
    expect(r.server.orders.get(r.orderId)?.state).toBe("paid");
    expect(r.storage.getItem(WAITING_KEY)).toBeNull();
  });

  it("the switch flipped off elsewhere leaves them, says so, and the till stops saving", async () => {
    const r = await withThreeWaiting();
    r.storage.removeItem(OFFLINE_KEY); // another tab, or someone clearing the setting
    r.host.refresh();
    expect(r.host.state()).toMatchObject({
      enabled: false,
      active: false,
      stranded: [{ deviceName: "Front till", count: 3, thisTill: true }],
    });
    expect((await refusal(r.t.place([dosa("L9")]))).code).toBe("network_error");

    expect(await r.host.setEnabled(true)).toBeNull();
    expect(r.host.state().stranded).toEqual([]);
    expect(r.host.state().status?.entries).toHaveLength(3);
  });

  it("the page going away and coming back (as React does in development) loses nothing", async () => {
    const r = await withThreeWaiting();
    r.host.pause();
    expect(r.host.state().active).toBe(false);
    r.host.refresh();
    await settle();
    expect(r.host.state().active).toBe(true);
    expect(r.host.state().status?.entries).toHaveLength(3);
  });

  it("survives being paused and resumed while its store is still opening", async () => {
    const storage = new FakeStorage();
    storage.setItem(OFFLINE_KEY, "on");
    const r = rig({ storage });
    // React in development mounts, unmounts and mounts again before anything has opened.
    r.host.refresh();
    r.host.pause();
    r.host.refresh();
    await settle();
    expect(r.host.state()).toMatchObject({ enabled: true, active: true, problem: null });
    r.server.mode = "network";
    const order = await r.t.place([dosa("L1")]);
    expect(order.state).toBe("open");
    expect(r.host.state().status?.entries).toHaveLength(1);
    // One layer, one loop: a single look at the server at its next try.
    r.server.mode = "up";
    await vi.advanceTimersByTimeAsync(OFFLINE_EVERY_MS);
    await settle();
    expect(r.server.requests.filter((q) => q.startsWith("push"))).toEqual(["push 1"]);
    expect(r.server.requests.filter((q) => q === "pull")).toHaveLength(1);
  });

  it("tells the order screen when a sync has caught an order up", async () => {
    const r = await withThreeWaiting();
    const told: string[][] = [];
    const stop = r.host.onOrders((ids) => told.push(ids));
    r.server.mode = "up";
    await r.host.layer()?.syncNow();
    expect(told).toEqual([[r.orderId]]);
    stop();
  });
});

describe("one sync at a time across tabs", () => {
  it("asks for the lock of the till it is syncing", async () => {
    const storage = new FakeStorage();
    storage.setItem(OFFLINE_KEY, "on");
    const server = new FakeServer();
    const t = testTill({ server });
    const asked: string[] = [];
    const host = new OfflineHost({
      storage: () => storage,
      indexedDB: () => new FakeIndexedDB().asFactory(),
      api: server.api,
      till: () => FRONT,
      ...t.wiring,
      lock: (deviceId) => {
        asked.push(deviceId);
        return async () => null; // another tab is syncing
      },
    });
    hosts.push(host);
    host.refresh();
    await settle();
    await host.layer()?.syncNow();
    expect(asked).toEqual([FRONT.deviceId]);
    expect(server.requests).toEqual([]);
  });
});
