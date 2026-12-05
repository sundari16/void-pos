# Hub mode: keeping the venue running when the internet drops

Hub mode comes in two forms. The first, **the always-on box**, is built and covered by
automated tests (described next). The second, **a tablet acting as the hub**, is still only a
design (the second half of this page).

## The always-on box (built)

**Status: built and covered by automated tests with two databases. It has never been run
against a real cloud server or on a real venue network.** Treat the first real install as a
trial, with the tills' own offline outbox as the safety net it has always been.

### What it is

A second Void POS server, on a small machine on the venue's network (the same software, the
same database schema), running as a **replica of one venue** under the main server (the
"upstream", for example the cloud system of record).

- While the internet is up, the box keeps a fresh copy of the venue's menu, modifiers,
  tables, staff, tills and customers, and the orders the other tills have recently opened.
- When the internet is down, tills use the box with the credentials they already hold. It
  checks, stores and prints exactly as the upstream would (same routes, same rules, same
  kitchen tickets).
- When the internet is back, the box sends upstream every event it took. The upstream
  accepts them once: the same event arriving again, including from the till's own outbox
  later, changes nothing.

### Setting it up

1. On the upstream, issue a key for the venue (shown once, only a hash is kept):
   `void-pos hub-key-issue --location <id> --name "Kitchen box"`. The admin API does the same:
   `POST /admin/locations/<id>/hub-keys`; list with `GET`, revoke with
   `DELETE /admin/hub-keys/<key id>` or `void-pos hub-key-revoke --key <key id>`.
2. On the box, run Void POS as usual (database migrated), with these settings:

```
VOIDPOS_HUB_UPSTREAM_URL=https://pos.example.com.au
VOIDPOS_HUB_KEY=vhub_...                 # from step 1
VOIDPOS_HUB_SYNC_INTERVAL_SECONDS=30     # default
VOIDPOS_HUB_MAX_BACKOFF_SECONDS=300      # default
VOIDPOS_HUB_EVENT_HISTORY_DAYS=2         # default: days of recent orders to catch up with
VOIDPOS_ADMIN_TOKEN=...                  # the box's own, for /hub/status
VOIDPOS_KITCHEN_PRINTER_HOST=...         # the kitchen printer, as on any server
```

3. Run `void-pos hub-pull` once. It copies the venue across. Then keep
   `void-pos hub-sync --loop` running (a second container or service next to the API; in
   Docker Compose that is one more service using the same image and environment with that
   command).
4. Point a till's server address at the box when the internet is down. (The mobile till
   holding a second server address and switching by itself is **not built**; today the till
   is told the box's address by hand. `mobile/` is untouched.)

Commands: `hub-pull` (reference data and recent orders; cheap when nothing changed),
`hub-push` (send the events the box took, from a stored position, safe to repeat),
`hub-sync [--loop]` (both; the loop waits longer after each failure, up to the maximum, and
returns to the normal interval after the first success), `hub-status` (also
`GET /hub/status` with the box's admin token): last good pull and push, last error, and how
many events are waiting to go upstream.

### What is copied, and what is not

Copied (a mirror of the upstream): the venue and its organisation, tills (order-number
ranges, token hashes), staff (PIN hashes), tables, menu items, modifier groups, modifiers,
nested modifier links, category selling hours, customers (for lookups), and kitchen stations
with their categories. Orders and payments arrive as events, for the last
`VOIDPOS_HUB_EVENT_HISTORY_DAYS` days.

Not copied: loyalty balances (the ledger stays upstream), rosters and timesheets, campaigns,
reports data, accounting connections, the full order history. Reports on the box show only
what the box holds.

### Decisions, plainly

- **Edits made upstream while the box was serving alone.** The upstream is the master of
  reference data. At the next refresh the box is made to match it: renamed items, new
  prices, removed tables all follow. Anything a till already sold keeps the price and name it
  was sold at (order lines carry snapshots). Do not edit the menu on the box; an edit there
  is overwritten.
- **Card payments need the internet.** Stripe cannot be reached from the box. Cash and card
  on a separate terminal (recorded as such) work.
- **Manager PINs work on the box**, because the box holds the PIN hashes (salted scrypt) and
  checks them itself. Staff changes made upstream reach the box at the next refresh.
- **Conflicts.** The upstream stays the referee. The box sends events; the upstream applies
  them in canonical order with its usual rules (the first terminal change to an order wins,
  payments are always kept, a repeat is ignored). A till should use one server at a time: a
  till's event numbers are per till, so two servers handing out the next number to the same
  till at once would clash, and the later event is rejected and counted (`hub-status` shows
  the last one). Nothing is lost on the box.
- **Events are only ever sent from the box to its own venue.** The upstream refuses a batch
  that names another venue, and rejects any event whose till does not belong to the venue.

### What a hub key exposes, and why that is acceptable

Whoever holds a hub key can read that one venue's reference data, including **staff PIN hashes
and till token hashes**, and can submit events for that venue. It cannot read any other venue,
cannot use the admin API, and is not a till token. The hashes are what a copy of the venue's
database would hold anyway, and the box is the venue's own machine on its own premises, so
holding them is the point: it is what lets the box check a PIN or a till token with no
internet. The cost: anyone who takes the box, or the key from its settings, can try to crack a
four-digit PIN offline (a short PIN falls quickly even salted). Mitigations: keep the box and
its `.env` somewhere private, issue one key per box, revoke the key at once if the box is lost
(`hub-key-revoke`), and change manager PINs after a loss. Bootstrap responses are never
logged. A revoked key stops working immediately; the box keeps its events and sends them
once it has a working key.

### What has and has not been verified

Automated tests (`tests/test_hub.py`) run an upstream and a box as two databases, wired through
an in-process fake of the network: key issue, revoke and hash-only storage; a key opening one
venue only; bootstrap and cheap refresh; edits following; tills selling, printing and using a
manager PIN on the box; events replicating once; repeats, and the till's own later push,
changing nothing; another venue's key and a revoked key refused; back-off while unreachable.
**Not verified:** a real network, a real cloud deployment, PostgreSQL for this feature beyond
the schema checks, a long outage with a large backlog, or a till moving between servers.

---

## The tablet as the hub (design only, not built)

Status: **design only, not built.** The mobile till already keeps working on its own when it
loses the server (on-device outbox, `mobile/src/offline`). Hub mode is the next layer: when
the venue loses the internet, one device on the venue's network relays between the tills so
they still see each other's orders and the kitchen still gets its tickets.

## Why it's needed

The target topology (architecture.md, decided 18 Nov 2026) puts the system of record in the
cloud. When the venue's internet drops, every till falls back to its own outbox:

- **Tills go blind to each other.** Table 7 opened on till A can't be paid on till B; B only
  has what it pulled before the drop.
- **The kitchen goes quiet.** Kitchen sends are queued on the till and print when the server
  is back (the outbox replays them through the send-to-kitchen route), not when the cashier
  taps Send.
- **Conflicts pile up.** Two tills paying the same order offline both succeed locally; the
  server keeps both payments and the tills flag it on sync, but only after the fact.

Self-hosted venues (the open core and the Madras Curry House pilot) have the server on the
LAN, so an internet drop doesn't matter there; for them hub mode only matters if the venue
machine itself goes down.

## Shape

**One device is the hub.** In the first version a manager turns it on ("Act as hub") on a
till that stays on charge; electing one automatically comes later. The hub runs a small HTTP
server on the LAN that speaks the **same `/sync/push` and `/sync/pull` contracts** as the
cloud, so till code doesn't change: a till tries the cloud, then the hub, then its own
outbox.

**The hub relays; it never forwards.** The cloud only accepts a till's own events
(`foreign_event`), so every till keeps its events in its own outbox until the *cloud* acks
them, exactly as today. The hub only gives the tills a shared, live view while the cloud is
away:

1. A till pushes to the hub. The hub validates and folds each event with the same projection
   the till uses (`mobile/src/offline/projection.ts`, the port of `events/apply.py`), stores
   it, and gives it a hub-local sequence number.
2. Other tills pull from the hub by that sequence, as they pull from the cloud.
3. When the cloud is back, each till drains its own outbox to the cloud as it does now. The
   hub's log is discarded once every till it served has drained (it never held the only
   copy of anything).

**The hub prints.** It's on the LAN, so it can open the kitchen printer (TCP 9100) when it
receives an `order.sent`. The till then marks that outbox entry as printed, so on reconnect
it pushes the `order.sent` event through `/sync/push` instead of replaying the
send-to-kitchen route (which would print the ticket a second time). This needs the ESC/POS
ticket builder from `src/void_pos/printing` in TypeScript, which is also what direct printing
from a single till needs.

**Conflicts.** The cloud stays the referee: it applies each batch in canonical
`(occurred_at, event_id)` order and its order state machine settles clashes (first terminal
change wins; payments are always kept for reconciliation). The hub cuts conflicts down
because the tills see each other's changes within seconds, and it can refuse the obvious
ones locally (adding to an order another till has paid).

## Open questions

- **Running a server on a phone or tablet.** React Native has no HTTP server; it needs a
  native module (a small Expo module over the platform's socket APIs), which means a custom
  dev build rather than Expo Go. Alternative: the hub is a tiny always-on box (a Raspberry Pi
  running the same Node code), which also suits printing.
- **Finding the hub.** mDNS/zeroconf (`_voidpos._tcp`) to start with, a typed address as the
  fallback (the till already lets you type the server's address).
- **Trust on the LAN.** The hub can't check a cloud bearer token offline. The cloud would
  hand each till a per-location hub key at pairing (`/devices/me`), and tills sign their
  requests to the hub with it.
- **Manager approvals offline.** Voids, discounts, refunds and taking off sent items need a
  manager's PIN, which only the server checks today. Offline approval needs signed
  approvals (architecture.md, "Who may do what") or PIN hashes held on the hub.
- **Card payments.** Stripe needs the internet regardless; card-on-terminal and cash work
  offline already.

## Follow-ups

1. ESC/POS ticket builder in TypeScript; direct printing from a single till (also unblocks
   the hub printing).
2. The hub server (native module or always-on box), LAN discovery and the per-location hub
   key.
3. Tills: try cloud, then hub, then outbox; mark hub-printed kitchen sends.
4. Signed manager approvals so voids and discounts can be approved offline.
