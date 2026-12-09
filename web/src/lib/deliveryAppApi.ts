// The one till call the delivery-app flow adds: is this platform order code still free today?

import { ApiError } from "./api";
import { apiBase } from "./config";
import type { Platform } from "./deliveryApp";

/** Resolves when the code can be keyed; rejects with the server's clear message if not. */
export async function checkDeliveryCode(
  token: string,
  locationId: string,
  platform: Platform,
  code: string,
  base: string = apiBase(),
): Promise<void> {
  const qs = new URLSearchParams({ platform, code });
  let res: Response;
  try {
    res = await fetch(
      `${base}/locations/${locationId}/delivery-app-orders/check?${qs}`,
      {
        headers: { Authorization: `Bearer ${token}` },
      },
    );
  } catch {
    throw new ApiError(0, "network_error", "can't reach the server");
  }
  if (res.ok) return;
  const body = (await res.json().catch(() => ({}))) as Record<string, unknown>;
  const detail = typeof body.detail === "string" ? body.detail : res.statusText;
  const code_ =
    typeof body.code === "string" ? body.code : `http_${res.status}`;
  throw new ApiError(res.status, code_, detail, body);
}
