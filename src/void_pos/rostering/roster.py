"""The roster as the back office works on it: shifts over a range of days, typed in the
venue's own clock time, with the hours and the estimated wage cost they add up to.

A shift is entered as a local date, a start and an end ("5:00 pm to 10:00 pm on the 7th");
an end at or before the start means it finishes the next day. Times are stored UTC by
``service.schedule_shift`` like every other shift, so a Deputy pull and a hand-made roster
share one table.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..clock import as_aware
from ..errors import Conflict, InvalidRequest, NotFound
from ..models import ClockEntry, Location, RosteredShift, Staff
from ..staff import list_staff
from .pay import WorkSpan, unpaid_break
from .paysetup import PayContext, load_pay_context
from .service import schedule_shift

MAX_SHIFT_MINUTES = 18 * 60  # longer than this is a typo, not a shift
MAX_RANGE_DAYS = 62


def to_utc(timezone: str, day: date, at: time) -> datetime:
    """A wall-clock time on a local date, as the UTC instant that is stored."""
    return datetime.combine(day, at.replace(tzinfo=None), tzinfo=ZoneInfo(timezone)).astimezone(UTC)


def to_local(timezone: str, value: datetime) -> datetime:
    """A stored time on the location's own clock."""
    return as_aware(value).astimezone(ZoneInfo(timezone))


def check_range(start: date, end: date) -> None:
    if end < start:
        raise InvalidRequest("the range ends before it starts", code="invalid_range")
    if (end - start).days >= MAX_RANGE_DAYS:
        raise InvalidRequest(
            f"ask for at most {MAX_RANGE_DAYS} days at a time", code="invalid_range"
        )


def _location(session: Session, location_id: str) -> Location:
    location = session.get(Location, location_id)
    if location is None:
        raise NotFound("location not found")
    return location


def get_shift(session: Session, shift_id: str) -> RosteredShift:
    shift = session.get(RosteredShift, shift_id)
    if shift is None:
        raise NotFound("shift not found")
    return shift


def shifts_between(
    session: Session, location_id: str, start: date, end: date, *, staff_id: str | None = None
) -> list[RosteredShift]:
    """Shifts whose business date is from ``start`` to ``end`` inclusive, in time order."""
    stmt = select(RosteredShift).where(
        RosteredShift.location_id == location_id,
        RosteredShift.business_date >= start,
        RosteredShift.business_date <= end,
    )
    if staff_id is not None:
        stmt = stmt.where(RosteredShift.staff_id == staff_id)
    return list(session.scalars(stmt.order_by(RosteredShift.starts_at, RosteredShift.id)).all())


def _span(timezone: str, day: date, start: time, end: time) -> tuple[datetime, datetime]:
    starts_at = to_utc(timezone, day, start)
    end_day = day if end > start else day + timedelta(days=1)
    ends_at = to_utc(timezone, end_day, end)
    minutes = int((ends_at - starts_at).total_seconds() // 60)
    if minutes <= 0:
        raise InvalidRequest("a shift must end after it starts", code="invalid_shift_times")
    if minutes > MAX_SHIFT_MINUTES:
        raise InvalidRequest(
            f"that shift is {minutes // 60} hours long; check the start and end times",
            code="invalid_shift_times",
        )
    return starts_at, ends_at


def _active_staff(session: Session, location_id: str, staff_id: str) -> Staff:
    person = session.get(Staff, staff_id)
    if person is None or person.location_id != location_id:
        raise NotFound("staff member not found at this location")
    if not person.active:
        raise Conflict(
            f"{person.name} is deactivated, so can't be rostered", code="staff_inactive"
        )
    return person


def _overlapping(
    session: Session,
    location_id: str,
    staff_id: str,
    starts_at: datetime,
    ends_at: datetime,
    *,
    other_than: str | None = None,
) -> RosteredShift | None:
    """A shift this person already has that the new times would run into."""
    day = starts_at.date()
    nearby = shifts_between(
        session, location_id, day - timedelta(days=2), day + timedelta(days=2), staff_id=staff_id
    )
    for shift in nearby:
        if shift.id == other_than:
            continue
        if as_aware(shift.starts_at) < ends_at and as_aware(shift.ends_at) > starts_at:
            return shift
    return None


def _refuse_overlap(timezone: str, name: str, clash: RosteredShift) -> Conflict:
    start, end = to_local(timezone, clash.starts_at), to_local(timezone, clash.ends_at)
    return Conflict(
        f"{name} is already rostered {start:%H:%M}-{end:%H:%M} on {clash.business_date}",
        code="shift_overlap",
    )


def add_shift(
    session: Session,
    *,
    location_id: str,
    staff_id: str,
    day: date,
    start: time,
    end: time,
    role: str | None = None,
    notes: str | None = None,
) -> RosteredShift:
    """Roster an active staff member on, by the venue's clock. Refuses a shift that runs
    into one they already have."""
    location = _location(session, location_id)
    person = _active_staff(session, location_id, staff_id)
    starts_at, ends_at = _span(location.timezone, day, start, end)
    clash = _overlapping(session, location_id, staff_id, starts_at, ends_at)
    if clash is not None:
        raise _refuse_overlap(location.timezone, person.name, clash)
    return schedule_shift(
        session,
        location_id=location_id,
        staff_id=staff_id,
        starts_at=starts_at,
        ends_at=ends_at,
        role=(role or "").strip() or None,
        notes=(notes or "").strip() or None,
    )


def change_shift(session: Session, shift_id: str, fields: dict[str, Any]) -> RosteredShift:
    """Change a shift: any of ``staff_id``, ``day``, ``start``, ``end``, ``role``, ``notes``.
    Times left out keep their local values. A shift pulled from Deputy stays tied to its
    Deputy roster, so the next pull brings Deputy's version back."""
    shift = get_shift(session, shift_id)
    location = _location(session, shift.location_id)
    tz = location.timezone
    staff_id = fields.get("staff_id") or shift.staff_id
    person = (
        _active_staff(session, shift.location_id, staff_id)
        if staff_id != shift.staff_id
        else session.get(Staff, staff_id)
    )
    assert person is not None
    day = fields.get("day") or shift.business_date
    start = fields.get("start") or to_local(tz, shift.starts_at).time().replace(second=0, microsecond=0)
    end = fields.get("end") or to_local(tz, shift.ends_at).time().replace(second=0, microsecond=0)
    if any(key in fields for key in ("day", "start", "end", "staff_id")):
        starts_at, ends_at = _span(tz, day, start, end)
        clash = _overlapping(
            session, shift.location_id, staff_id, starts_at, ends_at, other_than=shift.id
        )
        if clash is not None:
            raise _refuse_overlap(tz, person.name, clash)
        shift.staff_id = staff_id
        shift.starts_at = starts_at
        shift.ends_at = ends_at
        shift.business_date = day
    if "role" in fields:
        shift.role = (fields["role"] or "").strip() or None
    if "notes" in fields:
        shift.notes = (fields["notes"] or "").strip() or None
    session.flush()
    return shift


def remove_shift(session: Session, shift_id: str) -> None:
    """Take a shift off the roster. Clock entries worked against it stay, unlinked."""
    shift = get_shift(session, shift_id)
    session.execute(
        update(ClockEntry).where(ClockEntry.shift_id == shift.id).values(shift_id=None)
    )
    session.delete(shift)
    session.flush()


# --- copy a week ------------------------------------------------------------------------


@dataclass(frozen=True)
class SkippedShift:
    staff_name: str
    day: date  # the day it would have landed on
    reason: str


@dataclass
class CopyResult:
    created: list[RosteredShift] = field(default_factory=list)
    skipped: list[SkippedShift] = field(default_factory=list)


def copy_week(
    session: Session, *, location_id: str, from_start: date, to_start: date
) -> CopyResult:
    """Copy the seven days from ``from_start`` onto the seven from ``to_start``, a whole
    number of weeks away, keeping each shift's weekday and clock times.

    Safe to press twice: a shift the person already has at those times (or one it would
    run into) is skipped, as is anyone since deactivated. Copies are ordinary hand-made
    shifts, whatever the original's source.
    """
    location = _location(session, location_id)
    days = (to_start - from_start).days
    if days == 0 or days % 7 != 0:
        raise InvalidRequest(
            "copy onto a week that starts a whole number of weeks away", code="invalid_range"
        )
    tz = location.timezone
    names = {p.id: p for p in list_staff(session, location_id, include_inactive=True)}
    result = CopyResult()
    source = shifts_between(session, location_id, from_start, from_start + timedelta(days=6))
    for shift in source:
        person = names.get(shift.staff_id)
        day = shift.business_date + timedelta(days=days)
        if person is None or not person.active:
            result.skipped.append(
                SkippedShift(person.name if person else "Someone", day, "no longer works here")
            )
            continue
        start = to_local(tz, shift.starts_at).time().replace(second=0, microsecond=0)
        end = to_local(tz, shift.ends_at).time().replace(second=0, microsecond=0)
        starts_at, ends_at = _span(tz, day, start, end)
        if _overlapping(session, location_id, shift.staff_id, starts_at, ends_at) is not None:
            result.skipped.append(SkippedShift(person.name, day, "already rostered then"))
            continue
        result.created.append(
            schedule_shift(
                session,
                location_id=location_id,
                staff_id=shift.staff_id,
                starts_at=starts_at,
                ends_at=ends_at,
                role=shift.role,
                notes=shift.notes,
            )
        )
    return result


# --- the roster with its totals ---------------------------------------------------------


@dataclass
class PersonTotal:
    staff: Staff
    hourly_rate_cents: int | None
    minutes: int = 0  # rostered, start to end
    paid_minutes: int = 0  # less the unpaid break the rules would take
    cost_cents: int | None = None  # None with no rate


@dataclass
class DayTotal:
    day: date
    holiday: bool
    holiday_name: str | None
    minutes: int = 0
    paid_minutes: int = 0
    cost_cents: int = 0  # of the people who have a rate


@dataclass
class RosterView:
    start: date
    end: date
    timezone: str
    shifts: list[RosteredShift]
    people: list[PersonTotal]
    days: list[DayTotal]
    rates_set: bool  # anyone at the location has a rate, so costs are worth showing
    missing_rates: list[str]  # rostered with no rate while others have one: left out of the cost

    @property
    def total_minutes(self) -> int:
        return sum(day.minutes for day in self.days)

    @property
    def total_paid_minutes(self) -> int:
        return sum(day.paid_minutes for day in self.days)

    @property
    def total_cost_cents(self) -> int:
        return sum(day.cost_cents for day in self.days)


def shift_minutes(shift: RosteredShift) -> int:
    return int((as_aware(shift.ends_at) - as_aware(shift.starts_at)).total_seconds() // 60)


def roster_view(
    session: Session,
    location_id: str,
    start: date,
    end: date,
    *,
    pay: PayContext | None = None,
) -> RosterView:
    """The shifts from ``start`` to ``end`` with hours per person and per day, and what
    they are estimated to cost under the location's pay rules. Everyone active is listed,
    rostered or not, so the grid has a row to add their first shift to."""
    check_range(start, end)
    pay = pay or load_pay_context(session, location_id)
    shifts = shifts_between(session, location_id, start, end)
    rostered = {shift.staff_id for shift in shifts}
    people = {
        person.id: PersonTotal(person, pay.rates.get(person.id))
        for person in list_staff(session, location_id, include_inactive=True)
        if person.active or person.id in rostered
    }
    days = {
        day: DayTotal(day, day in pay.holidays, pay.holidays.get(day))
        for day in (start + timedelta(days=n) for n in range((end - start).days + 1))
    }

    by_person_day: dict[tuple[str, date], list[RosteredShift]] = {}
    for shift in shifts:
        by_person_day.setdefault((shift.staff_id, shift.business_date), []).append(shift)
    for (staff_id, day), group in by_person_day.items():
        spans = [
            WorkSpan(
                as_aware(shift.starts_at),
                as_aware(shift.ends_at),
                unpaid_break(pay.rules, shift_minutes(shift)),
            )
            for shift in group
        ]
        lines, cost = pay.estimate(staff_id, spans)
        minutes = sum(span.minutes for span in spans)
        paid = sum(line.minutes for line in lines)
        person, total = people[staff_id], days[day]
        person.minutes += minutes
        person.paid_minutes += paid
        total.minutes += minutes
        total.paid_minutes += paid
        if cost is not None:
            person.cost_cents = (person.cost_cents or 0) + cost
            total.cost_cents += cost

    ordered = sorted(people.values(), key=lambda p: (p.staff.name.casefold(), p.staff.id))
    return RosterView(
        start=start,
        end=end,
        timezone=pay.timezone,
        shifts=shifts,
        people=ordered,
        days=list(days.values()),
        rates_set=bool(pay.rates),
        missing_rates=(
            [p.staff.name for p in ordered if p.minutes > 0 and p.hourly_rate_cents is None]
            if pay.rates
            else []
        ),
    )
