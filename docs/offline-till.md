# Keeping the till working when the server can't be reached

The till in the browser normally sends every tap to the venue's server. If the server stops
answering (it is restarting, the database is down, the Wi-Fi dropped), the till stops too.

With this switched on, the till carries on by itself. It saves each order, kitchen send and
cash payment on the device, shows a banner saying so, and sends everything to the server as
soon as the connection is back.

It is **off unless you turn it on**, and you turn it on for each till separately. A till with
it off behaves exactly as it always has.

This guide is about the till you open in a browser. The tablet app already works offline on
its own.

## Turning it on for a till

On the till itself:

1. Open the **Order** screen.
2. Tap **Till settings**, in the row of buttons above the menu.
3. Tick **Keep working when the server can't be reached**. Underneath it now says
   *On for this till.*
4. Tap **Close**.

The setting is kept in that browser on that device. Another browser, or another device, is
another till and has its own switch.

The till is ready from that moment. It keeps the menu that is on its screen, fetches the
tables, and starts learning the venue's open orders. You can also turn it on once an outage
has already started: the till then keeps the menu on its screen and everything rung up from
then on, but it can't learn the tables or other tills' open orders until the server is back.

It needs a normal browser window. In a private (incognito) window, or where the browser has
been told not to keep site data, the switch won't turn on and says why.

To turn it off, untick the same box. The till won't let you while anything is still waiting
to be sent: it tells you how many actions are waiting, and you turn it off once they have gone.

## What staff see when the connection drops

The first tap that can't reach the server switches the till to working offline. If the server
doesn't answer at all, that tap waits up to 15 seconds before giving up.

An amber banner appears at the top of the till's pages:

> **Working offline: the server can't be reached.** 3 actions waiting to be sent. New orders,
> added items, kitchen sends and cash are saved on this till and sent when the connection is
> back. Don't close or reload this page.

The number goes up with each thing the till saves. The banner has a **Try the server now**
button; you don't need to use it, because the till keeps trying by itself every few seconds.

### What still works

| Action | What happens offline |
| --- | --- |
| Start a new order (dine-in, takeaway) | Saved on the till. It gets its order number as usual. |
| Add items, including choices inside choices (a thali, its curry, the curry's spice level) | Saved. The total is worked out on the till, to the cent as the server does it. |
| Take off an item the kitchen hasn't had yet | Saved. |
| Send to the kitchen | Saved. **Nothing prints yet.** The order panel says: *Saved on this till. The kitchen ticket will print when the connection is back; until then, tell the kitchen yourself.* |
| Take cash, in full or in part, with a tip | Saved. The order shows as paid. |
| Add or take off the public-holiday surcharge | Saved. |
| Open orders, and the tables view | Shows the orders this till knows about (see the limits below). The tables view needs the till to have fetched the tables, which it does when the switch is turned on with the server answering. |
| The menu | As it was when the till last loaded it. |

A till with no saved menu at all (its browser data was cleared, say) shows *Couldn't load the
menu: This till hasn't saved the menu yet. It will show as soon as the server is back.* It
loads the menu by itself when the server returns.

### What is refused, and what the till says

Each of these needs the server, so the till refuses it and says why. Nothing is saved for it.

| Action | The message |
| --- | --- |
| Card payment (on your terminal, or on screen) | *Card payments can't be taken while the till is offline. Take cash, or leave the order open and take the card once the till is back online.* |
| Void an order | *Voiding an order needs a manager's PIN, and only the server can check a PIN. Try again once the till is back online.* |
| Discount | *A discount needs a manager's PIN, and only the server can check a PIN. Try again once the till is back online.* |
| Refund | *A refund needs a manager's PIN, and only the server can check a PIN. Try again once the till is back online.* |
| Take off an item the kitchen already has | *Taking off an item the kitchen already has needs a manager's PIN, and only the server can check a PIN. Try again once the till is back online.* |
| Mark a dish sold out, or put it back on | *Marking a dish sold out, or putting it back on, needs a manager's PIN, and only the server can check a PIN. Try again once the till is back online.* |
| **Clock** (clocking in and out) | *Clocking in and out can't be done while the till is offline. Note the time, and clock in or out once the till is back online.* |
| An order from a delivery app | *Delivery-app orders can't be keyed in while the till is offline: the server has to check the app's order code hasn't been entered already. Try again once the till is back online.* |
| A receipt, on screen or printed | *Receipts are made by the server, so one can't be shown or printed while the till is offline. Print it once the till is back online.* |
| Reprint a kitchen ticket | *There is nothing new to send, and a reprint needs the server. A kitchen ticket already saved on this till will print when the connection is back.* |

If a customer has already paid by card on your own terminal, leave the order open and record
the card payment once the till is back online.

## When the connection returns

The till notices by itself, usually within about eight seconds. Then it:

1. Sends what it saved, in the order it happened: new orders first, then everything else.
2. Sends each saved kitchen send through the normal route, so **the kitchen tickets print
   now**, one for each send, once each. Warn the kitchen: tickets for food already served
   will come out in a burst.
3. Refreshes the orders it changed, so the till shows them as the server has them.
4. Loads the menu afresh, so dishes marked sold out in the meantime show as sold out.
5. Clears the banner. While it is sending, the banner is blue and says *Back online. Sending
   3 actions saved on this till…*

A note such as *Order #1042: the kitchen ticket taken offline has printed* stays on screen
until someone taps **Clear**.

If the till's page is opened again while actions are still waiting (after a reload, or the
next morning), the banner first says *Checking the server… 3 actions saved on this till are
waiting to be sent.* It then either sends them, or goes back to *Working offline*.

Sending is safe to repeat. Every saved action carries its own id, and the server ignores one
it already has, so a reload or a second try never doubles an order, a ticket or a payment.

### If something doesn't go through

- **The kitchen printer is off.** The ticket is kept and tried again every time the till
  syncs. The banner lists it with a **Stop trying** button, for when you no longer want it.
- **The server refuses an action.** This can happen when another till changed the same order
  in the meantime (voided it, or took payment for it). A red box lists each refused action
  with its order number and the reason. Write it down, put it right on the order, then tap
  **Remove**. A payment taken offline for an order that another till had already settled is
  one to check carefully: refund it if the customer paid twice.

## Limits

Read these before you rely on it.

- **The till's page must already be open.** The page itself comes from the venue's computer.
  If that computer is off or unreachable, a till page that is already open keeps working, but
  one that is closed or reloaded cannot open again until the computer is back. That is why
  the banner says not to close or reload, and why the browser asks before you leave the page
  while offline. What the till saved is still in the browser and is sent the next time the
  page opens.
- **Each till sees only its own offline work.** Two tills offline at the same time each see
  only the orders they took themselves. An order started on one can't be picked up on the
  other, and the tables view may show a table as free when the other till has seated it.
  Agree who looks after which tables until the server is back.
- **The kitchen screen and the kitchen printers get nothing** until the server is back. Tell
  the kitchen yourself, or write dockets by hand.
- **Sold-out changes don't arrive.** The till's menu is the one it last loaded.
- **No cards, no manager approvals, no time clock, no delivery-app orders, no receipts**, as
  listed above.
- **Don't clear the browser's data** for the site while the banner shows actions waiting:
  that deletes them. Don't use a private window.
- **Don't unpair a till that has actions waiting.** If it happens, the till warns that the
  browser is still holding them, and they are sent once the browser is paired as that same
  till again (a new pairing code for that till, from the back office) with the switch on.
- **Use one tab per till.** Two tabs of the same till share what is saved and may both send
  it. That is harmless (the server ignores repeats), but one tab is simpler.
- **Closeout, reports, the kitchen screen and the back office need the server.** Don't close
  the day until the banner has cleared on every till.
- **A card payment caught mid-way.** If the connection drops at the moment a card payment is
  being recorded, the till can't know whether the server got it, so it neither saves nor
  drops it: the order shows a **Retry card payment** button in place of the payment buttons.
  Don't charge the card again and don't take cash for it. Tap that button once the till is
  back online and the same payment is recorded, once.

## For developers

- The switch is `voidpos:offline-working:v1` in the browser's `localStorage`; saved actions,
  the till's copy of recent orders, the last menu and the table layout are in IndexedDB, one
  database per paired till (`voidpos-till-<device id>`). Turning the switch off with nothing
  waiting deletes that database.
- "Can't be reached" means: no answer (a network error, or 15 seconds without one), or a 5xx
  with no error code of the API's own, which is what something in front of the API sends for
  it: a gateway's 502, 503 or 504, or the bare 500 that the web server's own `/api` proxy
  gives when the API refuses the connection. A 4xx never counts, and neither does an error
  the API itself returned (`printer_unavailable` is a 503 from the API: the server is there).
- The queueing, the projection and the money arithmetic are the mobile till's engine
  (`mobile/src/offline`, copied into `web/src/lib/offline` by `mobile/scripts/sync-lib.mjs`).
  The web's own part is `web/src/lib/offline/{reach,plans,offlineTill,host,idbStore,banner}.ts`
  and `web/src/components/{OfflineProvider,TillSettings}.tsx`.
- Saved actions go to `/sync/push` (idempotent by event id); saved kitchen sends go to the
  send-to-kitchen route with the ids they were saved with, so the ticket prints and a repeat
  is answered as a replay. The first sync after the switch is turned on reads through the
  location's event history to learn the open orders (it keeps only yesterday's and today's).
- Tests: `cd web && npx vitest run src/lib/offline`. They run in Node against a stand-in for
  IndexedDB (`fakeIdb.ts`) and a stand-in server. `offlineFixture.json` is shared with
  `tests/test_offline_till_fixture.py`, which replays the till's saved events on the real
  server and checks the totals match to the cent.
- **Walked by hand in a browser, not by an automated flow.** On 20 Dec 2026 an outage, a
  reload during it and the recovery were walked against a test stack on `localhost` (API
  stopped, web server up). There is no Playwright flow for an outage, there
  is no service worker (so the page can't load without the web server), and the Web Locks
  that keep two tabs from syncing at once only exist on HTTPS or `localhost`, not on a plain
  `http://` LAN address.
