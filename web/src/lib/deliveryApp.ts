// Delivery-app orders keyed into the till by hand (the tablet fallback): which platforms,
// what a cashier must type, and how the order is placed and settled.

import type {
  DeliveryApp,
  OrderSummary,
  PayRequest,
  PlaceOrderRequest,
} from "./types";

export type Platform = DeliveryApp["platform"];

export const PLATFORMS: { id: Platform; label: string }[] = [
  { id: "uber_eats", label: "Uber Eats" },
  { id: "doordash", label: "DoorDash" },
  { id: "menulog", label: "Menulog" },
];

export const MAX_CODE = 40; // the order's label holds 40 characters
export const MAX_CUSTOMER = 120;

export interface DeliveryAppDraft {
  platform: Platform;
  code: string;
  customer: string;
}

export function platformLabel(platform: Platform | string): string {
  return PLATFORMS.find((p) => p.id === platform)?.label ?? platform;
}

/** What the cashier typed, cleaned up, or an error to show. */
export function deliveryAppDraft(
  platform: Platform | null,
  code: string,
  customer: string,
): { draft: DeliveryAppDraft } | { error: string } {
  if (!platform) return { error: "Pick the delivery app." };
  const cleaned = code.trim().replace(/\s+/g, " ");
  if (!cleaned)
    return { error: "Type the order code shown on the app's tablet." };
  if (cleaned.length > MAX_CODE)
    return { error: "That order code is too long." };
  return {
    draft: {
      platform,
      code: cleaned,
      customer: customer.trim().slice(0, MAX_CUSTOMER),
    },
  };
}

/** The fields that make a placed order a delivery-app order. */
export function placeFields(
  app: DeliveryAppDraft,
): Pick<
  PlaceOrderRequest,
  "channel" | "fulfillment" | "table_label" | "customer_note"
> {
  return {
    channel: "aggregator",
    fulfillment: "delivery",
    table_label: app.code,
    customer_note: app.customer || null,
  };
}

/** Settling it: paid in full by the platform, no cash or card. */
export function payFields(
  app: DeliveryAppDraft,
  amountCents: number,
): Pick<
  PayRequest,
  "method" | "platform" | "external_ref" | "amount_cents" | "tip_cents"
> {
  return {
    method: "delivery_app",
    platform: app.platform,
    external_ref: app.code,
    amount_cents: amountCents,
    tip_cents: 0,
  };
}

/** The heading of an order on the till: the platform and code, else its table. */
export function orderHeading(
  order: Pick<OrderSummary, "table_label" | "delivery_app">,
): string {
  if (order.delivery_app)
    return `${order.delivery_app.label} ${order.delivery_app.code}`;
  return order.table_label ? `Table ${order.table_label}` : "Order";
}
