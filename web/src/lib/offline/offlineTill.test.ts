// The web till's offline layer, driven the way the order screen drives it: what it does
// while the server answers, when it goes offline, what it saves and what it refuses, and how
// it catches up, including when the server dies part-way through and when the same things
// are sent twice.

import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../api";
import type { OrderResponse, TableStatus, TillMenu } from "../types";
import {
  knowsMore,
  NO_FLOOR,
  NO_MENU,
  NOT_SAVED,
  NOT_SAVED_HERE,
  OFFLINE_EVERY_MS,
  OfflineTill,
  refused,
  SYNC_PENDING,
  waiting,
} from "./offlineTill";
import { KITCHEN_SAVED, REFUSED, wasQueued, type QueuedOrder } from "./plans";
import { MemoryStore } from "./store";
import { TILL } from "./testkit";
import { bare, dish, FakeServer, refusal, testTill, type TestTill } from "./webTestkit";

const dosa = (id: string, quantity = 1) => dish(id, "Masala Dosa", 1850, quantity);
const lassi = (id: string) => dish(id, "Mango Lassi", 650);

/** Two thali, each with a Butter Chicken that carries a spice level and two extra ghee. */
const thali = (base: string, quantity = 2) => [
  dish(`${base}1`, "Thali", 2200, quantity),
  dish(`${base}2`, "Butter Chicken", 0, 1, `${base}1`),
  dish(`${base}3`, "Medium", 0, 1, `${base}2`),
  dish(`${base}4`, "Extra ghee", 150, 2, `${base}2`),
];

const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

function queuedOrder(answer: unknown): OrderResponse {
  expect(wasQueued(answer)).toBe(true);
  return (answer as QueuedOrder).order;
}

/** A whole order rung up on a till that can't reach the server: placed, sent, paid in cash. */
async function ringUpOffline(t: TestTill, lineId: string): Promise<OrderResponse> {
  const placed = await t.place([dosa(lineId, 2)]);
  const sent = queuedOrder(await t.kitchen(placed));
  return queuedOrder(await t.pay(sent, "cash"));
}

/** What the server holds, in a form two runs can be compared by. */
function serverState(server: FakeServer) {
  return {
    events: [...server.log.keys()].sort(),
    tickets: [...server.tickets],
    orders: [...server.orders.values()].map((o) => [o.id, o.state, o.total_cents, o.balance_cents, o.payments.length]),
  };
}

afterEach(() => {
  vi.useRealTimers();
});

describe("while the server answers", () => {
  it("sends every action through its own route and saves nothing on the till", async () => {
    const t = testTill();
    const order = await t.place([dosa("L1", 2), lassi("L2")]);
    const kitchen = await t.kitchen(order);
    const payment = await t.pay(order, "cash");
    expect(wasQueued(kitchen)).toBe(false);
    expect(payment).toMatchObject({ order_state: "paid", balance_cents: 0, replayed: false });
    expect(t.server.requests).toEqual([`place ${order.id}`, `kitchen ${order.id}`, `pay ${order.id}`]);
    expect(await t.store.entries()).toEqual([]);
    expect(t.layer.status().online).toBe(true);
    expect(t.pending.place.current ?? t.pending.kitchen.current ?? t.pending.pay.current).toBeNull();
  });

  it("shows the server's own refusals as they are and stays online", async () => {
    const t = testTill();
    const order = await t.place([dosa("L1")]);
    await t.pay(order, "cash");
    // A 4xx: the order is already paid.
    const closed = await refusal(t.pay(order, "cash"));
    expect([closed.status, closed.code]).toEqual([409, "order_closed"]);
    expect(t.pending.pay.current).toBeNull(); // a 4xx is final, as before
    // A 5xx the API itself sent: the kitchen printer is off. Not an outage.
    const second = await t.place([dosa("L2")]);
    t.server.kitchenFault = new ApiError(503, "printer_unavailable", "the kitchen printer can't be reached");
    const printer = await refusal(t.kitchen(second));
    expect(printer.code).toBe("printer_unavailable");
    expect(t.pending.kitchen.current).not.toBeNull(); // kept for a safe retry, as before
    expect(t.layer.status().online).toBe(true);
    expect(await t.store.entries()).toEqual([]);
  });
});

describe("when the server can't be reached", () => {
  it("goes offline on a network error and keeps taking orders, kitchen sends and cash", async () => {
    const t = testTill();
    t.server.mode = "network";
    const placed = await t.place([dosa("L1", 2)]);
    expect(t.layer.status().online).toBe(false);
    expect(waiting(t.layer.status())).toHaveLength(1);
    expect([placed.state, placed.total_cents, placed.unsent_lines]).toEqual(["open", 3700, 1]);

    const added = await t.add(placed, [lassi("L2")]);
    expect(added.total_cents).toBe(4350);
    const sent = queuedOrder(await t.kitchen(added));
    expect([sent.state, sent.unsent_lines]).toEqual(["sent", 0]);
    const paid = queuedOrder(await t.pay(sent, "cash"));
    expect([paid.state, paid.balance_cents]).toEqual(["paid", 0]);

    expect(waiting(t.layer.status()).map((e) => [e.event.seq, e.event.type, e.kind])).toEqual([
      [1, "order.placed", "push"],
      [2, "order.lines_added", "push"],
      [3, "order.sent", "kitchen"],
      [4, "order.paid", "push"],
    ]);
    expect(t.server.requests).toEqual([]);
    expect(t.server.log.size).toBe(0);
    // Nothing is left half-confirmed on the screen: each action was taken.
    expect(Object.values(t.pending).every((p) => p.current === null)).toBe(true);
  });

  it.each([502, 503, 504, 500] as const)(
    "goes offline on a bare %i from something in front of the API",
    async (status) => {
      const t = testTill();
      t.server.mode = status;
      const placed = await t.place([dosa("L1")]);
      expect(placed.state).toBe("open");
      expect(t.layer.status().online).toBe(false);
      expect(waiting(t.layer.status())).toHaveLength(1);
    },
  );

  it("never goes offline on a 4xx, even one with no error code", async () => {
    const t = testTill();
    const order = await t.place([dosa("L1")]);
    for (const err of [bare(400), bare(404), bare(409), bare(422), bare(429), new ApiError(401, "invalid_token", "revoked")]) {
      const send = vi.fn().mockRejectedValue(err);
      const thrown = await refusal(
        t.layer.run(
          { pending: { current: null }, build: () => ({ event_id: "E", seq: 99 }), send, seqAfter: (n) => n + 1, onUnauthorized: () => undefined },
          { orderId: order.id, refusal: "x", save: async () => order },
        ),
      );
      expect(thrown).toBe(err);
      expect(t.layer.status().online).toBe(true);
    }
    expect(await t.store.entries()).toEqual([]);
  });

  it("says a kitchen ticket will print later, and prints it once when the server is back", async () => {
    const t = testTill();
    const order = await t.place([dosa("L1")]);
    t.server.mode = "network";
    const sent = await t.kitchen(order);
    expect(wasQueued(sent)).toBe(true);
    expect(KITCHEN_SAVED).toMatch(/will print when the connection is back/);
    expect(t.server.tickets).toEqual([]);
    t.server.mode = "up";
    await t.layer.syncNow();
    expect(t.server.tickets).toEqual([`ORDER ${order.id} L1`]);
    expect(t.layer.status().notices.map((n) => n.text)).toEqual([
      "Order #1001: the kitchen ticket taken offline has printed",
    ]);
  });
});

describe("a tap while the till is already offline", () => {
  /** A till working offline whose next try of the server is slow to fail (a proxy waiting
   *  on a server that isn't there), with that try under way. */
  async function midAttempt() {
    const t = testTill();
    t.server.mode = "network";
    const placed = await t.place([dosa("L1")]);
    expect(t.layer.status().online).toBe(false);
    const push = t.server.api.syncPush;
    let giveUp = () => undefined as void;
    const started = new Promise<void>((begun) => {
      t.server.api.syncPush = () => {
        begun();
        return new Promise((_, reject) => {
          giveUp = () => reject(bare(500));
        });
      };
    });
    const attempt = t.layer.syncNow();
    await started;
    const serverBack = () => {
      t.server.api.syncPush = push;
      t.server.mode = "up";
    };
    return { t, placed, attempt, giveUp: () => giveUp(), serverBack };
  }

  it("is saved at once, not after the try of the server then under way", async () => {
    const { t, placed, attempt, giveUp, serverBack } = await midAttempt();
    // The order being sent is the one the cashier is on: kitchen, cash, all while that try hangs.
    const sent = queuedOrder(await t.kitchen(placed));
    const paid = queuedOrder(await t.pay(sent, "cash"));
    expect(paid.state).toBe("paid");
    expect(t.layer.status().syncing).toBe(true); // the try is still going
    expect(waiting(t.layer.status()).map((e) => e.event.type)).toEqual([
      "order.placed",
      "order.sent",
      "order.paid",
    ]);

    giveUp();
    expect(await attempt).toBe(false);
    serverBack();
    expect(await t.layer.syncNow()).toBe(true);
    expect(t.server.tickets).toEqual([`ORDER ${placed.id} L1`]);
    expect(t.server.orders.get(placed.id)?.state).toBe("paid");
    expect(t.layer.status().entries).toEqual([]);
  });

  it("is refused at once when it needs the server", async () => {
    const { t, placed, attempt, giveUp } = await midAttempt();
    expect((await refusal(t.pay(placed, "external"))).detail).toBe(REFUSED.card);
    expect((await refusal(t.voidOrder(placed))).detail).toBe(REFUSED.voidOrder);
    expect(t.layer.status().syncing).toBe(true);
    giveUp();
    await attempt;
  });

  it("is sent straight after the sync that found the server back, when that sync missed it", async () => {
    vi.useFakeTimers();
    const t = testTill();
    const placed = await t.place([dosa("L1")]); // on the server
    t.layer.startLoop();
    await vi.advanceTimersByTimeAsync(0);
    t.server.mode = "network";
    const more = await t.add(placed, [lassi("L2")]); // saved: the till is offline
    expect(t.layer.status().online).toBe(false);

    // The server is back, and the loop's next try is answering when the cashier taps again.
    t.server.mode = "up";
    const push = t.server.api.syncPush;
    let answer = () => undefined as void;
    let begun = false;
    t.server.api.syncPush = async (token, events) => {
      const acks = await push(token, events);
      begun = true;
      await new Promise<void>((go) => {
        answer = go;
      });
      return acks;
    };
    // The rest of a sync takes a moment, as it does over a network.
    const pull = t.server.api.syncPull;
    t.server.api.syncPull = async (token, cursor) => {
      await new Promise((go) => setTimeout(go, 50));
      return pull(token, cursor);
    };
    await vi.advanceTimersByTimeAsync(OFFLINE_EVERY_MS);
    expect(begun).toBe(true);
    t.server.api.syncPush = push;
    queuedOrder(await t.kitchen(more)); // saved at once: the till hasn't heard the answer yet
    expect(t.server.tickets).toEqual([]);

    answer();
    await vi.advanceTimersByTimeAsync(50); // that sync ends without the kitchen send
    expect(t.layer.status().online).toBe(true);
    expect(t.server.tickets).toEqual([]);
    await vi.advanceTimersByTimeAsync(1); // and another runs at once, not at the next tick
    expect(t.server.tickets).toEqual([`ORDER ${placed.id} L1,L2`]);
    await vi.advanceTimersByTimeAsync(50);
    expect(t.layer.status().entries).toEqual([]);
    t.layer.stop();
  });
});

describe("catching up when the server is back", () => {
  it("pushes what was saved in order, replays the kitchen send once, refreshes and goes online", async () => {
    const t = testTill();
    t.server.mode = "network";
    const placed = await t.place([dosa("L1", 2)]);
    const added = await t.add(placed, [lassi("L2")]);
    const sent = queuedOrder(await t.kitchen(added));
    await t.pay(sent, "cash");
    const told: string[][] = [];
    t.layer.onOrders((ids) => told.push(ids));

    t.server.mode = "up";
    expect(await t.layer.syncNow()).toBe(true);

    const id = placed.id;
    expect(t.server.requests).toEqual([
      "push 1", // the placement first
      "push 2", // then what happened next, in order
      `kitchen ${id}`, // the kitchen send through its own route, so it prints
      "push 4",
      `get ${id}`, // the server's word for the order
      "pull",
    ]);
    expect(t.server.tickets).toEqual([`ORDER ${id} L1,L2`]);
    expect([...t.server.log.values()].map((e) => e.type)).toEqual([
      "order.placed",
      "order.lines_added",
      "order.sent",
      "order.paid",
    ]);
    const onServer = t.server.orders.get(id)!;
    expect([onServer.state, onServer.total_cents, onServer.balance_cents]).toEqual(["paid", 4350, 0]);
    expect(await t.layer.localOrder(id)).toEqual(onServer);
    expect(told).toEqual([[id]]);
    const status = t.layer.status();
    expect([status.online, status.syncing, status.entries.length]).toEqual([true, false, 0]);
  });

  it("is harmless to replay twice", async () => {
    const t = testTill();
    t.server.mode = "network";
    await ringUpOffline(t, "A1");
    await ringUpOffline(t, "B1");
    const saved = await t.store.entries();
    expect(saved).toHaveLength(6);

    t.server.mode = "up";
    await t.layer.syncNow();
    const once = serverState(t.server);
    expect(once.tickets).toHaveLength(2);
    expect(once.orders.map((o) => o[1])).toEqual(["paid", "paid"]);

    // Everything again, as if the till had never heard the server's answers.
    for (const entry of saved) await t.store.saveEntry(entry);
    expect(await t.layer.syncNow()).toBe(true);
    expect(serverState(t.server)).toEqual(once);
    expect(await t.store.entries()).toEqual([]);
    expect(refused(t.layer.status())).toEqual([]);
  });

  it("sends a second sync nothing while the first is still running", async () => {
    const t = testTill();
    t.server.mode = "network";
    await ringUpOffline(t, "A1");
    t.server.mode = "up";
    const [a, b] = await Promise.all([t.layer.syncNow(), t.layer.syncNow()]);
    expect([a, b]).toEqual([true, true]);
    expect(t.server.requests.filter((r) => r.startsWith("push"))).toEqual(["push 1", "push 3"]);
    expect(t.server.tickets).toHaveLength(1);
  });

  it("loses nothing and doubles nothing when the server dies part-way through", async () => {
    const t = testTill();
    t.server.mode = "network";
    const first = await ringUpOffline(t, "A1");
    const second = await ringUpOffline(t, "B1");
    const all = (await t.store.entries()).map((e) => e.event.event_id);
    expect(all).toHaveLength(6);

    // Back, but only for three requests: both placements, the first kitchen ticket, the
    // first payment. Then it is gone again.
    t.server.mode = "up";
    t.server.dieAfter = 3;
    expect(await t.layer.syncNow()).toBe(false);
    expect(t.layer.status().online).toBe(false);
    const left = (await t.store.entries()).map((e) => [e.event.seq, e.kind, e.status]);
    expect(left).toEqual([
      [5, "kitchen", "pending"],
      [6, "push", "pending"],
    ]);
    // Every action is either on the server or still saved on the till: never neither, never both.
    const onServer = [...t.server.log.keys()];
    const onTill = (await t.store.entries()).map((e) => e.event.event_id);
    expect([...onServer, ...onTill].sort()).toEqual([...all].sort());
    expect(t.server.tickets).toEqual([`ORDER ${first.id} A1`]);
    expect(t.server.orders.get(second.id)?.state).toBe("open");
    // The till still shows the second order as it rang it up.
    expect((await t.layer.localOrder(second.id))?.state).toBe("paid");

    t.server.mode = "up";
    expect(await t.layer.syncNow()).toBe(true);
    expect([...t.server.log.keys()].sort()).toEqual([...all].sort());
    expect(t.server.tickets).toEqual([`ORDER ${first.id} A1`, `ORDER ${second.id} B1`]);
    expect([...t.server.orders.values()].map((o) => [o.state, o.balance_cents, o.payments.length])).toEqual([
      ["paid", 0, 1],
      ["paid", 0, 1],
    ]);
    expect(await t.store.entries()).toEqual([]);
  });

  it("doubles nothing when the server took a batch but its answer was lost", async () => {
    const t = testTill();
    t.server.mode = "network";
    const order = await ringUpOffline(t, "A1");
    t.server.mode = "up";
    t.server.loseNextAnswer = true; // the placement is recorded, the till never hears
    expect(await t.layer.syncNow()).toBe(false);
    expect(t.server.log.size).toBe(1);
    expect(await t.store.entries()).toHaveLength(3);

    t.server.loseNextAnswer = false;
    await t.layer.syncNow(); // the placement again (a duplicate), then the rest
    // ...and the kitchen send's answer lost too: the ticket printed, the till doesn't know.
    expect(t.server.tickets).toHaveLength(1);
    expect(t.server.log.size).toBe(3);
    expect(t.server.events("order.placed")).toHaveLength(1);
    expect(t.server.orders.get(order.id)?.payments).toHaveLength(1);
    expect(await t.store.entries()).toEqual([]);
  });

  it("prints a kitchen ticket once even when its answer is lost", async () => {
    const t = testTill();
    const order = await t.place([dosa("L1")]);
    t.server.mode = "network";
    await t.kitchen(order);
    t.server.mode = "up";
    t.server.loseNextAnswer = true; // printed and recorded; the answer never arrives
    await t.layer.syncNow();
    expect(t.server.tickets).toHaveLength(1);
    expect(waiting(t.layer.status())).toHaveLength(1);
    await t.layer.syncNow(); // sent again: the server replays, nothing prints
    expect(t.server.tickets).toHaveLength(1);
    expect(waiting(t.layer.status())).toHaveLength(0);
    expect(t.server.events("order.sent")).toHaveLength(1);
  });

  it("keeps the same ids when an action reached the server before the connection dropped", async () => {
    const t = testTill();
    t.server.loseNextAnswer = true; // the order is placed; the till never hears
    const placed = await t.place([dosa("L1")]);
    expect(t.layer.status().online).toBe(false);
    expect(t.server.orders.has(placed.id)).toBe(true);
    t.server.mode = "network";
    const sent = queuedOrder(await t.kitchen(placed));
    await t.pay(sent, "cash");

    t.server.mode = "up";
    await t.layer.syncNow();
    // One order, one ticket, one payment: the saved placement came back as a duplicate.
    expect(t.server.orders.size).toBe(1);
    expect(t.server.events("order.placed")).toHaveLength(1);
    expect(t.server.tickets).toHaveLength(1);
    expect(t.server.orders.get(placed.id)?.payments).toHaveLength(1);
    expect(t.server.orders.get(placed.id)?.state).toBe("paid");
    expect(refused(t.layer.status())).toEqual([]);
  });

  it("keeps a refused action for staff to see, and shows the order as the server has it", async () => {
    const t = testTill();
    const order = await t.place([dosa("L1")]);
    await tick();
    t.server.mode = "network";
    await t.pay(order, "cash");
    expect((await t.layer.localOrder(order.id))?.state).toBe("paid");

    t.server.mode = "up";
    t.server.reject = (event) =>
      event.type === "order.paid" ? { detail: "the order was voided on another till", code: "order_voided" } : null;
    await t.layer.syncNow();
    const bad = refused(t.layer.status());
    expect(bad.map((e) => [e.event.type, e.error, e.code])).toEqual([
      ["order.paid", "the order was voided on another till", "order_voided"],
    ]);
    expect(t.layer.status().orderNumbers).toEqual({ [order.id]: 1001 });
    expect(t.layer.status().notices[0]).toEqual({
      kind: "error",
      text: "Order #1001: the order was voided on another till",
    });
    // The till no longer pretends the cash was recorded.
    expect((await t.layer.localOrder(order.id))?.state).toBe("open");

    await t.layer.discard(bad[0].event.event_id);
    expect(t.layer.status().entries).toEqual([]);
  });

  it("stops and unpairs on a revoked till, keeping what was saved", async () => {
    const t = testTill();
    t.server.mode = "network";
    await ringUpOffline(t, "A1");
    t.server.mode = "up";
    t.server.api.syncPush = async () => {
      throw new ApiError(401, "invalid_token", "revoked");
    };
    expect(await t.layer.syncNow()).toBe(false);
    expect(t.unauthorized).toBe(1);
    expect(await t.store.entries()).toHaveLength(3);
  });

  it("skips its turn while another tab of the till is syncing", async () => {
    const server = new FakeServer();
    const t = testTill({ server });
    server.mode = "network";
    await ringUpOffline(t, "A1");
    server.mode = "up";
    const busy = new OfflineTill({
      store: t.store,
      api: server.api,
      till: () => TILL,
      seqAfter: (n) => n + 1,
      orderNumberAfter: (n) => n,
      onUnauthorized: () => undefined,
      catchUp: () => undefined,
      lock: async () => null, // another tab holds the lock
    });
    await busy.syncNow();
    expect(server.requests).toEqual([]);
    expect(waiting(busy.status())).toHaveLength(3); // it still shows what is waiting
  });

  it("keeps trying on its own, and catches up without anyone tapping", async () => {
    vi.useFakeTimers();
    const t = testTill();
    t.layer.startLoop();
    await vi.advanceTimersByTimeAsync(0);
    t.server.mode = "network";
    const placed = await t.place([dosa("L1")]);
    expect(t.layer.status().online).toBe(false);
    await vi.advanceTimersByTimeAsync(OFFLINE_EVERY_MS);
    expect(t.layer.status().online).toBe(false); // still away

    t.server.mode = "up";
    await vi.advanceTimersByTimeAsync(OFFLINE_EVERY_MS);
    expect(t.layer.status().online).toBe(true);
    expect(t.layer.status().entries).toEqual([]);
    expect(t.server.orders.has(placed.id)).toBe(true);
    t.layer.stop();
  });
});

describe("what the till refuses while offline, and says why", () => {
  async function offlineWithOrder() {
    const t = testTill();
    const order = await t.place([dosa("L1"), lassi("L2")]);
    await tick();
    t.server.mode = "network";
    await t.layer.syncNow(); // the till finds out
    expect(t.layer.status().online).toBe(false);
    const before = t.server.requests.length;
    return { t, order, untouched: () => expect(t.server.requests).toHaveLength(before) };
  }

  it("card payments, on the terminal or through Stripe; cash still works", async () => {
    const { t, order, untouched } = await offlineWithOrder();
    // A card on the venue's terminal: refused when the cashier goes to record it.
    const no = await refusal(t.pay(order, "external"));
    expect([no.code, no.detail]).toEqual(["needs_server", REFUSED.card]);
    expect(t.pending.pay.current).toBeNull();
    // Stripe: refused before the customer is asked for their card (starting the payment).
    const start = vi.fn();
    const stripe = await refusal(t.layer.direct(REFUSED.card, start, order.id));
    expect([stripe.code, stripe.detail]).toEqual(["needs_server", REFUSED.card]);
    expect(start).not.toHaveBeenCalled();
    expect(REFUSED.card).toBe(
      "Card payments can't be taken while the till is offline. Take cash, or leave the order open and take the card once the till is back online.",
    );
    const paid = queuedOrder(await t.pay(order, "cash"));
    expect(paid.state).toBe("paid");
    untouched();
  });

  it("anything that needs a manager's PIN: a void, a discount, taking off a sent item", async () => {
    const { t, order, untouched } = await offlineWithOrder();
    expect((await refusal(t.voidOrder(order))).detail).toBe(REFUSED.voidOrder);
    expect((await refusal(t.adjust(order, "discount"))).detail).toBe(REFUSED.discount);
    const sent = queuedOrder(await t.kitchen(order));
    expect((await refusal(t.remove(sent, sent.lines[0]))).detail).toBe(REFUSED.removeSent);
    for (const text of [REFUSED.voidOrder, REFUSED.discount, REFUSED.refund, REFUSED.removeSent, REFUSED.soldOut]) {
      expect(text).toMatch(/needs a manager's PIN, and only the server can check a PIN\. Try again once the till is back online\.$/);
    }
    expect(waiting(t.layer.status()).map((e) => e.event.type)).toEqual(["order.sent"]);
    untouched();
  });

  it("a delivery-app order, the time clock, a receipt, a reprint, the sold-out switch", async () => {
    const { t, order, untouched } = await offlineWithOrder();
    expect((await refusal(t.place([dosa("L9")], { deliveryApp: true }))).detail).toBe(REFUSED.deliveryApp);
    expect(t.pending.place.current).toBeNull();
    const call = vi.fn();
    for (const text of [REFUSED.clock, REFUSED.receipt, REFUSED.soldOut, REFUSED.deliveryApp]) {
      const no = await refusal(t.layer.direct(text, call));
      expect([no.code, no.detail]).toEqual(["needs_server", text]);
    }
    expect(call).not.toHaveBeenCalled();
    const sent = queuedOrder(await t.kitchen(order));
    expect((await refusal(t.kitchen(sent))).detail).toBe(REFUSED.reprint);
    expect(waiting(t.layer.status())).toHaveLength(1); // the one real send, no reprint behind it
    untouched();
  });

  it("never a card payment the customer has already made through Stripe", async () => {
    const t = testTill();
    const order = await t.place([dosa("L1")]);
    await tick();
    // The card dialog opened while the server was there; Stripe took the card; and now the
    // till knows the server is away.
    t.server.mode = "network";
    await t.layer.syncNow();
    expect(t.layer.status().online).toBe(false);
    const first = await refusal(t.pay(order, "stripe"));
    expect(first.code).toBe("network_error"); // tried, not turned down
    const held = t.pending.pay.current;
    expect(held?.method).toBe("stripe");
    expect(await t.store.entries()).toEqual([]); // and never saved as if it were cash
    // Whatever is tapped next sends that same payment; once the server is back it is recorded.
    expect((await refusal(t.pay(order, "cash"))).code).toBe("network_error");
    t.server.mode = "up";
    const done = await t.pay(order, "cash");
    expect(done).toMatchObject({ payment_id: held?.payment_id, order_state: "paid", replayed: false });
    expect(t.server.orders.get(order.id)?.payments).toHaveLength(1);
  });

  it("but an unconfirmed earlier attempt is always resent as it was", async () => {
    const t = testTill();
    const order = await t.place([dosa("L1")]);
    t.server.mode = "network";
    // A card payment that hit the outage: it may have been recorded, so it is held.
    const first = await refusal(t.pay(order, "external"));
    expect(first.code).toBe("network_error");
    const held = t.pending.pay.current;
    expect(held?.method).toBe("external");
    // Offline now; tapping "cash" must not turn it into a second payment.
    const again = await refusal(t.pay(order, "cash"));
    expect(again.code).toBe("network_error");
    expect(t.pending.pay.current).toBe(held);
    expect(await t.store.entries()).toEqual([]);
    t.server.mode = "up";
    const done = await t.pay(order, "cash");
    expect(done).toMatchObject({ provider: "external", payment_id: held?.payment_id });
  });
});

describe("what the till allows while offline", () => {
  it("modifiers inside modifiers: placed, added and taken off with the same totals", async () => {
    const t = testTill();
    t.server.mode = "network";
    const placed = await t.place([...thali("A"), dosa("B1")]);
    // 2 x (2200 + 2 x 150) + 1850
    expect([placed.subtotal_cents, placed.total_cents, placed.gst_cents]).toEqual([6850, 6850, 623]);
    const added = await t.add(placed, thali("C", 1));
    expect(added.total_cents).toBe(6850 + 2500);
    const removed = await t.remove(added, added.lines.find((l) => l.id === "A1")!);
    expect(removed.lines.filter((l) => l.removed).map((l) => l.id)).toEqual(["A1", "A2", "A3", "A4"]);
    expect([removed.total_cents, removed.gst_cents]).toEqual([4350, 395]);
    const surcharged = await t.adjust(removed, "surcharge");
    expect(surcharged.total_cents).toBe(4350 + 653); // 15%, half up
    const sent = queuedOrder(await t.kitchen(surcharged));
    const paid = queuedOrder(await t.pay(sent, "cash"));
    expect([paid.state, paid.balance_cents]).toEqual(["paid", 0]);

    t.server.mode = "up";
    await t.layer.syncNow();
    const onServer = t.server.orders.get(placed.id)!;
    expect(onServer).toEqual(await t.layer.localOrder(placed.id));
    expect([onServer.state, onServer.total_cents]).toEqual(["paid", 5003]);
    // The kitchen got what was left on the order, every level of it.
    expect(t.server.tickets).toEqual([`ORDER ${placed.id} B1,C1,C2,C3,C4`]);
  });

  it("part payments in cash, and never more than is owing", async () => {
    const t = testTill();
    t.server.mode = "network";
    const placed = await t.place([dosa("L1", 2)]);
    const part = queuedOrder(await t.pay(placed, "cash", 2000));
    expect([part.state, part.balance_cents]).toEqual(["open", 1700]);
    const over = await refusal(t.pay(part, "cash", 5000));
    expect(over.code).toBe("amount_exceeds_balance");
    expect(t.pending.pay.current).toBeNull();
    const rest = queuedOrder(await t.pay(part, "cash"));
    expect([rest.state, rest.balance_cents]).toEqual(["paid", 0]);
  });

  it("open orders and the menu, from what the till last saw", async () => {
    const t = testTill();
    const fetchMenu = () => t.server.api.tillMenu();
    const menu = await t.layer.menu(fetchMenu);
    const onServer = await t.place([dosa("L1")], { table: "7" });
    t.layer.remember(onServer);
    await tick();

    t.server.mode = "network";
    const offline = await t.place([lassi("L2")], { table: "8" });
    const list = await t.layer.openOrders(() => t.server.api.openOrders());
    expect(list.map((o) => [o.id, o.table_label])).toEqual([
      [offline.id, "8"],
      [onServer.id, "7"],
    ]);
    const fetchOrder = vi.fn(() => t.server.api.getOrder(TILL.token, onServer.id));
    expect((await t.layer.openOrder(onServer.id, fetchOrder)).id).toBe(onServer.id);
    expect(fetchOrder).not.toHaveBeenCalled(); // offline: straight from the till
    await expect(t.layer.openOrder("O-unknown", fetchOrder)).rejects.toThrow(NOT_SAVED_HERE);
    expect(await t.layer.menu(fetchMenu)).toEqual(menu);
  });
});

describe("a till made ready as soon as offline working is on", () => {
  // What the order screen was already showing when the switch was turned on.
  const MENU = {
    timezone: "Australia/Brisbane",
    items: [{ id: "I1", name: "Masala Dosa" }],
    groups: [],
  } as unknown as TillMenu;
  const FLOOR: TableStatus[] = [
    { id: "T7", location_id: TILL.locationId, label: "7", area: null, seats: 4, orders: [] },
  ];
  /** The same till after a page reload: a new layer over what is saved on the device. */
  const reload = (t: TestTill) => testTill({ server: t.server, store: t.store, tag: "B" });
  const never = () => Promise.resolve([]);

  it("keeps the menu already on screen, so a reload without the server still shows it", async () => {
    const t = testTill();
    t.layer.prepare(MENU, never);
    await tick();
    t.server.mode = 500; // the API is down behind the web server's proxy
    await ringUpOffline(t, "L1");

    const after = reload(t);
    expect(await after.layer.menu(() => after.server.api.tillMenu())).toEqual(MENU);
    expect(after.layer.status().online).toBe(false);
  });

  it("keeps that menu even when the server was already away at switch-on", async () => {
    const t = testTill();
    t.server.mode = "network";
    t.layer.prepare(MENU, () => t.layer.tables(() => Promise.reject(bare(500))));
    await tick();
    expect(t.layer.status().online).toBe(false); // and it has found out it is offline
    expect(await reload(t).layer.menu(() => t.server.api.tillMenu())).toEqual(MENU);
  });

  it("learns the tables then, once, so the tables view works offline from the start", async () => {
    const t = testTill();
    const fetchTables = vi.fn(() => Promise.resolve(FLOOR));
    const loadTables = vi.fn(() => t.layer.tables(fetchTables));
    t.layer.prepare(MENU, loadTables);
    await tick();
    expect(fetchTables).toHaveBeenCalledTimes(1);
    // The menu is refreshed every few minutes: the tables are not fetched again for that.
    t.layer.prepare({ ...MENU }, loadTables);
    await tick();
    expect(loadTables).toHaveBeenCalledTimes(1);

    t.server.mode = "network";
    const seated = await t.place([dosa("L1")], { table: "7" });
    const floor = await reload(t).layer.tables(() => Promise.reject(bare(500)));
    expect(floor.map((f) => [f.label, f.orders.map((o) => o.id)])).toEqual([["7", [seated.id]]]);
  });

  it("without any of that, says in plain words that the menu and the tables aren't saved yet", async () => {
    const t = testTill();
    t.server.mode = 500;
    const noMenu = await refusal(t.layer.menu(() => t.server.api.tillMenu()));
    expect([noMenu.code, noMenu.detail]).toEqual(["needs_server", NO_MENU]);
    expect(NO_MENU).toBe("This till hasn't saved the menu yet. It will show as soon as the server is back.");
    expect((await refusal(t.layer.tables(() => Promise.reject(bare(500))))).detail).toBe(NO_FLOOR);
    // An error the server itself gave is shown as the server gave it.
    t.server.mode = "up";
    const own = new ApiError(500, "internal_error", "Something went wrong on the server.");
    expect(await refusal(t.layer.menu(() => Promise.reject(own)))).toBe(own);
  });
});

describe("a server-only action on an order with saved changes", () => {
  it("waits until they have reached the server", async () => {
    const t = testTill();
    t.server.mode = "network";
    const placed = await t.place([dosa("L1")]);
    const sent = queuedOrder(await t.kitchen(placed));
    // The server is back but the kitchen printer is off: the order is there, its ticket isn't.
    t.server.mode = "up";
    const printerOff = () => new ApiError(503, "printer_unavailable", "The kitchen printer isn't answering.");
    t.server.kitchenFault = printerOff();
    await t.layer.syncNow();
    expect(t.layer.status().online).toBe(true);
    const held = waiting(t.layer.status());
    expect(held.map((e) => [e.kind, e.code])).toEqual([["kitchen", "printer_unavailable"]]);

    t.server.kitchenFault = printerOff();
    const wait = await refusal(t.voidOrder(sent));
    expect([wait.status, wait.code, wait.detail]).toEqual([409, "sync_pending", SYNC_PENDING]);
    // Cash is still taken: it goes behind the ticket and reaches the server all the same.
    t.server.kitchenFault = printerOff();
    await t.pay(sent, "cash");
    t.server.kitchenFault = printerOff();
    await t.layer.syncNow();
    expect(t.server.orders.get(placed.id)?.state).toBe("paid");
    expect(waiting(t.layer.status()).map((e) => e.kind)).toEqual(["kitchen"]);

    // Staff stop the ticket: the order shows as the server has it, nothing sent to the kitchen.
    const told: string[][] = [];
    t.layer.onOrders((ids) => told.push(ids));
    await t.layer.discard(held[0].event.event_id);
    expect(t.layer.status().entries).toEqual([]);
    expect((await t.layer.localOrder(placed.id))?.unsent_lines).toBe(1);
    expect(told).toEqual([[placed.id]]);
    expect(t.server.tickets).toEqual([]);
  });
});

describe("when the till can't save on the device", () => {
  it("says the action was NOT taken, and takes the very same one on the next tap", async () => {
    const store = new MemoryStore();
    const t = testTill({ store });
    t.server.mode = "network";
    const record = store.record.bind(store);
    store.record = async () => {
      throw new Error("QuotaExceededError");
    };
    const no = await refusal(t.place([dosa("L1")]));
    expect([no.code, no.detail]).toEqual(["not_saved", NOT_SAVED]);
    const held = t.pending.place.current;
    expect(held).not.toBeNull();
    expect(await store.entries()).toEqual([]);

    store.record = record;
    const placed = await t.place([lassi("ignored: the held body is resent")]);
    expect(placed.id).toBe(held?.order_id);
    expect(placed.lines.map((l) => l.id)).toEqual(["L1"]);
    expect((await store.entries()).map((e) => e.event.event_id)).toEqual([held?.event_id]);
  });

  it("falls back to the plain routes when the store can't even be read", async () => {
    const store = new MemoryStore();
    const t = testTill({ store });
    const order = await t.place([dosa("L1")]);
    store.entries = async () => {
      throw new Error("InvalidStateError");
    };
    const payment = await t.pay(order, "cash");
    expect(payment).toMatchObject({ order_state: "paid" });
  });
});

describe("the till's copy of an order", () => {
  it("is unchanged by being remembered again after every action, as the screen does", async () => {
    const t = testTill();
    t.server.mode = "network";
    // The order screen hands the layer the order it shows whenever that changes, including
    // when what it shows is the till's own answer to an action saved offline.
    const shown = async (order: OrderResponse) => {
      t.layer.remember(order);
      await tick();
      expect(await t.layer.localOrder(order.id)).toEqual(order);
      return order;
    };
    let order = await shown(await t.place([...thali("A"), dosa("B1"), lassi("B2")]));
    order = await shown(await t.add(order, thali("C", 1)));
    order = await shown(await t.remove(order, order.lines.find((l) => l.id === "B2")!));
    order = await shown(await t.adjust(order, "surcharge"));
    order = await shown(queuedOrder(await t.kitchen(order)));
    order = await shown(queuedOrder(await t.pay(order, "cash", 2000, 100)));
    order = await shown(queuedOrder(await t.pay(order, "cash")));
    expect([order.state, order.balance_cents, order.payments.length, order.adjustments.length]).toEqual([
      "paid", 0, 2, 1,
    ]);
    expect(order.lines.filter((l) => !l.removed)).toHaveLength(9);

    // And the server ends up with exactly that order.
    t.server.mode = "up";
    await t.layer.syncNow();
    expect(t.server.orders.get(order.id)).toEqual(await t.layer.localOrder(order.id));
    expect(t.server.orders.get(order.id)).toMatchObject({
      state: "paid",
      total_cents: order.total_cents,
      balance_cents: 0,
    });
  });

  it("is not replaced by an older one from the screen", async () => {
    const t = testTill();
    const shown = await t.place([dosa("L1")]);
    t.layer.remember(shown);
    await tick();
    // Another till added a lassi; this till pulled it.
    const newer = await t.server.api.addLines(TILL.token, shown.id, {
      event_id: "E-other",
      seq: 50,
      lines: [lassi("L2")],
    });
    await t.layer.sync.remember(newer);
    expect(knowsMore(newer, shown)).toBe(true);
    expect(knowsMore(shown, newer)).toBe(false);
    t.layer.remember(shown); // the screen still has the old copy
    await tick();
    expect((await t.layer.localOrder(shown.id))?.lines.map((l) => l.id)).toEqual(["L1", "L2"]);
  });
});
