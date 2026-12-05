"""Estimating what hours cost: the venue's own pay rules applied to time worked or rostered.

This is arithmetic on the numbers the venue types in. It is an estimate to check a roster
or a timesheet against, not payroll and not advice: nothing here knows an award.

The rules, all off until the venue sets them:

- a **base hourly rate** per staff member (cents);
- a **percentage of that rate** for Saturdays, Sundays and the dates the venue lists as
  public holidays (150 = time and a half);
- an **evening loading**: a daily local-time window and its percentage;
- **daily overtime**: paid minutes in one day past a threshold, and their percentage;
- an **unpaid break**: a shift longer than a threshold has so many minutes unpaid.

Every paid minute falls in exactly one rate class. When more than one rule covers a minute
(a Sunday evening, overtime on a public holiday) the highest percentage applies; rates are
never multiplied together. A rule left at 100% (or with no window or threshold) is off, so
with nothing set every minute is ``ordinary``.

Pure functions: no database, no clock.
"""

from __future__ import annotations

from collections.abc import Iterable
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from ..clock import as_aware

ORDINARY = "ordinary"
EVENING = "evening"
SATURDAY = "saturday"
SUNDAY = "sunday"
PUBLIC_HOLIDAY = "public_holiday"
OVERTIME = "overtime"

# The order they are listed in, on screen and in the CSV.
RATE_CLASSES = (ORDINARY, EVENING, SATURDAY, SUNDAY, PUBLIC_HOLIDAY, OVERTIME)
RATE_CLASS_LABELS = {
    ORDINARY: "Ordinary",
    EVENING: "Evening",
    SATURDAY: "Saturday",
    SUNDAY: "Sunday",
    PUBLIC_HOLIDAY: "Public holiday",
    OVERTIME: "Overtime",
}
# Which class names a minute when two rules pay the same percentage.
_TIE_ORDER = (PUBLIC_HOLIDAY, SUNDAY, SATURDAY, OVERTIME, EVENING)

MIN_PCT, MAX_PCT = 100, 1000


@dataclass(frozen=True)
class RuleSet:
    """A location's pay rules. The defaults are neutral: nothing but the base rate."""

    saturday_pct: int = 100
    sunday_pct: int = 100
    public_holiday_pct: int = 100
    evening_from: time | None = None
    evening_to: time | None = None
    evening_pct: int = 100
    overtime_after_minutes: int | None = None
    overtime_pct: int = 100
    break_after_minutes: int | None = None
    break_minutes: int = 0

    def pct(self, rate_class: str) -> int:
        return {
            ORDINARY: 100,
            EVENING: self.evening_pct,
            SATURDAY: self.saturday_pct,
            SUNDAY: self.sunday_pct,
            PUBLIC_HOLIDAY: self.public_holiday_pct,
            OVERTIME: self.overtime_pct,
        }[rate_class]

    @property
    def neutral(self) -> bool:
        return self == RuleSet()


@dataclass(frozen=True)
class WorkSpan:
    """One stretch of work: a closed clock entry or a rostered shift. Times are aware."""

    start: datetime
    end: datetime
    break_minutes: int = 0

    @property
    def minutes(self) -> int:
        return max(int((as_aware(self.end) - as_aware(self.start)).total_seconds() // 60), 0)


@dataclass(frozen=True)
class PayLine:
    """Paid minutes in one rate class and what they come to (None with no rate set)."""

    rate_class: str
    minutes: int
    pct: int
    cents: int | None

    def as_dict(self) -> dict[str, object]:
        return {
            "rate_class": self.rate_class,
            "minutes": self.minutes,
            "pct": self.pct,
            "cents": self.cents,
        }


def unpaid_break(rules: RuleSet, worked_minutes: int) -> int:
    """The unpaid break the rule gives a shift this long: 0 with the rule off or a shift
    at or under the threshold. Never the whole shift."""
    if rules.break_after_minutes is None or rules.break_minutes <= 0:
        return 0
    if worked_minutes <= rules.break_after_minutes:
        return 0
    return min(rules.break_minutes, max(worked_minutes - 1, 0))


def _in_window(at: time, start: time, end: time) -> bool:
    """Inside a daily window from ``start`` (inclusive) to ``end`` (exclusive); one that
    ends before it starts runs past midnight."""
    if start < end:
        return start <= at < end
    return at >= start or at < end


def _covers(
    rate_class: str, local: datetime, rules: RuleSet, holidays: AbstractSet[date], overtime: bool
) -> bool:
    if rate_class == PUBLIC_HOLIDAY:
        return local.date() in holidays
    if rate_class == SUNDAY:
        return local.weekday() == 6
    if rate_class == SATURDAY:
        return local.weekday() == 5
    if rate_class == OVERTIME:
        return overtime
    if rate_class == EVENING:
        return (
            rules.evening_from is not None
            and rules.evening_to is not None
            and rules.evening_from != rules.evening_to
            and _in_window(local.time(), rules.evening_from, rules.evening_to)
        )
    return False


def _class_of(local: datetime, rules: RuleSet, holidays: AbstractSet[date], overtime: bool) -> str:
    """The rate class of one paid minute: the highest-paying rule that covers it, the
    earlier in ``_TIE_ORDER`` when two pay the same."""
    best, best_pct = ORDINARY, 100
    for rate_class in _TIE_ORDER:
        if not _covers(rate_class, local, rules, holidays, overtime):
            continue
        pct = rules.pct(rate_class)
        # A day or evening rule is off until its percentage is raised above 100. Overtime
        # is switched on by its threshold, so its minutes are named even at 100%.
        if pct > best_pct or (rate_class == OVERTIME and best == ORDINARY):
            best, best_pct = rate_class, pct
    return best


def classify(
    spans: Iterable[WorkSpan], rules: RuleSet, timezone: str, holidays: AbstractSet[date] = frozenset()
) -> dict[str, int]:
    """One person's day of work as paid minutes per rate class.

    Each span's unpaid break is taken out of its middle (where a meal break usually falls).
    Days and the evening window follow the location's clock, minute by minute, so a shift
    that runs past midnight on a Saturday is Sunday from midnight. Overtime counts paid
    minutes across the day's spans in the order they were worked.
    """
    zone = ZoneInfo(timezone)
    minutes: dict[str, int] = {}
    paid_so_far = 0
    for span in sorted(spans, key=lambda s: as_aware(s.start)):
        total = span.minutes
        unpaid = min(max(span.break_minutes, 0), total)
        break_start = (total - unpaid) // 2
        start = as_aware(span.start)
        for index in range(total):
            if break_start <= index < break_start + unpaid:
                continue
            local = (start + timedelta(minutes=index)).astimezone(zone)
            overtime = (
                rules.overtime_after_minutes is not None
                and paid_so_far >= rules.overtime_after_minutes
            )
            rate_class = _class_of(local, rules, holidays, overtime)
            minutes[rate_class] = minutes.get(rate_class, 0) + 1
            paid_so_far += 1
    return minutes


def _cents(minutes: int, pct: int, hourly_rate_cents: int) -> int:
    """minutes x rate x pct, in whole cents, halves rounded up. Integer arithmetic."""
    return (minutes * pct * hourly_rate_cents + 3000) // 6000


def price(
    minutes_by_class: dict[str, int], rules: RuleSet, hourly_rate_cents: int | None
) -> tuple[list[PayLine], int | None]:
    """The lines of a pay estimate and their total. Each class is rounded to the cent on
    its own and the total is their sum, so what is shown always adds up. With no rate the
    hours are still split by class, with no money against them."""
    lines: list[PayLine] = []
    for rate_class in RATE_CLASSES:
        worked = minutes_by_class.get(rate_class, 0)
        if worked <= 0:
            continue
        pct = rules.pct(rate_class)
        cents = None if hourly_rate_cents is None else _cents(worked, pct, hourly_rate_cents)
        lines.append(PayLine(rate_class, worked, pct, cents))
    if hourly_rate_cents is None:
        return lines, None
    return lines, sum(line.cents or 0 for line in lines)


def estimate(
    spans: Iterable[WorkSpan],
    rules: RuleSet,
    timezone: str,
    holidays: AbstractSet[date],
    hourly_rate_cents: int | None,
) -> tuple[list[PayLine], int | None]:
    """``classify`` then ``price``: one person's day as pay lines and an estimated gross."""
    return price(classify(spans, rules, timezone, holidays), rules, hourly_rate_cents)
