// What each of the web till's actions does when the server is out of reach: save it on the
// till to send later, or refuse it because only the server can do it.
//
// The till may take orders and cash on its own. Anything a manager approves with a PIN (a
// void, a discount, a refund, taking off an item the kitchen has), any card payment, and a
// delivery-app order (the server checks its code hasn't been keyed twice) wait for the
// server. The events themselves are built by the shared engine (events.ts).

import type {
  AddLinesRequest,
  AdjustRequest,
  CommandIn,
  OrderLineOut,
  OrderResponse,
  PayRequest,
  PlaceOrderRequest,
  RemoveLinesRequest,
  SyncEvent,
} from "../types";
import {
  addLinesEvent,
  adjustEvent,
  kitchenEvent,
  payEvent,
  placeEvent,
  removeAdjustmentEvent,
  removeLinesEvent,
  type TillIdentity,
} from "./events";
import type { OutboxEntry } from "./store";

/** Card payments are refused offline. The engine can queue a card taken on the venue's own
 *  terminal (the mobile till does); the web till doesn't, by decision: flip this to allow it. */
export const CARD_ON_TERMINAL_OFFLINE = false;

export const CARD_REFUSAL =
  "Card payments can't be recorded while the till is offline. Take cash, or record the card " +
  "payment once the till is back online.";

/** In place of the server's answer when an action was saved to send later: the order as
 *  this till now has it. */
export interface QueuedOrder {
  queued: true;
  order: OrderResponse;
}

/** What a plan needs from the till to save an action. */
export interface Recorder {
  identity: TillIdentity;
  record(
    kind: OutboxEntry["kind"],
    orderId: string | null,
    fallback: OrderResponse | null,
    build: (order: OrderResponse | null) => SyncEvent,
  ): Promise<OrderResponse>;
}

export interface Plan<B, Q> {
  /** The order the action changes; null when it places a new one. */
  orderId: string | null;
  /** What to call it when it can't be done offline: "Voiding an order". */
  what: string;
  /** Said instead of the usual "needs the server" line. */
  refusal?: string;
  /** Save it on the till to send later. Absent: it needs the server. */
  save?: (till: Recorder, body: B) => Promise<Q>;
}

const queued = async (order: Promise<OrderResponse>): Promise<QueuedOrder> => ({
  queued: true,
  order: await order,
});

export const queue = {
  place(): Plan<PlaceOrderRequest, OrderResponse> {
    return {
      orderId: null,
      what: "Placing an order",
      save: (till, body) => till.record("push", null, null, () => placeEvent(till.identity, body)),
    };
  },

  add(order: OrderResponse): Plan<AddLinesRequest, OrderResponse> {
    return {
      orderId: order.id,
      what: "Adding items",
      save: (till, body) =>
        till.record("push", order.id, order, (o) => addLinesEvent(till.identity, o ?? order, body)),
    };
  },

  /** Queued as a kitchen send: replayed through the send-to-kitchen route, which prints. */
  kitchen(order: OrderResponse): Plan<CommandIn, QueuedOrder> {
    return {
      orderId: order.id,
      what: "Sending to the kitchen",
      save: (till, body) =>
        queued(
          till.record("kitchen", order.id, order, (o) => kitchenEvent(till.identity, o ?? order, body)),
        ),
    };
  },

  /** Cash can be taken offline; a card or a delivery app's payment can't. */
  pay(order: OrderResponse, method: PayRequest["method"]): Plan<PayRequest, QueuedOrder> {
    if (method === "delivery_app") {
      return { orderId: order.id, what: "Settling a delivery-app order" };
    }
    if (method !== "cash" && !(method === "external" && CARD_ON_TERMINAL_OFFLINE)) {
      return { orderId: order.id, what: "A card payment", refusal: CARD_REFUSAL };
    }
    return {
      orderId: order.id,
      what: "Taking a payment",
      save: (till, body) =>
        queued(till.record("push", order.id, order, (o) => payEvent(till.identity, o ?? order, body))),
    };
  },

  /** An item the kitchen hasn't had can come off; one it has needs a manager and the server. */
  remove(order: OrderResponse, line: OrderLineOut): Plan<RemoveLinesRequest, OrderResponse> {
    if (line.sent) return { orderId: order.id, what: "Taking off an item the kitchen has" };
    return {
      orderId: order.id,
      what: "Taking off an item",
      save: (till, body) =>
        till.record("push", order.id, order, (o) => removeLinesEvent(till.identity, o ?? order, body)),
    };
  },

  /** A surcharge (the public-holiday rate) can go on; a discount needs a manager. */
  adjust(order: OrderResponse, kind: AdjustRequest["kind"]): Plan<AdjustRequest, OrderResponse> {
    if (kind === "discount") return { orderId: order.id, what: "A discount" };
    return {
      orderId: order.id,
      what: "Adding a surcharge",
      save: (till, body) =>
        till.record("push", order.id, order, (o) => adjustEvent(till.identity, o ?? order, body)),
    };
  },

  unadjust(order: OrderResponse, adjustmentId: string): Plan<CommandIn, OrderResponse> {
    return {
      orderId: order.id,
      what: "Taking off an adjustment",
      save: (till, body) =>
        till.record("push", order.id, order, (o) =>
          removeAdjustmentEvent(till.identity, o ?? order, adjustmentId, body),
        ),
    };
  },

  /** Something only the server can do (it checks a manager's PIN, a card, a duplicate). */
  server(order: OrderResponse | null, what: string): Plan<unknown, never> {
    return { orderId: order?.id ?? null, what };
  },
};
