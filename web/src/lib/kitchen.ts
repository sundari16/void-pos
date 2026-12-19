// The kitchen screen's rules: how long a ticket has waited, how to head it, and which
// tickets are new since the last look.

import type { KitchenTicket } from "./types";

/** Whole minutes a ticket has waited; never negative when the clocks disagree. */
export function waitMinutes(sentAt: string, now: number): number {
  return Math.max(0, Math.floor((now - Date.parse(sentAt)) / 60_000));
}

export type Urgency = "fresh" | "due" | "late";

/** A ticket is due from 10 minutes and late from 20. */
export function urgency(minutes: number): Urgency {
  if (minutes >= 20) return "late";
  return minutes >= 10 ? "due" : "fresh";
}

/** Where the food goes: the delivery app's order code, the table when there is one, else
 *  how it leaves. */
export function destination(
  ticket: Pick<KitchenTicket, "table_label" | "fulfillment" | "delivery_app">,
): string {
  if (ticket.delivery_app) return `Order ${ticket.delivery_app.code}`;
  if (ticket.table_label) return `Table ${ticket.table_label}`;
  if (ticket.fulfillment === "delivery") return "Delivery";
  return ticket.fulfillment === "pickup" ? "Takeaway" : "Dine in";
}

const SOURCES: Record<string, string> = {
  web: "Online",
  voice: "Phone",
  qr: "QR",
  aggregator: "Delivery app",
};

/** Where an order came from when it wasn't rung up at a till; null for the till. */
export function sourceLabel(channel: string): string | null {
  return SOURCES[channel] ?? null;
}

/** Orders on screen now that weren't at the last look: these ring the bell. An order
 *  that left the screen and comes back with more items counts as new. */
export function newTickets(before: ReadonlySet<string>, tickets: KitchenTicket[]): string[] {
  return tickets.map((ticket) => ticket.order_id).filter((id) => !before.has(id));
}
