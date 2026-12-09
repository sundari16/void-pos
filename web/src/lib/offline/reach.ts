// Telling "the server can't be reached" apart from "the server said no", and giving up on a
// request that hangs.
//
// The web till talks to the API through the web server that served it (/api is proxied), so
// an outage shows up in one of two ways: the request never gets an answer (the venue PC is
// off or restarting, the Wi-Fi dropped), or the web server answers for an API that is away
// (a gateway error). Either way the Void POS API said nothing, so the till may carry on
// offline. An answer from the API itself always carries its own error `code`
// (src/void_pos/api/errors.py), 5xx included: that is the server speaking, never an outage.

import { ApiError } from "../api";

/** How long an order-screen request may take while offline working is on. Longer than the
 *  server waits for a kitchen printer (5 s each), so a slow printer isn't taken for an outage. */
export const REQUEST_TIMEOUT_MS = 15_000;
/** Sync requests carry whole batches: give them longer. */
export const SYNC_TIMEOUT_MS = 30_000;

/** The request got no answer from the Void POS API: a network error, or a gateway (the
 *  till's own web server, a reverse proxy) answering 5xx in the API's place. Never a 4xx,
 *  and never an error the API itself returned. */
export function isUnreachable(err: unknown): boolean {
  if (!(err instanceof ApiError)) return false;
  if (err.status === 0) return err.code === "network_error";
  return err.status >= 500 && err.code === `http_${err.status}`;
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
