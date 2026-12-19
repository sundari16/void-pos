// Telling "the server can't be reached" apart from "the server said no", and giving up on a
// request that hangs.
//
// The web till talks to the API through the web server that served it (/api is proxied), so
// an outage shows up in one of three ways:
//   - the request never gets an answer (the venue computer is off or restarting, the Wi-Fi
//     dropped): a network error, or the time limit below;
//   - a gateway in front of the API answers for it with 502, 503 or 504;
//   - the till's own web server answers for an API that is away. Next's proxy does that with
//     a bare 500 "Internal Server Error" (next/dist/server/lib/router-utils/proxy-request.js),
//     not a 502.
// In each case the Void POS API itself said nothing, so the till may carry on offline.
//
// An answer from the API always carries the API's own error `code`
// (src/void_pos/api/errors.py), its 5xx included: "the kitchen printer isn't answering" is a
// 503 with `printer_unavailable`, and an unexpected failure is a 500 with `internal_error`.
// That is the server speaking, never an outage, and the till shows it as it always has. A
// 4xx is never an outage, whoever sent it.

import { ApiError } from "../api";

/** How long an order-screen request may take while offline working is on. Longer than the
 *  server waits for a kitchen printer (5 s each), so a slow printer isn't taken for an outage. */
export const REQUEST_TIMEOUT_MS = 15_000;
/** Sync requests carry whole batches: give them longer. */
export const SYNC_TIMEOUT_MS = 30_000;

/** The request got no answer from the Void POS API: a network error (or the time limit), or
 *  a 5xx that something in front of the API sent in its place. Never a 4xx, and never an
 *  error the API itself returned. */
export function isUnreachable(err: unknown): boolean {
  if (!(err instanceof ApiError)) return false;
  if (err.status === 0) return err.code === "network_error";
  if (err.status < 500) return false;
  // The API client names an error `http_<status>` only when the answer had no `code` of the
  // API's own (lib/api.ts): a gateway's page, or the proxy's plain text.
  return err.code === `http_${err.status}`;
}

type Fetch = (input: string, init?: RequestInit) => Promise<Response>;

/** fetch, aborted after `limit()` milliseconds; an abort surfaces as the API client's
 *  network_error. With no limit (null) the request goes out exactly as plain fetch. */
export function timedFetch(
  limit: () => number | null,
  base: Fetch = (input, init) => fetch(input, init),
): Fetch {
  return async (input, init) => {
    const ms = limit();
    if (ms === null) return base(input, init);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), ms);
    try {
      return await base(input, { ...init, signal: controller.signal });
    } finally {
      clearTimeout(timer);
    }
  };
}
