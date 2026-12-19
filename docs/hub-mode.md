# Hub mode: a box at the venue that keeps the tills going when the internet drops

**Status: built and covered by automated tests. It has not yet been run against a real cloud
server, or on a real venue network.** Treat the first real install as a trial and watch
`hub-status` closely (see [Checking on it](#checking-on-it)).

This page is for a venue owner or the person installing the box. A second way of doing the
same job, a tablet acting as the hub, is only a design; it is kept at the
[end of this page](#the-other-form-a-tablet-as-the-hub-design-only-not-built) for engineers.

## What it is for

When Void POS runs on a main server somewhere else (the cloud), every till needs the
internet to reach it. The box removes that dependence for the things a service cannot stop
for.

The box is a small always-on computer on the venue's own network running the same Void POS
software. It holds a working copy of **one venue**:

- While the internet is up, it keeps its copy of the venue fresh from the main server (menu,
  tables, staff, tills, kitchen stations, recent orders) and passes on everything the tills
  record.
- When the internet is down, the tills carry on against the box as if nothing happened. The
  box checks, stores and prints exactly as the main server would.
- When the internet is back, the box sends the main server everything it took. The main
  server takes each thing once; sending it twice changes nothing.

The settings and commands call the main server the **upstream**. This page does too from
here on.

## What you need

- The upstream: your main Void POS server, reachable from the venue at an `https://` address.
- The box: any always-on machine on the venue's network that can run Void POS the usual way
  ([self-host.md](self-host.md): Docker, PostgreSQL, the API and the web till). Put it
  somewhere staff and customers cannot walk off with it, on a power supply that survives a
  flicker.
- The same Void POS version on the box and the upstream. Upgrade them together.
- The venue's kitchen and receipt printers on the same network as the box.
- The upstream's admin access (to issue the key) and ten minutes at the box.

## Setting it up

### 1. On the upstream: issue a key for the venue

```bash
void-pos hub-key-issue --location <location id> --name "Kitchen box"
```

It prints a key starting `vhub_`. Copy it now: it is shown once and only a scrambled form (a
hash) is stored. One key opens one venue. Issue one key per box.

The same over HTTP, with the upstream's admin token:
`POST /admin/locations/<location id>/hub-keys` with `{"name": "Kitchen box"}`.

### 2. On the box: install Void POS and add the hub settings

Install as in [self-host.md](self-host.md), with a fresh, empty database. Do **not** create
the venue, tills, menu or staff on the box: they all come from the upstream. Then add to
the box's `.env`:

```
VOIDPOS_HUB_UPSTREAM_URL=https://pos.example.com.au
VOIDPOS_HUB_KEY=vhub_...
```

| Setting | Default | What it does |
|---|---|---|
| `VOIDPOS_HUB_UPSTREAM_URL` | not set | The upstream's address. Use `https://`; the commands warn if it is not, because the key and the venue's data would cross the internet unprotected. |
| `VOIDPOS_HUB_KEY` | not set | The key from step 1. A secret. |
| `VOIDPOS_HUB_SYNC_INTERVAL_SECONDS` | `30` | How often the box talks to the upstream (5 to 3600). |
| `VOIDPOS_HUB_MAX_BACKOFF_SECONDS` | `300` | The longest it waits between tries while the upstream cannot be reached (5 to 3600). |
| `VOIDPOS_HUB_EVENT_HISTORY_DAYS` | `2` | How many days of the venue's recent orders the box copies, so tills on the box can see tables other tills opened (0 to 60). |

The box also needs its own `VOIDPOS_ADMIN_TOKEN` (for its back office and `hub-status`) and
its own printer settings (`VOIDPOS_KITCHEN_PRINTER_HOST` and so on), as any Void POS server
does. With the two hub settings left out, a server is not a hub and behaves exactly as
before.

### 3. First pull

```bash
docker compose exec api void-pos hub-pull
```

This copies the venue across. It should answer
`Pulled: reference data refreshed (N row(s)), M new event(s).` Run it again and it answers
`reference data unchanged`: when nothing has changed upstream, a pull is a quick question
and a short answer.

A box holds one venue for good. Pointing it at a different venue's key is refused; use a
fresh database for a different venue.

### 4. Keep it in step: the sync loop

```bash
void-pos hub-sync --loop
```

Every 30 seconds this pulls, then sends up what the box took. While the upstream cannot be
reached it waits longer after each failed try (60 seconds, 120, up to the maximum) and
returns to 30 seconds after the first success. It must run all the time. In the Docker
install, add one more service beside the API, using the same image and settings (this
snippet has not been run here; adjust it to your `docker-compose.yml`):

```yaml
  hub-sync:
    build: .
    restart: unless-stopped
    env_file: .env
    depends_on:
      api:
        condition: service_healthy
    environment:
      VOIDPOS_DATABASE_URL: postgresql+psycopg://voidpos:${POSTGRES_PASSWORD}@db:5432/void_pos
    entrypoint: ["void-pos", "hub-sync", "--loop"]
    healthcheck:
      disable: true  # the image's health check asks for the API, which this service does not run
```

By hand: `void-pos hub-pull`, `void-pos hub-push`, or `void-pos hub-sync` (both, once).
All three can be run at any time. Run while the loop is also sending, a batch may be sent
twice: the upstream ignores the second copy, and the only effect is that
`events_sent_total` counts it twice.

### 5. Point the tills at the box

**The tills use the box's address all the time**, not only during an outage. A till has one
server address, and it is set on the till's pairing screen, so a till is pointed at the box
by pairing it there:

1. The till must exist upstream first (its name and its own order-number range), added the
   usual way. The pairing code the upstream shows is for the upstream only; it does not work
   on the box.
2. On the box, after its next pull, find the till and issue a code for it:

   ```bash
   docker compose exec api void-pos list-devices --location <location id>
   docker compose exec api void-pos pairing-code --device <till id>
   ```

   (Or in the box's own back office, with the box's admin token.) The code works once, for
   15 minutes, and can be issued with the internet down, so a replacement tablet can be put
   to work mid-outage.
3. On the tablet: the web till opens `http://<the box>:3000` and enters the code. The mobile
   till enters `http://<the box>:8000` as the server address on its pairing screen, with the
   code.

Things to know:

- The box tells the till where its order numbers and event numbers carry on, including
  numbers the till used upstream long ago.
- A till paired on the box stays signed in through every later refresh. It is cut off when
  the upstream revokes it (`revoke-device` upstream; it takes effect on the box at its next
  pull) or when the same till is paired again upstream at a later time.
- **One till, one address.** Do not also use the same till at the upstream's address. Two
  servers would each hand out the till's next number and some sales would be rejected.
- Never add a till on the box (`add-device`). The upstream would not know it and would
  reject its sales.
- The mobile till holding two addresses and switching by itself is not built. A till that
  was paired upstream would be accepted by the box as it is (the box holds what it needs to
  recognise it), but today there is no way to give such a till the box's address without
  pairing it again.

### 6. Printers

The box prints kitchen tickets itself, to the printer in its own settings and to the
kitchen stations (with their printer addresses) copied from the upstream. Send a test page
from the box: `void-pos print-test`.

## With the internet down

**Works, through the box:**

- Taking orders, adding items, tables and open orders shared between all the tills.
- Kitchen tickets and the kitchen screen.
- Cash, and card on a separate terminal (recorded with the terminal's reference). Paying
  a bill in parts, and tips.
- Receipts.
- Everything a manager approves with a PIN: voids, discounts, refunds, taking off an item
  the kitchen already has. The box checks the PIN itself.

**Does not work:**

- **Card payments on the till's screen (Stripe).** They need the internet wherever the till
  is connected.
- Anything that lives only upstream (next section): online and QR-code ordering, delivery
  apps, loyalty, the time clock, the back office.
- New orders from the upstream (an online order, say) do not reach the box until the
  internet is back.

## What the box holds, and what stays upstream

**Copied to the box and kept in step:** the venue's details, tills, staff (with PIN hashes),
tables, the whole menu (items, modifier groups, modifiers, the choices nested under a
modifier, category selling hours), kitchen stations and the categories they make, the
customers first recorded at this venue (for the name on an order), and the orders and
payments of the last few days.

**Stays upstream only, on purpose:**

| What | On the box |
|---|---|
| Menu, staff, tables and kitchen-station editing | Edit upstream. An edit made on the box is overwritten the next time anything in the venue's set-up changes upstream. |
| Switching a dish off at a till ("86") | It works on the box, but is not passed to the upstream, and lasts only until the next change upstream makes the box match the upstream's set-up again. To keep a dish off, switch it off upstream. |
| Clocking on and off, rosters, timesheets, pay | Not copied. **A punch made at a till on the box stays on the box and never reaches the upstream's timesheets.** Do not use the time clock through the box. |
| Online ordering, QR-code ordering, voice orders, delivery apps | They arrive at the upstream. With the internet up their orders appear on the box's order list and kitchen screen within a sync round; **the box does not print kitchen tickets for them.** |
| Loyalty | The points ledger stays upstream. The box sees only the entries of the last few days, so a balance read from the box is incomplete. |
| Courier dispatch, marketing, social posts, accounting (Xero), the request board | Upstream only. |
| Reports and closeouts | The box reports on what it holds (what it took, plus the last few days from upstream). The upstream's figures are the ones for the books. |
| Orders older than `VOIDPOS_HUB_EVENT_HISTORY_DAYS` | Not on the box, even if still unpaid. |

## Menu changes made upstream while the box was on its own

The upstream is the master copy of the menu and every other piece of set-up. At the first
refresh after the internet returns the box is made to match it: new prices, renamed or
removed dishes, new staff, changed PINs, removed tables. Nothing needs doing by hand.

What was already sold is not rewritten. Each line of an order carries the name, price and
tax it was sold at, so a sale made on the box at yesterday's price is recorded upstream at
that price, and is accepted even if the dish has since been removed.

Staff changes work the same way, with one consequence: a manager removed upstream can still
approve on the box until the box next hears from the upstream.

## Who settles a disagreement

The upstream does. The box reports what happened at the counter; the upstream decides what
goes in the books, with the same rules it applies to any till.

- **The same thing arriving twice** (the box sends it again after a dropped line, or a till
  also sent it straight to the upstream) is recognised and ignored.
- **Order of events.** The box sends events in the order it took them, so a payment never
  reaches the upstream ahead of the order it pays, even when the tills' clocks disagree.
- **Two changes to one order that cannot both stand** (it was voided in one place and paid
  in another): the first one wins. A payment is always kept on record, so money taken is
  never lost from view. The box counts these as "settled differently upstream".
- **A sale the upstream will not take** is *rejected*. It stays in the box's own records,
  is counted in `events_rejected_total`, and the most recent one is named in
  `last_rejection`. It is not sent again by itself. The usual causes: a till used at two
  addresses (a number used twice), a till added on the box, a void approved by a manager
  who had been removed upstream, or the box and upstream on different versions. There is no
  screen yet that lists rejected sales or sends them again; note the id and compare the
  box's export with the upstream's.

## What the hub key exposes, and why that is acceptable

Whoever holds a venue's hub key can:

- **read** that venue's set-up: its details, tills, staff names and roles, tables, kitchen
  stations and printer addresses, the menu, the names, phone numbers and email addresses of
  customers first recorded at this venue (and any the organisation keeps without a venue),
  and the venue's orders and payments;
- read the **hash** of each staff PIN and of each till's sign-in token (never the PIN or
  the token itself);
- **send in** orders, payments, voids and refunds on behalf of that venue's tills. The
  upstream trusts the box to have checked a manager's PIN where one was needed.

It cannot read or touch any other venue, use the admin API, act as a till on the upstream,
or see pairing codes, other hub keys, accounting connections, rosters or pay.

Why that is acceptable: it is the venue's own data going to the venue's own machine on its
own premises, and it is what that machine needs to do the job. The hashes are there so the
box can recognise a till and check a manager's PIN with no internet. A self-hosted Void POS
server already holds exactly these on the venue's premises.

What it costs, plainly: a short PIN is easy to work out from its hash by trying every
combination. Someone who takes the box, or copies the key out of its `.env`, could recover
the staff PINs, and has the venue's customer list. So:

- Keep the box and its `.env` where only trusted people can reach them.
- One key per box. If a box is lost, stolen or retired, revoke its key at once:
  `void-pos hub-key-list --location <id>`, then `void-pos hub-key-revoke --key <key id>`
  (or `DELETE /admin/hub-keys/<key id>`). A revoked key is refused on the very next request.
- After a loss, change the managers' PINs and pair the tills again.
- Prefer PINs of six digits or more.

On the upstream only a hash of the key is kept, and a key is checked on every request.

## Checking on it

```bash
docker compose exec api void-pos hub-status
```

(or `GET /hub/status` on the box with the box's admin token)

| Line | Meaning |
|---|---|
| `last_pull_at` | When the box last heard from the upstream successfully. |
| `last_push_at` | When the box last completed a send round without an error (including a round with nothing to send). |
| `events_waiting` | Sales recorded on the box that the upstream does not have yet. Should fall to 0 within a round when the internet is up. |
| `last_pull_error`, `last_push_error` | Why the last try failed; `-` when it worked. |
| `events_sent_total` | Everything the box has sent since it was set up. |
| `events_rejected_total`, `last_rejection` | Sales the upstream would not take (see above). Should stay 0. |

### If it falls behind

- **`events_waiting` keeps growing and the error says it can't reach the upstream:** the
  internet, or the upstream, is down. Nothing is lost; the box sends everything when it can.
  After a long outage it catches up 200 events at a time and may take several rounds.
- **The error says the upstream refused the hub (HTTP 401):** the key is wrong or has been
  revoked. Issue a new key upstream, put it in the box's `.env`, restart the sync loop. The
  waiting sales go up under the new key.
- **Nothing is changing at all:** the sync loop is not running. Check
  `docker compose ps` and `docker compose logs hub-sync`, and run `void-pos hub-sync` once
  by hand to see what it says.
- **`last_pull_error` is set but sales are still going up:** the two halves are
  independent; a refresh that fails does not hold sales back. Read the error; if it is not
  about the connection, it needs someone technical.
- **`events_rejected_total` is above 0:** see "A sale the upstream will not take" above.

### If the box dies, or is replaced

While the internet is down, **the box holds the only copy of what it took**. A till that
reached the box considers the sale delivered and does not keep it to send again. With the
internet up that window is one sync round (30 seconds); in an outage it is the whole outage.
Back the box up like any Void POS server ([self-host.md](self-host.md)) and give it reliable
power and storage.

To replace a box: revoke the old key, issue a new one, set up the new box from step 2 with
an empty database, and pair the tills on it again (a pairing made on the old box lived only
there). Sales the old box had not sent are on its disk and nowhere else.

## What has and has not been verified

Automated tests (`tests/test_hub.py`) run an upstream and a box as two separate databases
joined by a stand-in for the network, and cover: issuing, listing and revoking a key, and
that only its hash is stored; a key opening one venue only, for reading and for sending; a
revoked key refused on every request; the first pull and the quick refresh; the box
following upstream edits and removals; the till reading the same menu from the box as from
the upstream; tills selling, printing and using a manager's PIN on the box with the
upstream out of reach; everything reaching the upstream once; the same events sent again by
the box, and by the till itself, changing nothing; tills whose clocks disagree; a till
paired on the box staying signed in, and being cut off when revoked upstream; a till never
being handed a number the upstream has used; a push interrupted before, during and after
the upstream took a batch; waiting longer while the upstream is away; and that a server
with none of this set up behaves as before.

**Not verified:**

- A real network or a real cloud server. Everything above ran inside one test process.
- The Docker service snippet in step 4.
- PostgreSQL for this feature beyond the database set-up checks (the tests run on SQLite
  here; the project's CI runs the same tests on PostgreSQL).
- A long outage with a large backlog, or a venue with a very large customer list. When
  anything in the venue's set-up changes, the whole set-up is sent to the box again, not
  only the change.
- A real till app pointed at a real box.

## For installers: commands and addresses

| Where | Command | Over HTTP |
|---|---|---|
| Upstream | `void-pos hub-key-issue --location <id> --name <name>` | `POST /admin/locations/<id>/hub-keys` (admin token) |
| Upstream | `void-pos hub-key-list --location <id>` | `GET /admin/locations/<id>/hub-keys` (admin token) |
| Upstream | `void-pos hub-key-revoke --key <key id>` | `DELETE /admin/hub-keys/<key id>` (admin token) |
| Box | `void-pos hub-pull` | |
| Box | `void-pos hub-push` | |
| Box | `void-pos hub-sync [--loop]` | |
| Box | `void-pos hub-status` | `GET /hub/status` (the box's admin token) |

The box talks to three addresses on the upstream, with the hub key as its bearer token:
`GET /hub/bootstrap` (the venue's set-up, or "unchanged"), `GET /hub/events` (the venue's
recent orders) and `POST /hub/replicate` (what the box took).

---

## The other form: a tablet as the hub (design only, not built)

Status: **design only, not built.** The mobile till already keeps working on its own when it
loses the server (on-device outbox, `mobile/src/offline`). Hub mode is the next layer: when
the venue loses the internet, one device on the venue's network relays between the tills so
they still see each other's orders and the kitchen still gets its tickets.

### Why it's needed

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

### Shape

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

### Open questions

- **Running a server on a phone or tablet.** React Native has no HTTP server; it needs a
  native module (a small Expo module over the platform's socket APIs), which means a custom
  dev build rather than Expo Go. Alternative: the hub is a tiny always-on box (a Raspberry Pi
  running the same Node code), which also suits printing. The box on this page is that
  alternative, built with the server itself.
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

### Follow-ups

1. ESC/POS ticket builder in TypeScript; direct printing from a single till (also unblocks
   the hub printing).
2. The hub server (native module or always-on box), LAN discovery and the per-location hub
   key.
3. Tills: try cloud, then hub, then outbox; mark hub-printed kitchen sends.
4. Signed manager approvals so voids and discounts can be approved offline.
