# Rosters, the time clock and timesheets

Plan who works when, let staff clock on and off at the till, check the hours, and hand
them to payroll. Everything here is optional. Until you set it up, the till behaves as it
always has.

## Rostering

Open **Back office > Roster**. The grid has your staff down the side and the days of the
week across the top.

- Tap **+** in a person's day to add a shift. Tap a shift to change it or remove it.
- A shift is a start and a finish on the venue's own clock. If the finish is earlier than
  the start, the shift ends the next day (a 6 pm to 1 am close shows as "+1").
- A person can't be rostered on two shifts that overlap.
- **Copy last week** puts last week's shifts onto the week you are looking at. It is safe to
  press twice: shifts that are already there are skipped, and it tells you what it skipped.
- The right-hand column and the bottom row show hours per person and per day. Once you have
  set hourly rates (below) they also show an estimated wage cost.

If you use Deputy, shifts pulled from Deputy appear here too. Changing one here is
temporary: the next Deputy pull puts Deputy's version back.

## Clocking on and off at the till

Staff tap **Clock** on the till, type their own PIN and are clocked on (if they were off)
or off (if they were on). The till answers with a clear message such as "Asha clocked in
4:02 pm". Clocking off also says how long they worked.

- A PIN is the same PIN used for the Staff page. Each person's PIN is unique.
- A second tap within a minute of clocking on is refused, so a double tap can't clock someone
  straight back off.
- A dropped connection is safe: the till sends the same tap again and the server recognises
  it, so one tap never becomes two.
- Too many wrong PINs makes that till wait a few minutes.

## Timesheets

Open **Back office > Timesheets**, pick a date range (this week, last week, last two weeks,
or your own) and the page works out each person's rostered hours against worked hours.

- Open a person to see each day, and the clock entries behind it.
- **Fix** a clock entry to change its times or its unpaid break. You must give a reason. The
  entry keeps a record of what it was before, who changed it and why, even if you later
  remove the entry.
- **Add a missed clock-on** creates an entry for someone who forgot to clock on.
- **Approve** needs a manager's PIN. You can approve one day, one person, or everything in the
  range at once. A day with someone still clocked on can't be approved until they are
  clocked off or the entry is fixed.
- An approved day is locked. **Reopen** it if a clock entry needs fixing. A day already sent
  to Deputy for payroll can't be reopened here: change it in Deputy.
- **CSV: by day** and **CSV: by person** download the range as a spreadsheet for payroll.

## Pay settings

Under **Pay settings** on the Timesheets page you can enter the numbers the wage estimate
uses. They are your own figures. Void POS does not know any award or agreement and this is
**not payroll or legal advice**: check the numbers against your own obligations.

- **Hourly rate** per person. With no rate set, a person's hours are still counted but no
  money is shown for them.
- **Saturday, Sunday and public holiday rates**, as a percentage of the hourly rate (100 is
  the normal rate, 150 is time and a half). The public holiday rate applies on the dates you
  list under **Public holidays**.
- **Evening loading**: a start time, an end time and a percentage. An end before the start
  runs past midnight.
- **Overtime**: after this many hours of paid time in a day, the rest is paid at the overtime
  percentage.
- **Unpaid break**: a shift longer than a set number of hours has so many unpaid minutes
  taken off. It is applied when someone clocks off at the till (a manager can change it) and
  to rostered hours in the roster's estimate.

Every setting starts neutral: 100 percent and no rules, so every hour is the normal rate.
When two rules cover the same hour (a Sunday evening, say) the higher one is used; rates are
never multiplied together.

Each timesheet shows its hours by rate class (ordinary, evening, Saturday, Sunday, public
holiday, overtime) and an estimated gross. Once a timesheet is approved its figures are
frozen, even if you change rates afterwards.
