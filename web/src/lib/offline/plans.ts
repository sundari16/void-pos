// What each of the web till's actions does when the server is out of reach: save it on the
// till to send later, or refuse it (saying why) because only the server can do it.
//
// The till may take orders and cash on its own. Anything a manager approves with a PIN (a
// void, a discount, a refund, taking off an item the kitchen has, marking a dish sold out),
// any card payment, the time clock, a receipt and a delivery-app order (the server checks its
// code hasn't been keyed twice) wait for the server. The events themselves are built by the
// shared engine (events.ts).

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

const LATER = "Try again once the till is back online.";
const PIN = "needs a manager's PIN, and only the server can check a PIN.";

/** What the till says when it refuses an action because it is offline. */
export const REFUSED = {
  card:
    "Card payments can't be taken while the till is offline. Take cash, or leave the order " +
    "open and take the card once the till is back online.",
  deliveryApp:
    "Delivery-app orders can't be keyed in while the till is offline: the server has to check " +
    `the app's order code hasn't been entered already. ${LATER}`,
  voidOrder: `Voiding an order ${PIN} ${LATER}`,
  discount: `A discount ${PIN} ${LATER}`,
  refund: `A refund ${PIN} ${LATER}`,
  removeSent: `Taking off an item the kitchen already has ${PIN} ${LATER}`,
  soldOut: `Marking a dish sold out, or putting it back on, ${PIN} ${LATER}`,
  clock:
    "Clocking in and out can't be done while the till is offline. Note the time, and clock " +
    "in or out once the till is back online.",
  receipt:
    "Receipts are made by the server, so one can't be shown or printed while the till is " +
    "offline. Print it once the till is back online.",
  reprint:
    "There is nothing new to send, and a reprint needs the server. A kitchen ticket already " +
    "saved on this till will print when the connection is back.",
} as const;

/** What the till says after a kitchen send was saved instead of printed. */
export const KITCHEN_SAVED =
  "Saved on this till. The kitchen ticket will print when the connection is back; until " +
  "then, tell the kitchen yourself.";

/** In place of the server's answer when an action was saved to send later: the order as
 *  this till now has it. */
export interface QueuedOrder {
  queued: true;
  order: OrderResponse;
}

/** Whether an answer is the till's own (the action was saved), not the server's. */
export function wasQueued(answer: unknown): answer is QueuedOrder {
  return typeof answer === "object" && answer !== null && (answer as QueuedOrder).queued === true;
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
  /** What to tell the cashier when it can't be done offline. */
  refusal: string;
  /** Save it on the till to send later. Absent: it needs the server. */
  save?: (till: Recorder, body: B) => Promise<Q>;
}

const queued = async (order: Promise<OrderResponse>): Promise<QueuedOrder> => ({
  queued: true,
  order: await order,
});

const needs = (what: string) => `${what} needs the server. ${LATER}`;

export const queue = {
  /** A new order is saved; one keyed in from a delivery app's tablet is not. */
  place(deliveryApp = false): Plan<PlaceOrderRequest, OrderResponse> {
    if (deliveryApp) return { orderId: null, refusal: REFUSED.deliveryApp };
    return {
      orderId: null,
      refusal: needs("Placing an order"),
      save: (till, body) => till.record("push", null, null, () => placeEvent(till.identity, body)),
    };
  },

  add(order: OrderResponse): Plan<AddLinesRequest, OrderResponse> {
    return {
      orderId: order.id,
      refusal: needs("Adding items"),
      save: (till, body) =>
        till.record("push", order.id, order, (o) => addLinesEvent(till.identity, o ?? order, body)),
    };
  },

  /** Queued as a kitchen send: replayed through the send-to-kitchen route, which prints.
   *  With nothing new to send it would only be a reprint, and that waits for the server (a
   *  saved reprint would come out later as a second ticket nobody asked for). */
  kitchen(order: OrderResponse): Plan<CommandIn, QueuedOrder> {
    if (order.unsent_lines === 0) return { orderId: order.id, refusal: REFUSED.reprint };
    return {
      orderId: order.id,
      refusal: needs("Sending to the kitchen"),
      save: (till, body) =>
        queued(
          till.record("kitchen", order.id, order, (o) => kitchenEvent(till.identity, o ?? order, body)),
        ),
    };
  },

  /** Cash can be taken offline; a card on the venue's terminal can't.
   *
   *  A Stripe payment, or a delivery app's, has no plan at all: by the time one gets here
   *  it is not a request that can be turned down. Stripe has already charged the customer's
   *  card (the till refuses to *start* a card payment offline, before the customer is asked:
   *  REFUSED.card where the card dialog opens), and a delivery app's order was accepted by
   *  the server a moment ago. So it goes to the server exactly as it always has: while the
   *  server is away it stays on the screen as unconfirmed, and the next tap sends the very
   *  same payment again. */
  pay(
    order: OrderResponse,
    method: PayRequest["method"],
  ): Plan<PayRequest, QueuedOrder> | undefined {
    if (method === "stripe" || method === "delivery_app") return undefined;
    if (method !== "cash") return { orderId: order.id, refusal: REFUSED.card };
    return {
      orderId: order.id,
      refusal: needs("Taking a payment"),
      save: (till, body) =>
        queued(till.record("push", order.id, order, (o) => payEvent(till.identity, o ?? order, body))),
    };
  },

  /** An item the kitchen hasn't had can come off; one it has needs a manager and the server. */
  remove(order: OrderResponse, line: OrderLineOut): Plan<RemoveLinesRequest, OrderResponse> {
    if (line.sent) return { orderId: order.id, refusal: REFUSED.removeSent };
    return {
      orderId: order.id,
      refusal: needs("Taking off an item"),
      save: (till, body) =>
        till.record("push", order.id, order, (o) => removeLinesEvent(till.identity, o ?? order, body)),
    };
  },

  /** A surcharge (the public-holiday rate) can go on; a discount needs a manager. */
  adjust(order: OrderResponse, kind: AdjustRequest["kind"]): Plan<AdjustRequest, OrderResponse> {
    if (kind === "discount") return { orderId: order.id, refusal: REFUSED.discount };
    return {
      orderId: order.id,
      refusal: needs("Adding a surcharge"),
      save: (till, body) =>
        till.record("push", order.id, order, (o) => adjustEvent(till.identity, o ?? order, body)),
    };
  },

  /** Taking a discount or surcharge back off needs no approval. */
  unadjust(order: OrderResponse, adjustmentId: string): Plan<CommandIn, OrderResponse> {
    return {
      orderId: order.id,
      refusal: needs("Taking off a discount or surcharge"),
      save: (till, body) =>
        till.record("push", order.id, order, (o) =>
          removeAdjustmentEvent(till.identity, o ?? order, adjustmentId, body),
        ),
    };
  },

  /** Something only the server can do (it checks a manager's PIN, a card, a duplicate). */
  server(order: OrderResponse | null, refusal: string): Plan<unknown, never> {
    return { orderId: order?.id ?? null, refusal };
  },
};
