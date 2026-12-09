# Delivery-app orders on the till

Uber Eats, DoorDash and Menulog each put their orders on their own tablet. When that app
is not connected to Void POS (or its connection is down), your staff type the order into
the till. This page explains how to do it so the platform's money stays separate from your
cash and card takings.

Nothing changes for a venue that never uses this.

## Keying in an order

1. On the till, tap **From a delivery app**.
2. Pick the app, type the **order code** shown on the app's tablet, and (if you like) the
   customer's name. Tap **Start the order**.
3. Add the items the tablet shows, then tap **Place order**.

The till then settles the order as **paid by the app** and sends it to the kitchen. You
do not take cash or card: the app already charged the customer.

The order shows the app's name and code:

- on the till, in **Open orders** and at the top of the order;
- on the kitchen screen, with the customer's name if you typed it;
- in the back office, in the order's details.

If the till cannot finish settling (for example the Wi-Fi drops), the order stays open and
a button, **Settle as paid by ...**, appears. Tap it to finish.

## The same code only once a day

The till refuses an order code that was already keyed for the same app on the same
business day, and says so: it is almost always a double entry. Codes may repeat on a later
day, and two different apps may use the same code.

An order that was never settled (for example voided straight away) does not use up its
code. Once an order is settled, its code is taken for the day, even if it is refunded later.

## At close-out

The shift close-out lists **Uber Eats**, **DoorDash** and **Menulog** as their own lines
under "Payments by provider", apart from **Cash** and **Card on terminal**. The totals for
sales and GST include these orders. Compare those lines with the app's own payout report.

Orders that arrive through a live connection show under **Delivery app** instead of the
app's name.

## Limits

- Refunds of an app order are recorded on the till; the app refunds its own customer.
- The duplicate check runs when the order is settled on the server. A till working offline
  does not check until it reconnects.
