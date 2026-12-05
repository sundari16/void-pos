// Marketing campaigns from the back office, and the public unsubscribe page's calls.
// Same patterns as adminApi.ts: errors come back as the shared ApiError.

import { ApiError } from "./api";
import { apiBase } from "./config";

type Fetch = (input: string, init?: RequestInit) => Promise<Response>;

export type Channel = "sms" | "email";
export type AudienceKind = "all" | "ordered_recent" | "lapsed" | "min_orders" | "min_points";

export interface MessageIn {
  location_id: string;
  channel: Channel;
  subject: string | null;
  body: string;
  audience_kind: AudienceKind;
  audience_value: number | null;
}

export interface SenderInfo {
  mode: string;
  /** False: nothing is really sent. */
  real: boolean;
  problem: string | null;
}

export interface Preview {
  count: number;
  sample: { to: string; subject: string | null; body: string } | null;
  sender: SenderInfo;
  link_base: string;
  /** False: unsubscribe links only work on the shop's own network. */
  link_public: boolean;
}

export interface TestSendResult {
  status: "sent" | "failed" | "skipped";
  detail: string | null;
  sender: SenderInfo;
}

export interface Campaign {
  id: string;
  location_id: string;
  channel: Channel;
  subject: string | null;
  body: string;
  audience_kind: AudienceKind;
  audience_value: number | null;
  status: "draft" | "sending" | "sent";
  sender: string | null;
  recipients_count: number;
  sent_count: number;
  failed_count: number;
  skipped_count: number;
  created_by: string;
  created_at: string;
  sent_at: string | null;
}

export interface Delivery {
  id: string;
  customer_id: string;
  customer_name: string | null;
  address: string;
  status: "sent" | "failed" | "skipped";
  detail: string | null;
  sent_at: string | null;
}

export interface CampaignDetail extends Campaign {
  deliveries: Delivery[];
}

export interface UnsubscribeInfo {
  business_name: string;
  subscribed: boolean;
}

async function toApiError(res: Response): Promise<ApiError> {
  try {
    const body = (await res.json()) as Record<string, unknown>;
    const detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body);
    const code = typeof body.code === "string" ? body.code : `http_${res.status}`;
    return new ApiError(res.status, code, detail, body);
  } catch {
    return new ApiError(res.status, `http_${res.status}`, res.statusText || "request failed");
  }
}

const enc = encodeURIComponent;

function requester(token: string | null, fetchImpl: Fetch, base: () => string) {
  return async function request<T>(
    path: string,
    opts: { method?: "GET" | "POST" | "PUT"; body?: unknown; query?: Record<string, string> } = {},
  ): Promise<T> {
    const headers: Record<string, string> = {};
    if (token) headers.Authorization = `Bearer ${token}`;
    if (opts.body !== undefined) headers["Content-Type"] = "application/json";
    const qs = opts.query ? `?${new URLSearchParams(opts.query)}` : "";
    let res: Response;
    try {
      res = await fetchImpl(`${base()}${path}${qs}`, {
        method: opts.method ?? "GET",
        headers,
        body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
      });
    } catch {
      throw new ApiError(0, "network_error", `can't reach the server at ${base()}`);
    }
    if (!res.ok) throw await toApiError(res);
    return (await res.json()) as T;
  };
}

export function createMarketingApi(
  token: string,
  fetchImpl: Fetch = (input, init) => fetch(input, init),
  base = () => apiBase(),
) {
  const request = requester(token, fetchImpl, base);
  return {
    preview(body: MessageIn): Promise<Preview> {
      return request("/marketing/preview", { method: "POST", body });
    },
    sendTest(body: Omit<MessageIn, "audience_kind" | "audience_value"> & { to: string }): Promise<TestSendResult> {
      return request("/marketing/test", { method: "POST", body });
    },
    saveDraft(body: MessageIn, campaignId?: string): Promise<Campaign> {
      return campaignId
        ? request(`/marketing/campaigns/${enc(campaignId)}`, { method: "PUT", body })
        : request("/marketing/campaigns", { method: "POST", body });
    },
    send(campaignId: string, expectedRecipients: number): Promise<CampaignDetail> {
      return request(`/marketing/campaigns/${enc(campaignId)}/send`, {
        method: "POST",
        body: { expected_recipients: expectedRecipients },
      });
    },
    campaigns(locationId: string): Promise<Campaign[]> {
      return request("/marketing/campaigns", { query: { location_id: locationId } });
    },
    campaign(campaignId: string): Promise<CampaignDetail> {
      return request(`/marketing/campaigns/${enc(campaignId)}`);
    },
    setOptIn(customerId: string, optIn: boolean): Promise<{ opt_in: boolean }> {
      return request(`/marketing/customers/${enc(customerId)}/opt-in`, {
        method: "PUT",
        body: { opt_in: optIn },
      });
    },
  };
}

export type MarketingApi = ReturnType<typeof createMarketingApi>;

/** The public unsubscribe page's calls: the token in the link is the only credential. */
export function createUnsubscribeApi(
  fetchImpl: Fetch = (input, init) => fetch(input, init),
  base = () => apiBase(),
) {
  const request = requester(null, fetchImpl, base);
  return {
    unsubscribe(token: string): Promise<UnsubscribeInfo> {
      return request(`/online/unsubscribe/${enc(token)}`, { method: "POST" });
    },
    undo(token: string): Promise<UnsubscribeInfo> {
      return request(`/online/unsubscribe/${enc(token)}/undo`, { method: "POST" });
    },
  };
}

// --- wording ------------------------------------------------------------------------

export const AUDIENCES: { kind: AudienceKind; label: string; unit: string | null }[] = [
  { kind: "all", label: "Everyone who opted in", unit: null },
  { kind: "ordered_recent", label: "Ordered in the last", unit: "days" },
  { kind: "lapsed", label: "Haven't ordered in the last", unit: "days" },
  { kind: "min_orders", label: "Have ordered at least", unit: "times" },
  { kind: "min_points", label: "Have at least", unit: "loyalty points" },
];

export function audienceText(kind: AudienceKind, value: number | null): string {
  switch (kind) {
    case "all":
      return "everyone who opted in";
    case "ordered_recent":
      return `customers who ordered in the last ${value ?? "?"} days`;
    case "lapsed":
      return `customers who haven't ordered in the last ${value ?? "?"} days`;
    case "min_orders":
      return `customers with at least ${value ?? "?"} orders`;
    case "min_points":
      return `customers with at least ${value ?? "?"} loyalty points`;
  }
}

/** The valid whole number for an audience's number box, or null when it isn't one. */
export function audienceValue(kind: AudienceKind, text: string): number | null {
  if (kind === "all") return null;
  const n = Number(text.trim());
  return Number.isInteger(n) && n >= 1 && n <= 1_000_000 ? n : null;
}

/** What the confirmation says: how many people, and whether anything really goes out. */
export function confirmText(count: number, channel: Channel, sender: SenderInfo): string {
  const people = `${count} ${count === 1 ? "person" : "people"}`;
  const kind = channel === "sms" ? "text message" : "email";
  if (!sender.real) {
    return `This will "send" a ${kind} to ${people}, but nothing is really sent: this shop is using the log-only sender, which just writes the messages to its log. To send for real, connect ${channel === "sms" ? "Twilio" : "SendGrid"}.`;
  }
  return `This will send a real ${kind} to ${people}. It can't be undone, and a campaign can only be sent once.`;
}

export const SMS_PART = 160;

export function smsParts(length: number): number {
  return length === 0 ? 0 : Math.ceil(length / SMS_PART);
}
