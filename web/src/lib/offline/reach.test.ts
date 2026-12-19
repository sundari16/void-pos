// The reachability rule: what counts as "the server can't be reached" (the till may carry on
// offline) and what is the server saying no (the till shows it, as it always has). Checked
// on the errors themselves and through the real API client, with the answers a dead server,
// a gateway, the till's own web server and the Void POS API each give.

import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, createApi } from "../api";
import { isUnreachable, REQUEST_TIMEOUT_MS, SYNC_TIMEOUT_MS, timedFetch } from "./reach";

afterEach(() => {
  vi.useRealTimers();
});

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const page = (status: number, text: string) =>
  new Response(text, { status, headers: { "Content-Type": "text/html" } });

/** What the API client throws for one answer. */
async function thrownFor(answer: () => Promise<Response>): Promise<ApiError> {
  const api = createApi(answer, () => "/api");
  try {
    await api.me("token");
  } catch (err) {
    if (err instanceof ApiError) return err;
    throw err;
  }
  throw new Error("expected the request to fail");
}

describe("isUnreachable", () => {
  it("is true for a network error", () => {
    expect(isUnreachable(new ApiError(0, "network_error", "can't reach the server"))).toBe(true);
  });

  it.each([502, 503, 504])("is true for a bare %i (a gateway answering for the API)", (status) => {
    expect(isUnreachable(new ApiError(status, `http_${status}`, "Bad Gateway"))).toBe(true);
  });

  it("is true for the bare 500 the till's own web server gives when the API is away", () => {
    expect(isUnreachable(new ApiError(500, "http_500", "Internal Server Error"))).toBe(true);
  });

  it.each([400, 401, 403, 404, 409, 410, 422, 429])("is never true for a %i", (status) => {
    expect(isUnreachable(new ApiError(status, `http_${status}`, "no"))).toBe(false);
    expect(isUnreachable(new ApiError(status, "order_closed", "no"))).toBe(false);
  });

  it("is false for a 5xx the API itself returned (it carries the API's own code)", () => {
    for (const [status, code] of [
      [503, "printer_unavailable"],
      [503, "station_printer_unavailable"],
      [503, "no_receipt_printer"],
      [503, "unavailable"],
      [500, "internal_error"],
      [502, "xero_error"],
    ] as const) {
      expect(isUnreachable(new ApiError(status, code, "the server said so"))).toBe(false);
    }
  });

  it("is false for the till's own refusals and for anything that isn't an API error", () => {
    expect(isUnreachable(new ApiError(0, "needs_server", "refused offline"))).toBe(false);
    expect(isUnreachable(new ApiError(0, "not_saved", "couldn't save"))).toBe(false);
    expect(isUnreachable(new ApiError(0, "amount_exceeds_balance", "too much"))).toBe(false);
    expect(isUnreachable(new TypeError("Failed to fetch"))).toBe(false);
    expect(isUnreachable(null)).toBe(false);
  });
});

describe("through the API client", () => {
  it("a request that gets no answer goes offline", async () => {
    const err = await thrownFor(() => Promise.reject(new TypeError("Failed to fetch")));
    expect([err.status, err.code]).toEqual([0, "network_error"]);
    expect(isUnreachable(err)).toBe(true);
  });

  it.each([
    [502, "<html><h1>502 Bad Gateway</h1></html>"],
    [503, "<html><h1>503 Service Temporarily Unavailable</h1></html>"],
    [504, "<html><h1>504 Gateway Time-out</h1></html>"],
  ])("a gateway's %i page goes offline", async (status, body) => {
    const err = await thrownFor(async () => page(status, body));
    expect(err.code).toBe(`http_${status}`);
    expect(isUnreachable(err)).toBe(true);
  });

  it("the web server's plain 500 for an API that is away goes offline", async () => {
    // Next's /api proxy when the API refuses the connection.
    const err = await thrownFor(async () => new Response("Internal Server Error", { status: 500 }));
    expect(err.code).toBe("http_500");
    expect(isUnreachable(err)).toBe(true);
  });

  it("the API's own answers never do, whatever their status", async () => {
    for (const [status, code] of [
      [503, "printer_unavailable"],
      [500, "internal_error"],
      [409, "order_closed"],
      [403, "manager_pin_required"],
      [401, "unauthorized"],
      [404, "not_found"],
      [422, "invalid_request"],
    ] as const) {
      const err = await thrownFor(async () => json(status, { code, detail: "the server said so" }));
      expect([err.status, err.code]).toEqual([status, code]);
      expect(isUnreachable(err)).toBe(false);
    }
  });

  it("a 4xx with no code (a page, or the framework's own JSON) never does", async () => {
    expect(isUnreachable(await thrownFor(async () => page(404, "Not Found")))).toBe(false);
    expect(isUnreachable(await thrownFor(async () => json(422, { detail: [{ msg: "bad" }] })))).toBe(false);
    expect(isUnreachable(await thrownFor(async () => page(429, "Too Many Requests")))).toBe(false);
  });
});

describe("timedFetch", () => {
  it("gives up on a request that hangs, which the till reads as unreachable", async () => {
    vi.useFakeTimers();
    const hung = vi.fn(
      (_input: string, init?: RequestInit) =>
        new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
        }),
    );
    const failed = thrownFor(timedFetch(() => REQUEST_TIMEOUT_MS, hung) as () => Promise<Response>);
    const settled = failed.then((err) => err);
    await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS - 1);
    expect(hung).toHaveBeenCalledOnce();
    await vi.advanceTimersByTimeAsync(1);
    const err = await settled;
    expect([err.status, err.code]).toEqual([0, "network_error"]);
    expect(isUnreachable(err)).toBe(true);
  });

  it("lets an answer that arrives in time through, and stops its timer", async () => {
    vi.useFakeTimers();
    const fetcher = timedFetch(() => SYNC_TIMEOUT_MS, async () => json(200, { ok: true }));
    const res = await fetcher("/api/x");
    expect(await res.json()).toEqual({ ok: true });
    expect(vi.getTimerCount()).toBe(0);
  });

  it("with no limit is plain fetch: the same arguments, no signal, no timer", async () => {
    vi.useFakeTimers();
    const base = vi.fn(async (_input: string, _init?: RequestInit) => json(200, {}));
    const init: RequestInit = { method: "POST", body: "{}" };
    await timedFetch(() => null, base)("/api/orders", init);
    expect(base).toHaveBeenCalledWith("/api/orders", init);
    expect(base.mock.calls[0][1]).toBe(init); // the very object: nothing added
    expect(vi.getTimerCount()).toBe(0);
  });

  it("waits longer than the server waits for a kitchen printer", () => {
    expect(REQUEST_TIMEOUT_MS).toBeGreaterThanOrEqual(15_000);
    expect(SYNC_TIMEOUT_MS).toBeGreaterThan(REQUEST_TIMEOUT_MS);
  });
});
