// Fixtures for the web till's offline tests (not used by the app): a stand-in server that
// can be taken away and brought back, and a till that drives the offline layer the way the
// order screen does (web/src/app/page.tsx).
//
// The stand-in server keeps an event log keyed by event id, as the real one does, so an
// event that arrives twice (by its route, by a push, or by both) is recorded once. It
// projects orders with the till's own projection: these tests are about queueing and
// replay. That the till's arithmetic equals the real server's is pinned separately
// (offlineFixture.test.ts and tests/test_offline_till_fixture.py share one fixture).

import { ApiError } from "../api";
import type { Pending } from "../commands";
import type {
  AddLinesRequest,
  AdjustRequest,
  CommandIn,
  DeviceSession,
  KitchenResponse,
  LineIn,
  OrderLineOut,
  OrderResponse,
  OrderSummary,
  PaymentResponse,
  PayRequest,
  PlaceOrderRequest,
  PullResponse,
  RemoveLinesRequest,
  SyncAck,
  SyncEvent,
  TillMenu,
  VoidRequest,
  VoidResponse,
} from "../types";
import {
  addLinesEvent,
  adjustEvent,
  businessDate,
  kitchenEvent,
  payEvent,
  placeEvent,
  removeLinesEvent,
} from "./events";
import type { OfflineActions } from "./actions";
import { OfflineTill, type OfflineDeps } from "./offlineTill";
import { queue, REFUSED, type QueuedOrder } from "./plans";
import { applyEvent, orderIdOf, summaryOf } from "./projection";
import { MemoryStore, type TillStore } from "./store";
import { idMaker, TILL } from "./testkit";

export const NETWORK = () => new ApiError(0, "network_error", "can't reach the server at /api");
/** What the API client makes of an answer with no error code of the API's own. */
export const bare = (status: number) => new ApiError(status, `http_${status}`, "request failed");

type Outage = "up" | "network" | 502 | 503 | 504 | 500;

export class FakeServer {
  /** Every event recorded, by event id, in the order it arrived. */
  readonly log = new Map<string, SyncEvent>();
  readonly orders = new Map<string, OrderResponse>();
  /** One entry per kitchen ticket that came out: "ORDER <id> <line ids>" or "REPRINT <id>". */
  readonly tickets: string[] = [];
  /** Every request that reached the server, as "route order-or-seqs". */
  readonly requests: string[] = [];
  mode: Outage = "up";
  /** Go away after this many more requests have been answered. */
  dieAfter: number | null = null;
  /** Record the next request but lose its answer on the way back. */
  loseNextAnswer = false;
  /** Answer the next kitchen send with this instead (a printer that is off). */
  kitchenFault: ApiError | null = null;
  /** Refuse a pushed event: return the ack's fields. */
  reject: (event: SyncEvent) => Partial<SyncAck> | null = () => null;
  menu: TillMenu = { timezone: "Australia/Brisbane", items: [], groups: [] } as unknown as TillMenu;

  private arrive(route: string): void {
    if (this.mode === "network") throw NETWORK();
    if (this.mode !== "up") throw bare(this.mode);
    if (this.dieAfter !== null) {
      if (this.dieAfter === 0) {
        this.mode = "network";
        this.dieAfter = null;
        throw NETWORK();
      }
      this.dieAfter -= 1;
    }
    this.requests.push(route);
  }

  private answer<T>(value: T): T {
    if (this.loseNextAnswer) {
      this.loseNextAnswer = false;
      throw NETWORK();
    }
    return value;
  }

  /** Record an event once; says whether it was already there. */
  private record(event: SyncEvent): { replayed: boolean; order: OrderResponse | null; status: string } {
    const orderId = orderIdOf(event) ?? "";
    if (this.log.has(event.event_id)) {
      return { replayed: true, order: this.orders.get(orderId) ?? null, status: "duplicate" };
    }
    const applied = applyEvent(this.orders.get(orderId) ?? null, event);
    this.log.set(event.event_id, event);
    if (applied.order) this.orders.set(orderId, applied.order);
    return { replayed: false, order: applied.order, status: applied.status };
  }

  private need(orderId: string): OrderResponse {
    const order = this.orders.get(orderId);
    if (!order) throw new ApiError(404, "not_found", "no such order");
    return order;
  }

  /** A command route: record its event (built as the server builds it) or replay it. */
  private command(
    route: string,
    orderId: string,
    body: CommandIn,
    build: (order: OrderResponse) => SyncEvent,
  ): { order: OrderResponse; replayed: boolean } {
    this.arrive(`${route} ${orderId}`);
    if (this.log.has(body.event_id)) {
      return this.answer({ order: this.need(orderId), replayed: true });
    }
    let event: SyncEvent;
    try {
      event = build(this.need(orderId));
    } catch (err) {
      // The engine's refusals stand in for the server's own 4xx.
      if (err instanceof ApiError && err.status === 0) throw new ApiError(409, err.code, err.detail);
      throw err;
    }
    const recorded = this.record(event);
    return this.answer({ order: recorded.order as OrderResponse, replayed: false });
  }

  readonly api = {
    placeOrder: async (_token: string, body: PlaceOrderRequest): Promise<OrderResponse> => {
      this.arrive(`place ${body.order_id}`);
      const { order, replayed } = this.record(placeEvent(TILL, body));
      return this.answer({ ...(order as OrderResponse), replayed });
    },
    addLines: async (_t: string, orderId: string, body: AddLinesRequest): Promise<OrderResponse> => {
      const done = this.command("add", orderId, body, (o) => addLinesEvent(TILL, o, body));
      return { ...done.order, replayed: done.replayed };
    },
    removeLines: async (_t: string, orderId: string, body: RemoveLinesRequest): Promise<OrderResponse> => {
      this.arrive(`remove ${orderId}`);
      const order = this.need(orderId);
      // The real server lets a manager's PIN take off a sent item; the engine's builder
      // (for the till on its own) doesn't, so build that event here.
      const event: SyncEvent = body.manager_pin
        ? {
            event_id: body.event_id,
            device_id: TILL.deviceId,
            seq: body.seq,
            location_id: TILL.locationId,
            business_date: order.business_date,
            occurred_at: body.occurred_at ?? new Date().toISOString(),
            type: "order.lines_removed",
            payload: { order_id: orderId, line_ids: body.line_ids, reason: body.reason },
          }
        : (() => {
            if (order.lines.some((l) => body.line_ids.includes(l.id) && l.sent)) {
              throw new ApiError(403, "manager_pin_required", "a manager's PIN is needed");
            }
            return removeLinesEvent(TILL, order, body);
          })();
      const { order: next, replayed } = this.record(event);
      return this.answer({ ...(next as OrderResponse), replayed });
    },
    adjust: async (_t: string, orderId: string, body: AdjustRequest): Promise<OrderResponse> => {
      if (body.kind === "discount" && !body.manager_pin) {
        this.arrive(`adjust ${orderId}`);
        throw new ApiError(403, "manager_pin_required", "a manager's PIN is needed");
      }
      const done = this.command("adjust", orderId, body, (o) => adjustEvent(TILL, o, body));
      return { ...done.order, replayed: done.replayed };
    },
    voidOrder: async (_t: string, orderId: string, body: VoidRequest): Promise<VoidResponse> => {
      this.arrive(`void ${orderId}`);
      if (!body.manager_pin) throw new ApiError(403, "manager_pin_required", "a manager's PIN is needed");
      const order = { ...this.need(orderId), state: "voided" };
      this.orders.set(orderId, order);
      return this.answer({ order_id: orderId, state: "voided", printed: false, replayed: false } as VoidResponse);
    },
    sendToKitchen: async (_t: string, orderId: string, body: CommandIn): Promise<KitchenResponse> => {
      this.arrive(`kitchen ${orderId}`);
      const before = this.need(orderId);
      if (this.log.has(body.event_id)) {
        return this.answer({ order_id: orderId, state: before.state, printed: false, ticket_bytes: 0, lines_sent: 0, replayed: true });
      }
      if (this.kitchenFault) {
        const fault = this.kitchenFault;
        this.kitchenFault = null;
        throw fault; // nothing is recorded when the ticket can't print
      }
      const event = kitchenEvent(TILL, before, body);
      const unsent = event.payload.line_ids as string[];
      this.tickets.push(unsent.length ? `ORDER ${orderId} ${unsent.join(",")}` : `REPRINT ${orderId}`);
      const { order } = this.record(event);
      return this.answer({
        order_id: orderId,
        state: (order as OrderResponse).state,
        printed: true,
        ticket_bytes: 64,
        lines_sent: unsent.length,
        replayed: false,
      });
    },
    payOrder: async (_t: string, orderId: string, body: PayRequest): Promise<PaymentResponse> => {
      const done = this.command("pay", orderId, body, (o) => {
        // The real server records a card through its own provider; the engine's builder
        // (for the till on its own) refuses Stripe, so the stand-in records it as cash does.
        return payEvent(TILL, o, body.method === "stripe" ? { ...body, method: "external" } : body);
      });
      const payment = done.order.payments.find((p) => p.payment_id === body.payment_id);
      if (!payment) throw new Error("the stand-in server lost a payment");
      return {
        order_id: orderId,
        payment_id: payment.payment_id,
        provider: payment.provider,
        amount_cents: payment.amount_cents,
        tip_cents: payment.tip_cents,
        currency: payment.currency,
        status: payment.status,
        order_state: done.order.state,
        balance_cents: done.order.balance_cents,
        replayed: done.replayed,
      };
    },
    getOrder: async (_t: string, orderId: string): Promise<OrderResponse> => {
      this.arrive(`get ${orderId}`);
      return this.answer({ ...this.need(orderId) });
    },
    openOrders: async (): Promise<OrderSummary[]> => {
      this.arrive("open-orders");
      return [...this.orders.values()]
        .filter((o) => o.state === "open" || o.state === "sent")
        .sort((a, b) => (a.id < b.id ? 1 : -1))
        .map(summaryOf);
    },
    tillMenu: async (): Promise<TillMenu> => {
      this.arrive("menu");
      return this.menu;
    },
    syncPush: async (_t: string, events: SyncEvent[]): Promise<{ acks: SyncAck[] }> => {
      this.arrive(`push ${events.map((e) => e.seq).join(",")}`);
      // The real server applies a batch in (occurred_at, event_id) order.
      const ordered = [...events].sort((a, b) =>
        a.occurred_at === b.occurred_at ? (a.event_id < b.event_id ? -1 : 1) : a.occurred_at < b.occurred_at ? -1 : 1,
      );
      const acks = new Map<string, SyncAck>();
      for (const event of ordered) {
        const refusal = this.log.has(event.event_id) ? null : this.reject(event);
        if (refusal) {
          acks.set(event.event_id, { event_id: event.event_id, status: "rejected", detail: "refused", code: "invalid_payload", ...refusal } as SyncAck);
          continue;
        }
        const { replayed, status } = this.record(event);
        acks.set(event.event_id, {
          event_id: event.event_id,
          status: replayed ? "duplicate" : status,
          detail: replayed ? "event already in the log" : null,
          code: null,
        } as SyncAck);
      }
      return this.answer({ acks: events.map((e) => acks.get(e.event_id) as SyncAck) });
    },
    syncPull: async (_t: string, cursor: string | null): Promise<PullResponse> => {
      this.arrive("pull");
      // The location's events after the cursor, whichever till they came from.
      const events = [...this.log.values()].slice(Number(cursor ?? 0));
      return { events, next_cursor: String(this.log.size), has_more: false };
    },
    me: async (): Promise<DeviceSession> => {
      this.arrive("me");
      const lastSeq = Math.max(0, ...[...this.log.values()].map((e) => e.seq));
      return { device: { last_seq: lastSeq }, next_order_number: 1001 } as DeviceSession;
    },
  };

  /** Every event of one type the server recorded. */
  events(type: string): SyncEvent[] {
    return [...this.log.values()].filter((e) => e.type === type);
  }
}

export const dish = (id: string, name: string, cents: number, quantity = 1, parent: string | null = null): LineIn => ({
  id,
  parent_line_id: parent,
  quantity,
  name_snapshot: name,
  unit_price_cents: cents,
  tax_rate_snapshot: 0.1,
  category_snapshot: parent ? null : "Mains",
});

export interface TestTill {
  server: FakeServer;
  store: TillStore;
  layer: OfflineTill;
  unauthorized: number;
  /** The bodies the order screen is holding until the server (or the till) confirms them. */
  pending: {
    place: Pending<PlaceOrderRequest>;
    add: Pending<AddLinesRequest>;
    kitchen: Pending<CommandIn>;
    pay: Pending<PayRequest>;
    remove: Pending<RemoveLinesRequest>;
    adjust: Pending<AdjustRequest>;
    void: Pending<VoidRequest>;
  };
  counters: { nextSeq: number; nextOrderNumber: number };
  /** How the offline layer (or the host that builds it) keeps this till's counters. */
  wiring: Pick<OfflineDeps, "seqAfter" | "orderNumberAfter" | "onUnauthorized" | "catchUp">;
  place(lines: LineIn[], opts?: { deliveryApp?: boolean; table?: string }): Promise<OrderResponse>;
  add(order: OrderResponse, lines: LineIn[]): Promise<OrderResponse>;
  kitchen(order: OrderResponse): Promise<KitchenResponse | QueuedOrder>;
  pay(
    order: OrderResponse,
    method: PayRequest["method"],
    amountCents?: number,
    tipCents?: number,
  ): Promise<PaymentResponse | QueuedOrder>;
  remove(order: OrderResponse, line: OrderLineOut): Promise<OrderResponse>;
  adjust(order: OrderResponse, kind: AdjustRequest["kind"]): Promise<OrderResponse>;
  voidOrder(order: OrderResponse): Promise<VoidResponse>;
}

export interface TestTillOptions {
  server?: FakeServer;
  store?: TillStore;
  counters?: { nextSeq: number; nextOrderNumber: number };
  /** Marks this session's ids, so a second session (after a reload) mints different ones,
   *  as the till's ULIDs always are. */
  tag?: string;
  /** Send the actions through this instead of the till's own layer (the host's actions). */
  run?: OfflineActions["run"];
  /** The business day orders are rung up on: today, as on the real till (which only carries
   *  today's and yesterday's orders), unless a test needs one fixed day. */
  businessDate?: string;
}

/** A till that drives the offline layer exactly as the order screen does. */
export function testTill(opts: TestTillOptions = {}): TestTill {
  const server = opts.server ?? new FakeServer();
  const store = opts.store ?? new MemoryStore();
  const counters = opts.counters ?? { nextSeq: 1, nextOrderNumber: 1001 };
  const tag = opts.tag ?? "";
  // Letters the server's ids allow (Crockford base32 has no I, L, O or U), so what a test
  // till saves could be pushed to the real server as it is.
  const eventId = idMaker(`E${tag}`);
  const orderIds = idMaker(`R${tag}`);
  const lineish = idMaker(`P${tag}`);
  const run: OfflineActions["run"] = opts.run ?? ((o, plan) => till.layer.run(o, plan));
  const ref = <B>(): Pending<B> => ({ current: null });
  const till: TestTill = {
    server,
    store,
    unauthorized: 0,
    counters,
    pending: { place: ref(), add: ref(), kitchen: ref(), pay: ref(), remove: ref(), adjust: ref(), void: ref() },
    layer: undefined as unknown as OfflineTill,
    wiring: undefined as unknown as TestTill["wiring"],
    place: (lines, o = {}) =>
      run(
        {
          ...common,
          pending: till.pending.place,
          build: (): PlaceOrderRequest => ({
            ...command(),
            order_id: orderIds(),
            order_number: counters.nextOrderNumber++,
            channel: o.deliveryApp ? "aggregator" : "pos",
            fulfillment: o.deliveryApp ? "delivery" : "dine_in",
            business_date: opts.businessDate ?? businessDate(TILL.timezone),
            table_label: o.table ?? null,
            lines,
          }),
          send: (body) => server.api.placeOrder(TILL.token, body),
        },
        queue.place(o.deliveryApp ?? false),
      ),
    add: (order, lines) =>
      run(
        {
          ...common,
          pending: till.pending.add,
          build: (): AddLinesRequest => ({ ...command(), lines }),
          send: (body) => server.api.addLines(TILL.token, order.id, body),
        },
        queue.add(order),
      ),
    kitchen: (order) =>
      run(
        {
          ...common,
          pending: till.pending.kitchen,
          build: command,
          send: (body) => server.api.sendToKitchen(TILL.token, order.id, body),
        },
        queue.kitchen(order),
      ),
    pay: (order, method, amountCents, tipCents = 0) =>
      run(
        {
          ...common,
          pending: till.pending.pay,
          build: (): PayRequest => ({
            ...command(),
            payment_id: lineish(),
            method,
            amount_cents: amountCents ?? order.balance_cents,
            tip_cents: tipCents,
            external_ref: method === "external" ? "APPR 1" : null,
          }),
          send: (body) => server.api.payOrder(TILL.token, order.id, body),
        },
        queue.pay(order, till.pending.pay.current?.method ?? method),
      ),
    remove: (order, line) =>
      run(
        {
          ...common,
          pending: till.pending.remove,
          build: (): RemoveLinesRequest => ({ ...command(), line_ids: [line.id], reason: "Changed mind", manager_pin: null }),
          send: (body) => server.api.removeLines(TILL.token, order.id, body),
        },
        queue.remove(order, line),
      ),
    adjust: (order, kind) =>
      run(
        {
          ...common,
          pending: till.pending.adjust,
          build: (): AdjustRequest => ({
            ...command(),
            id: lineish(),
            kind,
            basis: "percent",
            value: 1500,
            label: kind === "surcharge" ? "Public holiday" : "Regulars",
            manager_pin: null,
          }),
          send: (body) => server.api.adjust(TILL.token, order.id, body),
        },
        queue.adjust(order, kind),
      ),
    voidOrder: (order) =>
      run(
        {
          ...common,
          pending: till.pending.void,
          build: (): VoidRequest => ({ ...command(), reason: "Rang up by mistake", manager_pin: null }),
          send: (body) => server.api.voidOrder(TILL.token, order.id, body),
        },
        queue.server(order, REFUSED.voidOrder),
      ),
  };
  let clock = Date.parse("2026-12-19T02:00:00.000Z");
  const command = (): CommandIn => ({
    event_id: eventId(),
    seq: counters.nextSeq++,
    occurred_at: new Date((clock += 1000)).toISOString(),
  });
  const seqAfter = (lastSeq: number) => {
    counters.nextSeq = Math.max(counters.nextSeq, lastSeq + 1);
    return counters.nextSeq++;
  };
  const common = {
    seqAfter,
    onUnauthorized: () => {
      till.unauthorized += 1;
    },
  };
  till.wiring = {
    seqAfter,
    orderNumberAfter: (next) => {
      counters.nextOrderNumber = Math.max(counters.nextOrderNumber, next);
      return counters.nextOrderNumber++;
    },
    onUnauthorized: common.onUnauthorized,
    catchUp: (lastSeq, lastOrderNumber) => {
      counters.nextSeq = Math.max(counters.nextSeq, lastSeq + 1);
      counters.nextOrderNumber = Math.max(counters.nextOrderNumber, lastOrderNumber + 1);
    },
  };
  till.layer = new OfflineTill({ store, api: server.api, till: () => TILL, ...till.wiring });
  return till;
}

/** The error a promise rejects with (fails the test if it resolves). */
export async function refusal(promise: Promise<unknown>): Promise<ApiError> {
  try {
    await promise;
  } catch (err) {
    if (err instanceof ApiError) return err;
    throw err;
  }
  throw new Error("expected the action to be refused, but it went through");
}
