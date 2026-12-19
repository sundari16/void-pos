// What the order screen calls. With offline working switched off (the default) each of these
// is the plain call it replaced: the same route, the same answer, the same error, and
// nothing kept on the device. With it switched on, the call goes through the till's offline
// layer (offlineTill.ts).

import { runCommand, type RunOptions } from "../commands";
import type {
  CommandIn,
  OrderResponse,
  OrderSummary,
  TableStatus,
  TillMenu,
} from "../types";
import type { OfflineTill } from "./offlineTill";
import type { Plan } from "./plans";

/** Where the till's offline layer is right now. */
export interface Gate {
  /** The layer; null when offline working is off (or can't be used here); undefined while
   *  it is still being opened. */
  peek(): OfflineTill | null | undefined;
  /** Resolves once that is known. */
  ready(): Promise<OfflineTill | null>;
}

export interface OfflineActions {
  /** Run a till command (commands.ts), saving it on the till as `plan` says when the server
   *  can't be reached. */
  run<B extends CommandIn, R, Q = never>(
    o: RunOptions<B, R>,
    plan?: Plan<NoInfer<B>, Q>,
  ): Promise<R | Q>;
  /** Something only the server can do: refused, saying `refusal`, while offline. */
  direct<T>(refusal: string, call: () => Promise<T>, orderId?: string): Promise<T>;
  menu(fetch: () => Promise<TillMenu>): Promise<TillMenu>;
  openOrders(fetch: () => Promise<OrderSummary[]>): Promise<OrderSummary[]>;
  tables(fetch: () => Promise<TableStatus[]>): Promise<TableStatus[]>;
  openOrder(orderId: string, fetch: () => Promise<OrderResponse>): Promise<OrderResponse>;
  /** Keep the order on the till to carry on with offline. */
  remember(order: OrderResponse): void;
  /** Make the till ready to carry on without the server: keep the menu the screen is
   *  showing, and load the tables (with `loadTables`) if the till has never seen them. */
  prepare(menu: TillMenu, loadTables: () => Promise<unknown>): void;
  /** The till's own copy of an order, if it has one. */
  localOrder(orderId: string): Promise<OrderResponse | null>;
}

export function offlineActions(gate: Gate): OfflineActions {
  /** Straight through when the layer is off; through the layer when it is on. */
  function via<T>(plain: () => Promise<T>, layered: (till: OfflineTill) => Promise<T>): Promise<T> {
    const now = gate.peek();
    if (now === null) return plain();
    if (now) return layered(now);
    return gate.ready().then((till) => (till ? layered(till) : plain()));
  }
  return {
    run: (o, plan) =>
      via(
        () => runCommand(o),
        (till) => till.run(o, plan),
      ),
    direct: (refusal, call, orderId) => via(call, (till) => till.direct(refusal, call, orderId)),
    menu: (fetch) => via(fetch, (till) => till.menu(fetch)),
    openOrders: (fetch) => via(fetch, (till) => till.openOrders(fetch)),
    tables: (fetch) => via(fetch, (till) => till.tables(fetch)),
    openOrder: (orderId, fetch) => via(fetch, (till) => till.openOrder(orderId, fetch)),
    remember(order) {
      // Only ever keeps anything while the layer is on.
      const now = gate.peek();
      if (now) now.remember(order);
      else if (now === undefined) void gate.ready().then((till) => till?.remember(order));
    },
    prepare(menu, loadTables) {
      // Like remember: nothing is kept, and nothing is fetched, while the layer is off.
      const now = gate.peek();
      if (now) now.prepare(menu, loadTables);
      else if (now === undefined) void gate.ready().then((till) => till?.prepare(menu, loadTables));
    },
    localOrder: (orderId) =>
      via(
        () => Promise.resolve(null),
        (till) => till.localOrder(orderId),
      ),
  };
}

/** The actions with offline working off: every call goes straight through. */
export const PLAIN_ACTIONS: OfflineActions = offlineActions({
  peek: () => null,
  ready: () => Promise.resolve(null),
});
