// The web till's store in IndexedDB: what it keeps, that a write lands whole or not at all,
// and above all that actions saved while the server was away are still there, and still sent
// exactly once, after the page is reloaded or the browser is closed and opened again.
//
// Runs against a stand-in for IndexedDB (fakeIdb.ts): vitest has no browser.

import { describe, expect, it } from "vitest";
import type { OrderResponse } from "../types";
import { placeEvent } from "./events";
import { bannerMain } from "./banner";
import { FakeIndexedDB } from "./fakeIdb";
import { dbName, deleteIdbStore, openIdbStore } from "./idbStore";
import { waiting } from "./offlineTill";
import { wasQueued, type QueuedOrder } from "./plans";
import { applyEvent } from "./projection";
import type { OutboxEntry } from "./store";
import { TILL } from "./testkit";
import { dish, FakeServer, testTill } from "./webTestkit";

const DEVICE = TILL.deviceId;

function placed(orderId: string, seq: number, businessDate = "2026-12-19"): { entry: OutboxEntry; order: OrderResponse } {
  const event = placeEvent(TILL, {
    event_id: `E${seq}`,
    seq,
    occurred_at: `2026-12-19T02:00:${String(seq).padStart(2, "0")}.000Z`,
    order_id: orderId,
    order_number: 1000 + seq,
    channel: "pos",
    fulfillment: "dine_in",
    business_date: businessDate,
    table_label: null,
    lines: [dish(`${orderId}-L1`, "Masala Dosa", 1850)],
  });
  const order = applyEvent(null, event).order as OrderResponse;
  return { entry: { event, kind: "push", status: "pending", attempts: 0, error: null, code: null }, order };
}

describe("IdbStore", () => {
  it("keeps saved actions in the order they happened, with the orders they changed", async () => {
    const store = await openIdbStore(DEVICE, new FakeIndexedDB().asFactory());
    const b = placed("O2", 2);
    const a = placed("O1", 1);
    await store.record(b.entry, b.order);
    await store.record(a.entry, a.order);
    expect((await store.entries()).map((e) => e.event.seq)).toEqual([1, 2]);
    expect(await store.order("O1")).toEqual(a.order);
    expect((await store.orders()).map((o) => o.id).sort()).toEqual(["O1", "O2"]);
    expect(await store.order("nope")).toBeNull();

    await store.saveEntry({ ...a.entry, status: "failed", attempts: 1, error: "refused", code: "order_voided" });
    expect((await store.entries())[0]).toMatchObject({ status: "failed", error: "refused" });
    await store.removeEntries(["E1"]);
    expect((await store.entries()).map((e) => e.event.event_id)).toEqual(["E2"]);
    expect(await store.order("O1")).toEqual(a.order); // the order stays
  });

  it("keeps the till's notes (the pull cursor, the last menu) and forgets them when told", async () => {
    const store = await openIdbStore(DEVICE, new FakeIndexedDB().asFactory());
    expect(await store.meta("cursor")).toBeNull();
    await store.setMeta("cursor", "abc");
    expect(await store.meta("cursor")).toBe("abc");
    await store.setMeta("cursor", null);
    expect(await store.meta("cursor")).toBeNull();
  });

  it("hands out copies: changing what it returned changes nothing it holds", async () => {
    const store = await openIdbStore(DEVICE, new FakeIndexedDB().asFactory());
    const a = placed("O1", 1);
    await store.record(a.entry, a.order);
    const got = (await store.order("O1")) as OrderResponse;
    got.state = "voided";
    got.lines.length = 0;
    expect(await store.order("O1")).toEqual(a.order);
  });

  it("saves an action and its order together, or neither", async () => {
    const store = await openIdbStore(DEVICE, new FakeIndexedDB().asFactory());
    const a = placed("O1", 1);
    // Something IndexedDB can't store (a function) in the order: the whole write fails.
    const bad = { ...a.order, oops: () => undefined } as unknown as OrderResponse;
    await expect(store.record(a.entry, bad)).rejects.toThrow();
    expect(await store.entries()).toEqual([]);
    expect(await store.orders()).toEqual([]);
    // The store is still usable afterwards.
    await store.record(a.entry, a.order);
    expect(await store.entries()).toHaveLength(1);
  });

  it("forgets old days' orders, but never one with an action still waiting", async () => {
    const store = await openIdbStore(DEVICE, new FakeIndexedDB().asFactory());
    const old = placed("O1", 1, "2026-12-10");
    const oldQueued = placed("O2", 2, "2026-12-10");
    const today = placed("O3", 3, "2026-12-19");
    await store.saveOrders([old.order, oldQueued.order, today.order]);
    await store.pruneOrders("2026-12-18", new Set(["O2"]));
    expect((await store.orders()).map((o) => o.id).sort()).toEqual(["O2", "O3"]);
  });

  it("gives each paired till its own database", async () => {
    const idb = new FakeIndexedDB();
    const mine = await openIdbStore(DEVICE, idb.asFactory());
    const other = await openIdbStore("01JDEV00000000000000000002", idb.asFactory());
    const a = placed("O1", 1);
    await mine.record(a.entry, a.order);
    expect(await other.entries()).toEqual([]);
    expect(idb.names().sort()).toEqual([dbName(DEVICE), dbName("01JDEV00000000000000000002")].sort());
    await deleteIdbStore("01JDEV00000000000000000002", idb.asFactory());
    expect(idb.names()).toEqual([`voidpos-till-${DEVICE}`]);
    expect(await mine.entries()).toHaveLength(1);
  });

  it("fails cleanly, never half-open, where the browser has no usable IndexedDB", async () => {
    await expect(openIdbStore(DEVICE, undefined)).rejects.toThrow("this browser has no IndexedDB");
    const blocked = new FakeIndexedDB();
    blocked.blocked = true;
    await expect(openIdbStore(DEVICE, blocked.asFactory())).rejects.toThrow(/blocked/);
    await expect(deleteIdbStore(DEVICE, undefined)).rejects.toThrow();
  });

  it("rejects, instead of throwing in the caller's face, once it has been closed", async () => {
    const store = await openIdbStore(DEVICE, new FakeIndexedDB().asFactory());
    store.close();
    const a = placed("O1", 1);
    await expect(store.entries()).rejects.toThrow();
    await expect(store.record(a.entry, a.order)).rejects.toThrow();
  });
});

describe("after a reload or a browser restart", () => {
  it("still holds every saved action, order and note", async () => {
    const idb = new FakeIndexedDB();
    const store = await openIdbStore(DEVICE, idb.asFactory());
    const a = placed("O1", 1);
    const b = placed("O2", 2);
    await store.record(a.entry, a.order);
    await store.record(b.entry, b.order);
    await store.setMeta("cursor", "abc");

    // The page is gone; a new one opens the same browser storage.
    const reopened = await openIdbStore(DEVICE, idb.restarted().asFactory());
    expect(await reopened.entries()).toEqual([a.entry, b.entry]);
    expect(await reopened.order("O2")).toEqual(b.order);
    expect(await reopened.meta("cursor")).toBe("abc");
  });

  it("the till picks up where it left off and sends everything exactly once", async () => {
    const server = new FakeServer();
    const idb = new FakeIndexedDB();
    const before = testTill({ server, store: await openIdbStore(DEVICE, idb.asFactory()) });
    server.mode = "network";
    const order = await before.place([dish("L1", "Masala Dosa", 1850, 2), dish("L2", "Mango Lassi", 650)]);
    const sent = (await before.kitchen(order)) as QueuedOrder;
    expect(wasQueued(sent)).toBe(true);
    await before.pay(sent.order, "cash");
    before.layer.stop(); // the browser is closed mid-outage

    // A fresh page: nothing in memory, and counters as stale as they could possibly be.
    const after = testTill({
      server,
      store: await openIdbStore(DEVICE, idb.restarted().asFactory()),
      counters: { nextSeq: 1, nextOrderNumber: 1001 },
      tag: "B",
    });
    await after.layer.start();
    expect(waiting(after.layer.status()).map((e) => [e.event.seq, e.event.type, e.kind])).toEqual([
      [1, "order.placed", "push"],
      [2, "order.sent", "kitchen"],
      [3, "order.paid", "push"],
    ]);
    // The counters moved past what was saved: nothing new can reuse a seq or an order number.
    expect(after.counters).toEqual({ nextSeq: 4, nextOrderNumber: 1002 });
    // It hasn't heard from the server yet, and its banner doesn't pretend it has.
    expect(after.layer.status()).toMatchObject({ online: true, answered: false });
    expect(bannerMain(after.layer.status())).toMatchObject({
      headline: "Checking the server…",
      detail: "3 actions saved on this till are waiting to be sent.",
    });
    // The order is shown as the cashier left it.
    const shown = await after.layer.localOrder(order.id);
    expect([shown?.state, shown?.total_cents, shown?.balance_cents]).toEqual(["paid", 4350, 0]);

    // Still offline: a second order goes behind the first.
    const second = await after.place([dish("L3", "Garlic Naan", 450)]);
    expect([second.order_number, waiting(after.layer.status()).at(-1)?.event.seq]).toEqual([1002, 4]);
    expect(bannerMain(after.layer.status())).toMatchObject({
      headline: "Working offline: the server can't be reached.",
      detail: expect.stringMatching(/^4 actions waiting to be sent\. /),
    });

    server.mode = "up";
    expect(await after.layer.syncNow()).toBe(true);
    expect(after.layer.status()).toMatchObject({ online: true, answered: true });
    expect(bannerMain(after.layer.status())).toBeNull(); // caught up: the banner is gone
    expect(server.tickets).toEqual([`ORDER ${order.id} L1,L2`]);
    expect(server.events("order.placed")).toHaveLength(2);
    expect(server.orders.get(order.id)).toMatchObject({ state: "paid", total_cents: 4350, balance_cents: 0 });
    expect(server.orders.get(order.id)?.payments).toHaveLength(1);
    expect(server.orders.get(second.id)?.state).toBe("open");
    expect(await after.store.entries()).toEqual([]);
  });

  it("a reload half-way through catching up sends the rest, and nothing twice", async () => {
    const server = new FakeServer();
    const idb = new FakeIndexedDB();
    const before = testTill({ server, store: await openIdbStore(DEVICE, idb.asFactory()) });
    server.mode = "network";
    const first = await before.place([dish("A1", "Masala Dosa", 1850)]);
    await before.pay(((await before.kitchen(first)) as QueuedOrder).order, "cash");
    const second = await before.place([dish("B1", "Mango Lassi", 650)]);
    await before.pay(((await before.kitchen(second)) as QueuedOrder).order, "cash");

    server.mode = "up";
    server.dieAfter = 3; // both placements and the first ticket get through, then nothing
    await before.layer.syncNow();
    const left = (await before.store.entries()).length;
    expect(left).toBeGreaterThan(0);
    expect(left).toBeLessThan(6);
    before.layer.stop(); // ...and the page is reloaded

    const after = testTill({ server, store: await openIdbStore(DEVICE, idb.restarted().asFactory()), tag: "B" });
    await after.layer.start();
    expect(waiting(after.layer.status())).toHaveLength(left);
    server.mode = "up";
    expect(await after.layer.syncNow()).toBe(true);
    expect(server.log.size).toBe(6);
    expect(server.tickets).toEqual([`ORDER ${first.id} A1`, `ORDER ${second.id} B1`]);
    expect([...server.orders.values()].map((o) => [o.state, o.payments.length])).toEqual([
      ["paid", 1],
      ["paid", 1],
    ]);
    expect(await after.store.entries()).toEqual([]);
  });
});
