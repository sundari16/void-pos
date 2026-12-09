// TypeScript mirrors of the backend schemas (src/void_pos/api/schemas.py).
// Only the shapes the POS uses are modelled here.

export interface MenuItem {
  id: string;
  location_id: string;
  name: string;
  kitchen_name: string | null;
  category: string | null;
  base_price_cents: number;
  tax_rate: number;
  is_available: boolean;
  /** Daily window in local time, "HH:MM:SS"; past midnight when to < from. */
  available_from: string | null;
  available_to: string | null;
}

export interface TillMenuItem extends MenuItem {
  modifier_group_ids: string[];
  available_now: boolean;
}

export interface Modifier {
  id: string;
  group_id: string;
  name: string;
  kitchen_name: string | null;
  price_delta_cents: number;
  /** Nested modifiers: the groups this modifier opens once it is chosen (Butter Chicken
   *  opens "Spice level"). */
  modifier_group_ids?: string[];
  /** Those groups in full, filled in by groupsFor() when the modifier opens any. */
  groups?: ModifierGroup[];
}

export interface ModifierGroup {
  id: string;
  location_id: string;
  name: string;
  min_select: number;
  max_select: number | null;
  available_from: string | null;
  available_to: string | null;
  modifiers: Modifier[];
  available_now: boolean;
}

/** GET /locations/{id}/menu: everything the till needs to ring up an order. */
export interface TillMenu {
  location_id: string;
  timezone: string;
  local_time: string;
  items: TillMenuItem[];
  modifier_groups: ModifierGroup[];
}

/** One order line. A modifier is a child line pointing at its item via parent_line_id;
 *  a modifier's own choice (a sub-modifier) points at that modifier's line. */
export interface LineIn {
  id: string;
  parent_line_id?: string | null;
  menu_item_id?: string | null;
  modifier_id?: string | null;
  quantity: number;
  name_snapshot: string;
  kitchen_name_snapshot?: string | null;
  unit_price_cents: number;
  tax_rate_snapshot?: number;
  category_snapshot?: string | null;
  /** Dine-in: set on item lines only; a modifier follows its item. */
  seat_number?: number | null;
  course_number?: number | null;
}

/** The ids a till mints for one change; a retry sends the same ones. */
export interface CommandIn {
  event_id: string;
  seq: number;
  occurred_at?: string | null;
}

export interface PlaceOrderRequest extends CommandIn {
  order_id: string;
  order_number: number;
  channel: "pos" | "voice" | "qr" | "web" | "aggregator";
  fulfillment: string;
  customer_id?: string | null;
  business_date?: string | null;
  table_label?: string | null;
  /** A delivery-app order: the customer's name, shown to the kitchen. */
  customer_note?: string | null;
  lines: LineIn[];
}

/** More items for a placed order. */
export interface AddLinesRequest extends CommandIn {
  lines: LineIn[];
}

/** A line of a placed order, as the server has it. */
export interface OrderLineOut {
  id: string;
  parent_line_id: string | null;
  menu_item_id: string | null;
  modifier_id: string | null;
  quantity: number;
  name: string;
  kitchen_name: string | null;
  unit_price_cents: number;
  tax_rate: number;
  category: string | null;
  seat_number: number | null;
  course_number: number | null;
  /** The kitchen has it. */
  sent: boolean;
  /** Taken off the order; left out of every total. */
  removed: boolean;
}

export interface PaymentOut {
  payment_id: string;
  provider: string;
  external_ref: string | null;
  /** Toward the order. */
  amount_cents: number;
  tip_cents: number;
  currency: string;
  status: string;
}

export interface AdjustmentOut {
  id: string;
  kind: "discount" | "surcharge";
  basis: "percent" | "amount";
  /** Basis points (1000 = 10%), or cents. */
  value: number;
  label: string | null;
  /** What it comes to now: negative for a discount. */
  amount_cents: number;
}

export interface RefundOut {
  refund_id: string;
  payment_id: string;
  amount_cents: number;
  reason: string;
  provider: string;
  external_ref: string | null;
}

/** The delivery platform an order was settled under, and the platform's order code. */
export interface DeliveryApp {
  platform: "uber_eats" | "doordash" | "menulog";
  label: string;
  code: string;
}

/** An order in a list (GET /locations/{id}/orders). */
export interface OrderSummary {
  id: string;
  order_number: number;
  state: string;
  fulfillment: string;
  table_label: string | null;
  business_date: string;
  created_at: string;
  /** The items, before discounts and surcharges. */
  subtotal_cents: number;
  total_cents: number;
  gst_cents: number;
  balance_cents: number;
  tips_cents: number;
  refunded_cents: number;
  unsent_lines: number;
  /** Set once the order is settled as paid by a delivery platform. */
  delivery_app?: DeliveryApp | null;
}

/** A table in the venue's layout. Its id is what the table's QR code carries. */
export interface DiningTable {
  id: string;
  location_id: string;
  /** "12", "Patio 3": what orders at the table carry as their table label. */
  label: string;
  area: string | null;
  seats: number | null;
}

/** A table on the floor view (GET /locations/{id}/tables), with its unsettled orders. */
export interface TableStatus extends DiningTable {
  orders: OrderSummary[];
}

/** The whole order (place, add items, read). */
export interface OrderResponse extends OrderSummary {
  lines: OrderLineOut[];
  adjustments: AdjustmentOut[];
  payments: PaymentOut[];
  refunds: RefundOut[];
  replayed: boolean;
}

export interface RemoveLinesRequest extends CommandIn {
  line_ids: string[];
  reason: string;
  manager_pin?: string | null;
}

export interface AdjustRequest extends CommandIn {
  id: string;
  kind: "discount" | "surcharge";
  basis: "percent" | "amount";
  value: number;
  label?: string | null;
  manager_pin?: string | null;
}

export interface RefundRequest extends CommandIn {
  refund_id: string;
  payment_id: string;
  amount_cents: number;
  reason: string;
  /** The card terminal's refund reference, for a card-on-terminal payment. */
  external_ref?: string | null;
  manager_pin?: string | null;
}

export interface KitchenResponse {
  order_id: string;
  state: string;
  printed: boolean;
  ticket_bytes: number;
  /** Lines the kitchen hadn't had; 0 means the ticket was a reprint. */
  lines_sent: number;
  replayed: boolean;
}

export interface KitchenLine {
  id: string;
  /** The kitchen-facing name when the item has one. */
  name: string;
  quantity: number;
  seat_number: number | null;
  course_number: number | null;
  /** A modifier's own choices follow it with depth 2; a plain modifier has no depth. */
  modifiers: { name: string; quantity: number; depth?: number }[];
}

/** An order's lines waiting in the kitchen, as the kitchen screen shows them. */
export interface KitchenTicket {
  order_id: string;
  order_number: number;
  channel: string;
  fulfillment: string;
  table_label: string | null;
  customer_note: string | null;
  delivery_app?: DeliveryApp | null;
  /** When the longest-waiting line reached the kitchen. */
  sent_at: string;
  /** More items for an order the kitchen already finished part of. */
  added: boolean;
  lines: KitchenLine[];
}

export interface ReadyResponse {
  order_id: string;
  /** 0: nothing was waiting (another screen marked it first). */
  lines_ready: number;
  replayed: boolean;
}

export interface VoidRequest extends CommandIn {
  reason: string;
  /** Needed once the venue has a manager. */
  manager_pin?: string | null;
}

export interface AvailabilityRequest {
  is_available: boolean;
  manager_pin?: string | null;
}

export interface ReceiptOut {
  title: string;
  venue_name: string;
  address: string | null;
  phone: string | null;
  abn: string | null;
  order_number: number;
  table_label: string | null;
  ordered_at: string;
  printed_at: string;
  /** depth 2 marks a modifier's own choice (a sub-modifier); otherwise it is left out. */
  lines: {
    quantity: number;
    name: string;
    amount_cents: number;
    is_modifier: boolean;
    depth?: number;
  }[];
  total_cents: number;
  gst_cents: number;
  payments: { label: string; amount_cents: number; reference: string | null }[];
  balance_cents: number;
  subtotal_cents: number | null;
  adjustments: { quantity: number; name: string; amount_cents: number; is_modifier: boolean }[];
  refunds: { label: string; amount_cents: number; reference: string | null }[];
  voided: boolean;
  footer: string | null;
}

export interface VoidResponse {
  order_id: string;
  state: string;
  printed: boolean;
  replayed: boolean;
}

export interface StripeIntentOut {
  payment_intent_id: string;
  client_secret: string;
  publishable_key: string;
}

export interface StripeConfigOut {
  enabled: boolean;
  publishable_key: string | null;
}

export interface PayRequest extends CommandIn {
  payment_id: string;
  method: "cash" | "external" | "stripe" | "delivery_app";
  /** For method delivery_app: the platform that took the payment; external_ref is its order code. */
  platform?: DeliveryApp["platform"] | null;
  /** For a card taken through Stripe: the payment intent it went through on. */
  stripe_payment_intent_id?: string | null;
  external_ref?: string | null;
  amount_cents?: number | null;
  /** On top of the amount; not part of sales. */
  tip_cents?: number;
  currency?: string;
}

export interface PaymentResponse {
  order_id: string;
  payment_id: string;
  provider: string;
  amount_cents: number;
  tip_cents: number;
  currency: string;
  status: string;
  order_state: string;
  /** Still owing after this payment; the order is paid at 0. */
  balance_cents: number;
  replayed: boolean;
}

export interface DeviceOut {
  id: string;
  location_id: string;
  name: string;
  order_number_start: number;
  order_number_end: number;
  last_seq: number;
  paired: boolean;
  paired_at: string | null;
  revoked_at: string | null;
}

export interface LocationOut {
  id: string;
  org_id: string;
  name: string;
  timezone: string;
  /** The public-holiday surcharge the till offers (1500 = 15%). */
  holiday_surcharge_bp?: number | null;
}

export interface DeviceSession {
  device: DeviceOut;
  location: LocationOut;
  next_order_number: number;
}

export interface PairResponse extends DeviceSession {
  token: string;
}

/** One event in the device sync log (POST /sync/push, GET /sync/pull). */
export interface SyncEvent {
  event_id: string;
  device_id: string;
  seq: number;
  location_id: string;
  /** "YYYY-MM-DD" in the location's timezone. */
  business_date: string;
  /** ISO 8601 with a timezone. */
  occurred_at: string;
  type: string;
  payload: Record<string, unknown>;
}

/** What the server did with one pushed event. */
export interface SyncAck {
  event_id: string;
  status: "applied" | "duplicate" | "conflict" | "ignored" | "rejected";
  detail: string | null;
  /** Set on rejected: seq_conflict, order_number_used, invalid_payload, ... */
  code: string | null;
}

export interface PullResponse {
  events: SyncEvent[];
  next_cursor: string | null;
  has_more: boolean;
}

export interface Closeout {
  location_id: string;
  business_date: string;
  generated_at: string;
  orders: {
    total: number;
    open: number;
    sent: number;
    paid: number;
    voided: number;
    refunded: number;
  };
  gross_sales_cents: number;
  paid_sales_cents: number;
  gst_cents: number;
  sales_ex_gst_cents: number;
  discounts_cents: number;
  surcharges_cents: number;
  open_balance_cents: number;
  tips_cents: number;
  tips_by_provider: Record<string, number>;
  refunds_cents: number;
  refunds_by_provider: Record<string, number>;
  refund_gst_cents: number;
  net_sales_cents: number;
  net_gst_cents: number;
  payments_by_provider: Record<string, number>;
  revenue_by_class_cents: Record<string, number>;
}
