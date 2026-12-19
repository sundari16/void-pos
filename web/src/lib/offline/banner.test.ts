// The words staff read during an outage: the banner, the switch, the warnings. Pinned word
// for word, because docs/offline-till.md quotes them and staff act on them.

import { describe, expect, it } from "vitest";
import {
  bannerMain,
  cameBackOnline,
  heldTickets,
  refusedProblems,
  seemsOnline,
  strandedText,
  SWITCH_HELP,
  SWITCH_LABEL,
  ticketWaiting,
  warnBeforeLeaving,
} from "./banner";
import { OFF, type HostState } from "./host";
import type { OfflineStatus } from "./offlineTill";
import { KITCHEN_SAVED, type QueuedOrder } from "./plans";
import type { OutboxEntry } from "./store";
import { ApiError } from "../api";
import { dish, testTill } from "./webTestkit";

const QUIET: OfflineStatus = {
  online: true,
  answered: true,
  syncing: false,
  entries: [],
  notices: [],
  orderNumbers: {},
};

function entry(seq: number, type: string, more: Partial<OutboxEntry> = {}): OutboxEntry {
  return {
    event: {
      event_id: `E${seq}`,
      device_id: "D",
      seq,
      location_id: "L",
      business_date: "2026-12-19",
      occurred_at: "2026-12-19T02:00:00.000Z",
      type,
      payload: { order_id: "O1" },
    },
    kind: type === "order.sent" ? "kitchen" : "push",
    status: "pending",
    attempts: 0,
    error: null,
    code: null,
    ...more,
  };
}

const on = (status: OfflineStatus): HostState => ({ ...OFF, enabled: true, active: true, status });

describe("the switch", () => {
  it("is labelled in plain words", () => {
    expect(SWITCH_LABEL).toBe("Keep working when the server can't be reached");
    expect(SWITCH_HELP).toBe(
      "When this is on and the server can't be reached, this till keeps taking orders, sending to the kitchen and taking cash. It saves them on this device and sends them as soon as the connection is back. Card payments, anything a manager approves, the time clock and delivery-app orders wait until then. This setting is for this till only.",
    );
  });
});

describe("the banner", () => {
  it("says nothing while the till is online with nothing waiting", () => {
    expect(bannerMain(QUIET)).toBeNull();
    expect(bannerMain({ ...QUIET, syncing: true })).toBeNull();
  });

  it("says the till is offline and how many actions are waiting", () => {
    const rest =
      "New orders, added items, kitchen sends and cash are saved on this till and sent when the connection is back. Don't close or reload this page.";
    expect(bannerMain({ ...QUIET, online: false })).toEqual({
      tone: "offline",
      headline: "Working offline: the server can't be reached.",
      detail: `Nothing is waiting to be sent yet. ${rest}`,
      button: "Try the server now",
    });
    expect(bannerMain({ ...QUIET, online: false, entries: [entry(1, "order.placed")] })?.detail).toBe(
      `1 action waiting to be sent. ${rest}`,
    );
    const three = [entry(1, "order.placed"), entry(2, "order.sent"), entry(3, "order.paid")];
    expect(bannerMain({ ...QUIET, online: false, entries: three })?.detail).toBe(
      `3 actions waiting to be sent. ${rest}`,
    );
  });

  it("counts only what is still to be sent, not what the server refused", () => {
    const entries = [entry(1, "order.placed"), entry(2, "order.paid", { status: "failed", error: "no" })];
    expect(bannerMain({ ...QUIET, online: false, entries })?.detail).toMatch(/^1 action waiting to be sent\. /);
    expect(bannerMain({ ...QUIET, entries: [entries[1]] })).toBeNull();
  });

  it("says it is catching up once the server is back", () => {
    const two = [entry(1, "order.placed"), entry(2, "order.paid")];
    expect(bannerMain({ ...QUIET, syncing: true, entries: two })).toEqual({
      tone: "sending",
      headline: "Back online.",
      detail: "Sending 2 actions saved on this till…",
      button: "Sending…",
    });
    expect(bannerMain({ ...QUIET, entries: two })).toEqual({
      tone: "waiting",
      headline: "Back online.",
      detail: "2 actions saved on this till are still waiting to be sent.",
      button: "Send now",
    });
    expect(bannerMain({ ...QUIET, entries: [two[0]] })?.detail).toBe(
      "1 action saved on this till is still waiting to be sent.",
    );
  });

  it("doesn't claim to be back online before the server has answered", () => {
    // A page reloaded with actions saved earlier: the till hasn't tried the server yet.
    const fresh = { ...QUIET, answered: false, entries: [entry(1, "order.placed"), entry(2, "order.paid")] };
    for (const status of [fresh, { ...fresh, syncing: true }]) {
      expect(bannerMain(status)).toEqual({
        tone: "waiting",
        headline: "Checking the server…",
        detail: "2 actions saved on this till are waiting to be sent.",
        button: "Try the server now",
      });
    }
    expect(bannerMain({ ...QUIET, answered: false })).toBeNull();
    // Once it has tried and failed, it is plainly offline.
    expect(bannerMain({ ...fresh, online: false })?.headline).toBe(
      "Working offline: the server can't be reached.",
    );
  });

  it("names each action the server refused, with its order and the reason", () => {
    const status: OfflineStatus = {
      ...QUIET,
      entries: [
        entry(1, "order.paid", { status: "failed", error: "the order was voided on another till", code: "order_voided" }),
        entry(2, "order.lines_added", { status: "failed", error: null, code: "order_closed" }),
        entry(3, "order.placed"),
      ],
      orderNumbers: { O1: 1042 },
    };
    expect(refusedProblems(status)).toEqual([
      { eventId: "E1", text: "Order #1042 · Cash payment: the order was voided on another till" },
      { eventId: "E2", text: "Order #1042 · Items added: order_closed" },
    ]);
    expect(refusedProblems({ ...status, orderNumbers: {} })[0].text).toBe(
      "Cash payment: the order was voided on another till",
    );
  });

  it("lists a kitchen ticket the server couldn't print, but not one that simply hasn't gone", () => {
    const status: OfflineStatus = {
      ...QUIET,
      entries: [
        entry(1, "order.sent", { error: "The kitchen printer isn't answering.", code: "printer_unavailable", attempts: 2 }),
        entry(2, "order.sent"), // not tried yet
        entry(3, "order.sent", { error: "request failed", code: "http_502", attempts: 1 }), // the server was away
        entry(4, "order.paid", { error: "x", code: "y" }), // not a ticket
      ],
      orderNumbers: { O1: 1042 },
    };
    expect(heldTickets(status)).toEqual([
      { eventId: "E1", text: "Order #1042 · Kitchen ticket: The kitchen printer isn't answering." },
    ]);
  });

  it("warns about saved actions nothing is sending, and says how to send them", () => {
    expect(strandedText({ deviceName: "Front till", count: 3, thisTill: true })).toBe(
      'This browser is holding 3 actions from the till "Front till" that never reached the server. Turn "Keep working when the server can\'t be reached" back on in Till settings to send them.',
    );
    expect(strandedText({ deviceName: "Front till", count: 1, thisTill: false })).toBe(
      'This browser is holding 1 action from the till "Front till" that never reached the server. Pair this browser as "Front till" again (a new pairing code for that same till, from the back office), with "Keep working when the server can\'t be reached" switched on, to send it.',
    );
  });
});

describe("what the screens ask", () => {
  it("the till seems online unless offline working is on and has found otherwise", () => {
    expect(seemsOnline(OFF)).toBe(true);
    expect(seemsOnline(on(QUIET))).toBe(true);
    expect(seemsOnline(on({ ...QUIET, online: false }))).toBe(false);
  });

  it("the till has come back online only when it was working offline and the server answers again", () => {
    const offline = on({ ...QUIET, online: false });
    expect(cameBackOnline(offline, on(QUIET))).toBe(true);
    expect(cameBackOnline(on(QUIET), on({ ...QUIET, syncing: true }))).toBe(false);
    expect(cameBackOnline(on(QUIET), offline)).toBe(false);
    expect(cameBackOnline(offline, offline)).toBe(false);
    // Offline working off, or switched off while offline: never.
    expect(cameBackOnline(OFF, OFF)).toBe(false);
    expect(cameBackOnline(offline, OFF)).toBe(false);
    expect(cameBackOnline(OFF, on(QUIET))).toBe(false);
  });

  it("asks before the page is left only while working offline", () => {
    expect(warnBeforeLeaving(OFF)).toBe(false);
    expect(warnBeforeLeaving(on(QUIET))).toBe(false);
    expect(warnBeforeLeaving(on({ ...QUIET, entries: [entry(1, "order.placed")] }))).toBe(false);
    expect(warnBeforeLeaving(on({ ...QUIET, online: false }))).toBe(true);
  });

  it("an order's kitchen ticket is 'saved, to print later' exactly while it is waiting", async () => {
    expect(KITCHEN_SAVED).toBe(
      "Saved on this till. The kitchen ticket will print when the connection is back; until then, tell the kitchen yourself.",
    );
    const t = testTill();
    const order = await t.place([dish("L1", "Masala Dosa", 1850)]);
    const other = await t.place([dish("L2", "Mango Lassi", 650)]);
    expect(ticketWaiting(OFF, order.id)).toBe(false);
    expect(ticketWaiting(on(t.layer.status()), order.id)).toBe(false);

    t.server.mode = "network";
    const sent = (await t.kitchen(order)) as QueuedOrder;
    expect(sent.queued).toBe(true);
    expect(ticketWaiting(on(t.layer.status()), order.id)).toBe(true);
    expect(ticketWaiting(on(t.layer.status()), other.id)).toBe(false);

    // Back, but the kitchen printer is off: still waiting, and listed as held.
    t.server.mode = "up";
    t.server.kitchenFault = new ApiError(503, "printer_unavailable", "The kitchen printer isn't answering.");
    await t.layer.syncNow();
    expect(ticketWaiting(on(t.layer.status()), order.id)).toBe(true);
    expect(heldTickets(t.layer.status()).map((h) => h.text)).toEqual([
      "Order #1001 · Kitchen ticket: The kitchen printer isn't answering.",
    ]);

    await t.layer.syncNow(); // the printer is back
    expect(ticketWaiting(on(t.layer.status()), order.id)).toBe(false);
    expect(t.server.tickets).toEqual([`ORDER ${order.id} L1`]);
  });
});
