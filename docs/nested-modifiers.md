# Choices inside choices (nested modifiers)

Some dishes need a second question. A thali comes with a curry, and the curry comes in a
spice level:

```
Thali
  + Butter Chicken        (from "Choose curry")
      + Medium            (from "Spice level")
      + 2x Extra ghee     (from "Add-ons")
```

Void POS calls this a nested modifier. A modifier (Butter Chicken) can ask for more once it
is chosen. The till asks the second question only when it matters: pick Dal instead and no
spice level is asked, unless you set one up for Dal too.

## Setting it up

In the back office, open **Menu**, then the **Modifier groups** tab.

1. Make the groups as usual. For the example: "Choose curry" with Butter Chicken and Dal,
   and "Spice level" with Mild, Medium and Hot. Set the fewest and most choices on each
   group ("Spice level": fewest 1, most 1 makes it a must-pick-one).
2. Put "Choose curry" on the Thali with **Offer on**, as you would any group.
3. On the Butter Chicken row, press **Then ask…**, pick "Spice level" and press **Add**.

Butter Chicken now shows **Then ask: Spice level**. Press the **×** beside a group to stop
asking for it. The card for "Spice level" says where it is used: "Asked after Butter
Chicken".

The same group can be used in many places. "Spice level" can sit straight on the Masala
Dosa, and be asked after Butter Chicken, and be asked after Dal. Change the group once and
it changes everywhere.

Every one of these steps is in the **Changes** tab ("Butter Chicken: now asks for 'Spice
level'") and can be undone there like any other menu change.

## The limits

- **Two questions deep, no further.** An item, its modifier, and that modifier's own
  choice. A choice that is itself asked after a modifier can't ask a third question, so the
  editor doesn't offer it. This also means choices can never loop back on themselves.
- A group that is already asked after a modifier can't be removed from the menu history by
  undoing its creation until you take it off that modifier.
- The modifier spreadsheet import does not set up nesting. Import the groups, then link
  them in the back office.

## Taking an order

On the till, tap the item. When staff pick Butter Chicken, "Spice level for Butter Chicken"
appears straight under the curry choices. **Add to order** stays greyed out, with the
reason shown ("Choose one from Spice level for Butter Chicken"), until every must-pick
group is answered. Changing the curry clears what was picked under the old one.

The online ordering page and the phone and tablet till ask the same questions.

## Prices and quantities

A choice is priced per one of what it sits under. Two thalis, each with one Butter Chicken,
each with two extra ghee at $1.50, is four extra ghee: $6.00. The order total, GST, the
receipt and the end-of-day figures all count it that way. In the revenue-by-class report a
nested choice counts in its own category if it has one, otherwise in its modifier's, and
otherwise in the item's.

## Where it shows

- **Kitchen ticket and kitchen screen:** the second-level choice is printed one step
  further in, under its modifier, using the kitchen names:

  ```
  2x Thali
    + BUTTER CKN
      + MED
      + 2x Extra ghee
  ```

- **Receipt:** the same layout, with the price beside any choice that costs extra.
- **Back office, Sales:** opening an order shows every level with its amount.
- **Export:** each order line carries the id of the line it sits under
  (`parent_line_id`), so a nested choice points at its modifier's line. The menu export
  lists which modifier asks for which group (`modifier_modifier_groups`).

## Changing or taking off

To change a choice after the order is placed, take the item off and add it again, as with
any modifier. Taking an item off takes its modifiers and their choices with it, and the
kitchen's CANCEL ticket shows all of them.

## Things to know

- The phone assistant does not ask second questions yet. If a phone order picks a modifier
  whose second question is a must-pick, it is refused the same way a missing spice level is
  today, and staff ring it up on the till. Keep must-pick second questions off modifiers
  you expect phone orders to use, or make them optional (fewest 0).
- Delivery apps (Uber Eats, DoorDash, Menulog) get the first-level choices only: the menu
  sent to them does not include second questions, and their orders arrive as the app sends
  them.
- Menus and orders with ordinary one-level modifiers work exactly as before. Nothing needs
  to be changed for them.
