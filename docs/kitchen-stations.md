# Kitchen stations: more than one kitchen printer

If your kitchen has one printer, you do not need this. Orders print on it as they always have.

If you have more than one (a grill and a bar, say), add each as a **station** and the tills will
print a separate ticket for each, headed with the station's name. Items are sent to a station by
their menu category.

## Setting it up

1. In the back office open **Kitchen**.
2. Add a station for each place that makes food or drinks. Type the printer's address (for
   example `192.168.1.50`). Leave the address empty for a station that only uses the kitchen
   screen: nothing prints for it.
3. The first station you add is the **default**. It gets every category you have not sent
   anywhere else. You can make a different station the default later.
4. Under **Which station makes what**, pick a station for each menu category. A modifier
   ("no ice", "extra hot") always goes with its dish.
5. Press **Print a test page** on each station to check the printer and the address.

Removing a station sends its categories back to the default. The default station can only be
removed once it is the last one, which returns you to the single kitchen printer.

## Sending to the kitchen

Each station gets only its own items. An order with food and drinks prints two tickets. Void
tickets and "cancel" tickets for items taken off an order go to the same stations as the
original items.

If one printer is off, the other stations still print and the order is still sent. The till
is told which station did not print, so you can pass that ticket on by hand (the item still
shows on the kitchen screen). If every printer that should print is off, the order is not
sent and you can try again, just as with a single printer.

## The kitchen screen

When stations exist, the kitchen screen shows **All** and one button per station. Pick a
station to see only its items. The screen remembers the choice on that device. **Done** on a
station finishes only that station's items: the same order stays on the other stations'
screens until they are done too. **All** works as before and its **Done** finishes the whole
order.

## From the command line

`void-pos print-test --station Grill` sends a test page to that station's printer.

## Online, QR and delivery-app orders

Orders from a table's QR code and orders from delivery apps print the same way: one ticket per
station. A delivery-app ticket is headed "ONLINE". With no stations set up they print on the
single kitchen printer as before.
