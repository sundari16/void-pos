# Reports and the full export

## Reports (Back office, Reports)

Pick a period (today, yesterday, this week, last week, this month, last month, or your own
dates) and a tab. Every tab has a **Download CSV** button that opens in Excel or Google Sheets.
Weeks run Monday to Sunday. A report covers at most a year.

- **By day**: paid sales, GST, discounts, tips, refunds and net sales for each day. One day
  matches that day's close-out.
- **By hour**: paid sales by the hour the order was rung up, on the venue's own clock, added
  across the days you picked. It shows your busy hours.
- **By item** and **By category**: how many were sold, what they came to and their share of the
  total, as named and priced when sold (renaming a dish later does not rewrite history). The
  figures are before whole-order discounts; the note under the table ties them back to paid sales.
- **By channel**: till, web, QR at the table, delivery apps, voice.
- **By payment**: cash, card on the terminal, card (Stripe), loyalty points, delivery app, with
  tips and refunds.
- **By staff** and **By shift**: see below.

### What can and can't be said about staff

The till does not ask who is using it, so no order records who rang it up. The reports say only
what is recorded:

- **Per till per day** (By shift): orders, paid sales, cash, card, tips and refunds for each till
  on each business date, with the first and last order time.
- **Per person** (By staff): days clocked on and hours worked against the roster, timesheets
  approved, and the voids, discounts, refunds and "item taken off after the kitchen had it" that a
  **manager's PIN approved**.
- Anything done before the venue had a manager shows under "No manager recorded".
- Not available: sales, tips or payments per person, and sales while someone was clocked on. With
  several people on, or an owner serving without clocking on, it would be a guess.

## Export

**Download export** (Sales page) gives one JSON file with everything the venue holds: venue
details, tills, staff, tables, menu (with modifiers, which items use them and every menu change),
customers and loyalty points, orders with their lines, payments, discounts and refunds, rostered
shifts, clock-on and clock-off entries, timesheets, deliveries, delivery-app orders, the
accounting link, the request board, and the event log (the tills' own record of everything).

Left out on purpose: staff PIN hashes, till sign-in tokens and pairing codes, and the Xero
refresh token. They would let someone sign in as you. Syncing bookkeeping (`sync_counter`) is
rebuilt from the event log.
