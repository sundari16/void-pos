"""Where a location's pay settings are kept: its pay rules, the dates it treats as public
holidays and each staff member's base hourly rate. ``pay.py`` does the arithmetic; this
reads and writes what it needs.

Everything is optional. A location with nothing set has the neutral rules, no holidays and
no rates, so hours are counted and nothing is costed.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..errors import Conflict, InvalidRequest, NotFound
from ..models import Location, Staff
from ..models.rostering import PayRules, PublicHoliday, StaffPayRate
from .pay import MAX_PCT, MIN_PCT, PayLine, RuleSet, WorkSpan, estimate

MAX_HOURLY_RATE_CENTS = 100_000  # $1,000 an hour: a typo guard, not a pay scale
MAX_DAY_MINUTES = 24 * 60
MAX_BREAK_MINUTES = 240


def _location(session: Session, location_id: str) -> Location:
    location = session.get(Location, location_id)
    if location is None:
        raise NotFound("location not found")
    return location


# --- pay rules --------------------------------------------------------------------------


def _as_rules(row: PayRules | None) -> RuleSet:
    if row is None:
        return RuleSet()
    return RuleSet(
        saturday_pct=row.saturday_pct,
        sunday_pct=row.sunday_pct,
        public_holiday_pct=row.public_holiday_pct,
        evening_from=row.evening_from,
        evening_to=row.evening_to,
        evening_pct=row.evening_pct,
        overtime_after_minutes=row.overtime_after_minutes,
        overtime_pct=row.overtime_pct,
        break_after_minutes=row.break_after_minutes,
        break_minutes=row.break_minutes,
    )


def _rules_row(session: Session, location_id: str) -> PayRules | None:
    return session.scalars(select(PayRules).where(PayRules.location_id == location_id)).first()


def get_rules(session: Session, location_id: str) -> RuleSet:
    """The location's pay rules; the neutral defaults when none were ever saved."""
    _location(session, location_id)
    return _as_rules(_rules_row(session, location_id))


def _bad(message: str) -> InvalidRequest:
    return InvalidRequest(message, code="invalid_pay_rules")


def check_rules(rules: RuleSet) -> RuleSet:
    """The rules as they will be stored, or InvalidRequest saying what to fix."""
    for label, pct in (
        ("Saturday", rules.saturday_pct),
        ("Sunday", rules.sunday_pct),
        ("public holiday", rules.public_holiday_pct),
        ("evening", rules.evening_pct),
        ("overtime", rules.overtime_pct),
    ):
        if not MIN_PCT <= pct <= MAX_PCT:
            raise _bad(
                f"the {label} rate is a percentage of the base rate from {MIN_PCT} to "
                f"{MAX_PCT} (100 = the base rate, 150 = time and a half)"
            )
    if (rules.evening_from is None) != (rules.evening_to is None):
        raise _bad("give the evening loading both a start and an end time, or neither")
    if rules.evening_from is not None and rules.evening_from == rules.evening_to:
        raise _bad("the evening loading can't start and end at the same time")
    if rules.evening_from is None and rules.evening_pct != 100:
        raise _bad("give the evening loading a start and an end time")
    if rules.overtime_after_minutes is not None and not (
        1 <= rules.overtime_after_minutes <= MAX_DAY_MINUTES
    ):
        raise _bad("overtime starts after between 1 minute and 24 hours of paid time in a day")
    if rules.overtime_after_minutes is None and rules.overtime_pct != 100:
        raise _bad("say after how many hours in a day overtime starts")
    if rules.break_after_minutes is None:
        if rules.break_minutes != 0:
            raise _bad("say how long a shift must be before the unpaid break applies")
        return rules
    if not 1 <= rules.break_after_minutes <= MAX_DAY_MINUTES:
        raise _bad("the unpaid break applies to shifts longer than 1 minute to 24 hours")
    if not 1 <= rules.break_minutes <= MAX_BREAK_MINUTES:
        raise _bad(f"an unpaid break is 1 to {MAX_BREAK_MINUTES} minutes")
    if rules.break_minutes >= rules.break_after_minutes:
        raise _bad("the unpaid break must be shorter than the shift it applies to")
    return rules


def set_rules(session: Session, location_id: str, rules: RuleSet) -> RuleSet:
    """Save the location's pay rules (all of them at once)."""
    _location(session, location_id)
    rules = check_rules(rules)
    row = _rules_row(session, location_id)
    if row is None:
        row = PayRules(location_id=location_id)
        session.add(row)
    row.saturday_pct = rules.saturday_pct
    row.sunday_pct = rules.sunday_pct
    row.public_holiday_pct = rules.public_holiday_pct
    row.evening_from = rules.evening_from
    row.evening_to = rules.evening_to
    row.evening_pct = rules.evening_pct
    row.overtime_after_minutes = rules.overtime_after_minutes
    row.overtime_pct = rules.overtime_pct
    row.break_after_minutes = rules.break_after_minutes
    row.break_minutes = rules.break_minutes
    session.flush()
    return rules


# --- public holidays --------------------------------------------------------------------


def list_holidays(
    session: Session, location_id: str, *, start: date | None = None, end: date | None = None
) -> list[PublicHoliday]:
    stmt = select(PublicHoliday).where(PublicHoliday.location_id == location_id)
    if start is not None:
        stmt = stmt.where(PublicHoliday.holiday_date >= start)
    if end is not None:
        stmt = stmt.where(PublicHoliday.holiday_date <= end)
    return list(session.scalars(stmt.order_by(PublicHoliday.holiday_date)).all())


def add_holiday(
    session: Session, location_id: str, *, holiday_date: date, name: str | None = None
) -> PublicHoliday:
    _location(session, location_id)
    if list_holidays(session, location_id, start=holiday_date, end=holiday_date):
        raise Conflict(f"{holiday_date} is already listed as a public holiday", code="holiday_exists")
    holiday = PublicHoliday(
        location_id=location_id, holiday_date=holiday_date, name=(name or "").strip() or None
    )
    session.add(holiday)
    session.flush()
    return holiday


def remove_holiday(session: Session, holiday_id: str) -> None:
    holiday = session.get(PublicHoliday, holiday_id)
    if holiday is None:
        raise NotFound("public holiday not found")
    session.delete(holiday)
    session.flush()


# --- hourly rates -----------------------------------------------------------------------


def pay_rates(session: Session, location_id: str) -> dict[str, int]:
    """staff id -> base hourly rate in cents, for those with one."""
    rows = session.scalars(select(StaffPayRate).where(StaffPayRate.location_id == location_id))
    return {row.staff_id: row.hourly_rate_cents for row in rows}


def set_pay_rate(session: Session, staff_id: str, hourly_rate_cents: int | None) -> int | None:
    """Set a staff member's base hourly rate in cents; None clears it."""
    person = session.get(Staff, staff_id)
    if person is None:
        raise NotFound("staff member not found")
    row = session.scalars(select(StaffPayRate).where(StaffPayRate.staff_id == staff_id)).first()
    if hourly_rate_cents is None:
        if row is not None:
            session.delete(row)
            session.flush()
        return None
    if not 0 <= hourly_rate_cents <= MAX_HOURLY_RATE_CENTS:
        raise InvalidRequest(
            "an hourly rate is from $0 to $1,000, in cents", code="invalid_pay_rate"
        )
    if row is None:
        row = StaffPayRate(location_id=person.location_id, staff_id=staff_id)
        session.add(row)
    row.hourly_rate_cents = hourly_rate_cents
    session.flush()
    return hourly_rate_cents


# --- everything an estimate needs, read once --------------------------------------------


@dataclass(frozen=True)
class PayContext:
    """A location's pay settings, loaded once to cost many days."""

    timezone: str
    rules: RuleSet = field(default_factory=RuleSet)
    holidays: dict[date, str | None] = field(default_factory=dict)  # date -> its name
    rates: dict[str, int] = field(default_factory=dict)

    def estimate(
        self, staff_id: str, spans: Iterable[WorkSpan]
    ) -> tuple[list[PayLine], int | None]:
        """One person's day as pay lines and an estimated gross (None with no rate)."""
        return estimate(
            spans, self.rules, self.timezone, self.holidays.keys(), self.rates.get(staff_id)
        )


def load_pay_context(session: Session, location_id: str) -> PayContext:
    location = _location(session, location_id)
    return PayContext(
        timezone=location.timezone,
        rules=_as_rules(_rules_row(session, location_id)),
        holidays={h.holiday_date: h.name for h in list_holidays(session, location_id)},
        rates=pay_rates(session, location_id),
    )
