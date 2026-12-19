// The words of the till's offline banner and its settings switch, worked out from the
// offline layer's status. Kept apart from the React component so the wording is unit tested:
// staff act on these sentences during an outage.

import { count, type HostState, type Stranded } from "./host";
import { refused, waiting, type OfflineStatus } from "./offlineTill";
import type { OutboxEntry } from "./store";
import { entryOrderId } from "./store";

export const SWITCH_LABEL = "Keep working when the server can't be reached";

export const SWITCH_HELP =
  "When this is on and the server can't be reached, this till keeps taking orders, sending " +
  "to the kitchen and taking cash. It saves them on this device and sends them as soon as " +
  "the connection is back. Card payments, anything a manager approves, the time clock and " +
  "delivery-app orders wait until then. This setting is for this till only.";

const TYPE_LABELS: Record<string, string> = {
  "order.placed": "New order",
  "order.lines_added": "Items added",
  "order.sent": "Kitchen ticket",
  "order.paid": "Cash payment",
  "order.lines_removed": "Item taken off",
  "order.adjusted": "Surcharge",
  "order.adjustment_removed": "Discount or surcharge taken off",
};

export interface BannerMain {
  /** offline: the server can't be reached. sending: back, and catching up. waiting: back,
   *  with saved actions that haven't gone yet. */
  tone: "offline" | "sending" | "waiting";
  headline: string;
  detail: string;
  /** What the banner's button does, and says. */
  button: string;
}

/** The banner's main message; null when the till is online with nothing waiting. */
export function bannerMain(status: OfflineStatus): BannerMain | null {
  const n = waiting(status).length;
  if (!status.online) {
    return {
      tone: "offline",
      headline: "Working offline: the server can't be reached.",
      detail:
        (n === 0
          ? "Nothing is waiting to be sent yet. "
          : `${count(n)} waiting to be sent. `) +
        "New orders, added items, kitchen sends and cash are saved on this till and sent " +
        "when the connection is back. Don't close or reload this page.",
      button: "Try the server now",
    };
  }
  if (n === 0) return null;
  const left = `${count(n)} saved on this till ${n === 1 ? "is" : "are"}`;
  if (!status.answered) {
    // The page has just opened with actions saved earlier, and the server hasn't been
    // heard from yet: say what is known, not that the till is back online.
    return {
      tone: "waiting",
      headline: "Checking the server…",
      detail: `${left} waiting to be sent.`,
      button: "Try the server now",
    };
  }
  if (status.syncing) {
    return {
      tone: "sending",
      headline: "Back online.",
      detail: `Sending ${count(n)} saved on this till…`,
      button: "Sending…",
    };
  }
  return {
    tone: "waiting",
    headline: "Back online.",
    detail: `${left} still waiting to be sent.`,
    button: "Send now",
  };
}

export interface BannerProblem {
  eventId: string;
  text: string;
}

function problem(entry: OutboxEntry, status: OfflineStatus): BannerProblem {
  const number = status.orderNumbers[entryOrderId(entry) ?? ""];
  const what = TYPE_LABELS[entry.event.type] ?? entry.event.type;
  const why = entry.error ?? entry.code ?? "refused";
  return {
    eventId: entry.event.event_id,
    text: `${number === undefined ? "" : `Order #${number} · `}${what}: ${why}`,
  };
}

/** Saved actions the server refused when they were sent: shown until staff remove them. */
export function refusedProblems(status: OfflineStatus): BannerProblem[] {
  return refused(status).map((entry) => problem(entry, status));
}

/** Kitchen tickets the server is there for but couldn't print (the printer is off): they
 *  are tried again at every sync until they print or staff stop them. A gateway's answer
 *  (no code of the API's own) isn't one: that is the server being away. */
export function heldTickets(status: OfflineStatus): BannerProblem[] {
  return waiting(status)
    .filter(
      (e) => e.kind === "kitchen" && e.error !== null && e.code !== null && !e.code.startsWith("http_"),
    )
    .map((entry) => problem(entry, status));
}

/** Whether a kitchen ticket for this order is saved on the till, still to be printed. */
export function ticketWaiting(state: HostState, orderId: string): boolean {
  return (
    state.status !== null &&
    waiting(state.status).some((e) => e.kind === "kitchen" && entryOrderId(e) === orderId)
  );
}

/** Saved actions nothing is sending: what to do about them. */
export function strandedText(s: Stranded): string {
  const held = `This browser is holding ${count(s.count)} from the till "${s.deviceName}" that never reached the server. `;
  return s.thisTill
    ? `${held}Turn "${SWITCH_LABEL}" back on in Till settings to send ${s.count === 1 ? "it" : "them"}.`
    : `${held}Pair this browser as "${s.deviceName}" again (a new pairing code for that same till, from the back office), with "${SWITCH_LABEL}" switched on, to send ${s.count === 1 ? "it" : "them"}.`;
}

/** Whether the till can reach the server, as far as it knows (always true with offline
 *  working off: the till then behaves as it always has). */
export function seemsOnline(state: HostState): boolean {
  return state.status?.online ?? true;
}

/** The till was working offline and the server has just answered again: the moment for a
 *  screen to load afresh what it loaded, or couldn't, while the server was away. */
export function cameBackOnline(before: HostState, after: HostState): boolean {
  return before.status?.online === false && after.status?.online === true;
}

/** Leaving the page now could leave the till unable to open again until the server is back. */
export function warnBeforeLeaving(state: HostState): boolean {
  return state.active && state.status !== null && !state.status.online;
}
