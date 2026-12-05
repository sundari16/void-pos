"""The time clock on screens: staff clock themselves on and off at a till with their PIN,
and a manager fixes what the clock got wrong from the back office.

**At the till** one punch toggles: a PIN that isn't clocked on is clocked on, one that is,
is clocked off. The till mints an id for each punch and sends it again on a retry, so a
dropped connection can never turn one tap into on-then-off: a clock-on is stored under the
punch id, a clock-off remembers it.

**In the back office** an entry can be corrected, added (someone forgot to clock on) or
removed (clocked on by mistake), always with a reason, and each change keeps what the entry
was before. A day whose timesheet is approved is frozen: reopen the timesheet first.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..clock import as_aware, local_date, utcnow
from ..errors import Conflict, InvalidRequest, NotFound
from ..models import ClockEntry, Location, Staff
from ..models.rostering import ClockEntryChange
from ..staff import list_staff
from ..staff.service import pin_matches
from .pay import unpaid_break
from .paysetup import get_rules
from .service import clock_in, clock_out
from .timesheets import approved_on, refresh_day

SOURCE_TILL = "till"
SOURCE_BACKOFFICE = "backoffice"
LONG_SHIFT_MINUTES = 16 * 60  # a clock-off this long after clock-on was probably forgotten
MAX_ENTRY_MINUTES = 24 * 60
_SLACK = timedelta(minutes=1)


def _location(session: Session, location_id: str) -> Location:
    location = session.get(Location, location_id)
    if location is None:
        raise NotFound("location not found")
    return location


def _minutes(start: datetime, end: datetime) -> int:
    return int((as_aware(end) - as_aware(start)).total_seconds() // 60)


def _open_entry(session: Session, location_id: str, staff_id: str) -> ClockEntry | None:
    return session.scalars(
        select(ClockEntry).where(
            ClockEntry.location_id == location_id,
            ClockEntry.staff_id == staff_id,
            ClockEntry.clock_out_at.is_(None),
        )
    ).first()


# --- at the till ------------------------------------------------------------------------


def staff_for_pin(session: Session, location_id: str, pin: str) -> Staff | None:
    """The active staff member (any role) whose PIN this is at the location, if anyone's."""
    for person in list_staff(session, location_id):
        if pin_matches(pin, person.pin_hash):
            return person
    return None


@dataclass(frozen=True)
class Punch:
    action: str  # "in" | "out"
    staff: Staff
    entry: ClockEntry
    replayed: bool = False


def punch(
    session: Session,
    *,
    location_id: str,
    staff: Staff,
    punch_id: str,
    at: datetime | None = None,
) -> Punch:
    """Clock ``staff`` on if they are off, off if they are on. Replay-safe on ``punch_id``.

    Clocking off applies the location's unpaid-break rule to the shift just worked; the
    break is stored on the entry, where a manager can change it.
    """
    # One punch at a time per person, so two tills can't both clock them on.
    session.execute(select(Staff.id).where(Staff.id == staff.id).with_for_update())

    made = session.get(ClockEntry, punch_id)
    closed = session.scalars(
        select(ClockEntry).where(ClockEntry.clock_out_punch_id == punch_id)
    ).first()
    for entry, action in ((made, "in"), (closed, "out")):
        if entry is None:
            continue
        if entry.staff_id != staff.id or entry.location_id != location_id:
            raise Conflict("that punch id was already used", code="punch_id_reused")
        return Punch(action, staff, entry, replayed=True)

    when = as_aware(at) if at is not None else utcnow()
    current = _open_entry(session, location_id, staff.id)
    if current is None:
        entry = clock_in(
            session,
            location_id=location_id,
            staff_id=staff.id,
            at=when,
            entry_id=punch_id,
            source=SOURCE_TILL,
        )
        return Punch("in", staff, entry)

    if (when - as_aware(current.clock_in_at)) < timedelta(minutes=1):
        raise Conflict(
            f"{staff.name} clocked in less than a minute ago; wait a moment to clock out",
            code="just_clocked_in",
        )
    worked = _minutes(current.clock_in_at, when)
    entry = clock_out(
        session,
        location_id=location_id,
        staff_id=staff.id,
        at=when,
        break_minutes=unpaid_break(get_rules(session, location_id), worked),
        punch_id=punch_id,
    )
    return Punch("out", staff, entry)


def on_now(session: Session, location_id: str) -> list[tuple[ClockEntry, Staff]]:
    """Who is clocked on at the location right now, the longest on first."""
    rows = session.execute(
        select(ClockEntry, Staff)
        .join(Staff, Staff.id == ClockEntry.staff_id)
        .where(ClockEntry.location_id == location_id, ClockEntry.clock_out_at.is_(None))
        .order_by(ClockEntry.clock_in_at, ClockEntry.id)
    ).all()
    return [(entry, person) for entry, person in rows]


# --- in the back office -----------------------------------------------------------------


def get_entry(session: Session, entry_id: str) -> ClockEntry:
    entry = session.get(ClockEntry, entry_id)
    if entry is None:
        raise NotFound("clock entry not found")
    return entry


def _snapshot(entry: ClockEntry) -> dict[str, Any]:
    return {
        "clock_in_at": as_aware(entry.clock_in_at).isoformat(),
        "clock_out_at": (
            as_aware(entry.clock_out_at).isoformat() if entry.clock_out_at is not None else None
        ),
        "break_minutes": entry.break_minutes,
    }


def _check_times(clock_in_at: datetime, clock_out_at: datetime | None, break_minutes: int) -> None:
    now = utcnow()
    if clock_in_at > now + _SLACK or (clock_out_at is not None and clock_out_at > now + _SLACK):
        raise InvalidRequest("a clock time can't be in the future", code="invalid_clock_times")
    if break_minutes < 0:
        raise InvalidRequest("a break can't be negative", code="invalid_break")
    if clock_out_at is None:
        if break_minutes:
            raise InvalidRequest(
                "the break is set when they clock off; leave it at 0 until then",
                code="invalid_break",
            )
        return
    worked = _minutes(clock_in_at, clock_out_at)
    if clock_out_at <= clock_in_at or worked < 1:
        raise InvalidRequest("clock-off must be after clock-on", code="invalid_clock_times")
    if worked > MAX_ENTRY_MINUTES:
        raise InvalidRequest(
            "that is more than 24 hours on the clock; check the dates and times",
            code="invalid_clock_times",
        )
    if break_minutes >= worked:
        raise InvalidRequest("the break is longer than the shift", code="invalid_break")


def _refuse_overlap(
    session: Session,
    entry_id: str | None,
    location_id: str,
    staff_id: str,
    clock_in_at: datetime,
    clock_out_at: datetime | None,
) -> None:
    """One person can't be on the clock twice at once."""
    day = clock_in_at.date()
    others = session.scalars(
        select(ClockEntry).where(
            ClockEntry.location_id == location_id,
            ClockEntry.staff_id == staff_id,
            or_(
                ClockEntry.clock_out_at.is_(None),
                ClockEntry.business_date.between(day - timedelta(days=3), day + timedelta(days=3)),
            ),
        )
    ).all()
    for other in others:
        if other.id == entry_id:
            continue
        other_in = as_aware(other.clock_in_at)
        other_out = as_aware(other.clock_out_at) if other.clock_out_at is not None else None
        if clock_out_at is None and other_out is None:
            raise Conflict("this staff member is already clocked on", code="already_clocked_on")
        starts_before_other_ends = other_out is None or clock_in_at < other_out
        ends_after_other_starts = clock_out_at is None or clock_out_at > other_in
        if starts_before_other_ends and ends_after_other_starts:
            raise Conflict(
                "those times run into another clock entry for the same person",
                code="clock_overlap",
            )


def _refuse_approved(session: Session, location_id: str, staff_id: str, days: set[Any]) -> None:
    for day in days:
        if approved_on(session, location_id, staff_id, day):
            raise Conflict(
                f"the timesheet for {day} is approved; reopen it before changing its clock entries",
                code="timesheet_approved",
            )


def _record(
    session: Session,
    entry: ClockEntry,
    action: str,
    *,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    reason: str,
    actor: str,
) -> ClockEntryChange:
    change = ClockEntryChange(
        location_id=entry.location_id,
        clock_entry_id=entry.id,
        staff_id=entry.staff_id,
        action=action,
        before=before,
        after=after,
        reason=reason,
        actor=actor,
    )
    session.add(change)
    return change


def _reason(reason: str) -> str:
    reason = reason.strip()
    if len(reason) < 3:
        raise InvalidRequest("say why, in a few words", code="reason_required")
    return reason[:300]


def correct_entry(
    session: Session,
    entry_id: str,
    *,
    clock_in_at: datetime | None = None,
    clock_out_at: datetime | None = None,
    break_minutes: int | None = None,
    reason: str,
    actor: str = "admin",
) -> ClockEntry:
    """Correct a clock entry's times or break (whatever is given), recording what it was
    before and why. A clock-off can be set or moved but not taken away."""
    reason = _reason(reason)
    entry = get_entry(session, entry_id)
    location = _location(session, entry.location_id)
    new_in = as_aware(clock_in_at) if clock_in_at is not None else as_aware(entry.clock_in_at)
    new_out = (
        as_aware(clock_out_at)
        if clock_out_at is not None
        else (as_aware(entry.clock_out_at) if entry.clock_out_at is not None else None)
    )
    new_break = entry.break_minutes if break_minutes is None else break_minutes
    _check_times(new_in, new_out, new_break)
    old_day, new_day = entry.business_date, local_date(location.timezone, new_in)
    _refuse_approved(session, entry.location_id, entry.staff_id, {old_day, new_day})
    _refuse_overlap(session, entry.id, entry.location_id, entry.staff_id, new_in, new_out)

    before = _snapshot(entry)
    entry.clock_in_at = new_in
    entry.clock_out_at = new_out
    entry.break_minutes = new_break
    entry.business_date = new_day
    after = _snapshot(entry)
    if after == before:
        return entry
    _record(session, entry, "correct", before=before, after=after, reason=reason, actor=actor)
    session.flush()
    for day in {old_day, new_day}:
        refresh_day(session, entry.location_id, entry.staff_id, day)
    return entry


def add_entry(
    session: Session,
    *,
    location_id: str,
    staff_id: str,
    clock_in_at: datetime,
    clock_out_at: datetime | None = None,
    break_minutes: int | None = None,
    reason: str,
    actor: str = "admin",
) -> ClockEntry:
    """Add a clock entry the till never got (someone forgot to clock on). With no
    ``break_minutes`` the location's unpaid-break rule decides it, as it would at a till."""
    reason = _reason(reason)
    location = _location(session, location_id)
    person = session.get(Staff, staff_id)
    if person is None or person.location_id != location_id:
        raise NotFound("staff member not found at this location")
    new_in = as_aware(clock_in_at)
    new_out = as_aware(clock_out_at) if clock_out_at is not None else None
    if break_minutes is None:
        break_minutes = (
            unpaid_break(get_rules(session, location_id), _minutes(new_in, new_out))
            if new_out is not None and new_out > new_in
            else 0
        )
    _check_times(new_in, new_out, break_minutes)
    day = local_date(location.timezone, new_in)
    _refuse_approved(session, location_id, staff_id, {day})
    _refuse_overlap(session, None, location_id, staff_id, new_in, new_out)

    entry = ClockEntry(
        location_id=location_id,
        staff_id=staff_id,
        clock_in_at=new_in,
        clock_out_at=new_out,
        business_date=day,
        break_minutes=break_minutes,
        source=SOURCE_BACKOFFICE,
    )
    session.add(entry)
    session.flush()
    _record(session, entry, "add", before=None, after=_snapshot(entry), reason=reason, actor=actor)
    session.flush()
    refresh_day(session, location_id, staff_id, day)
    return entry


def remove_entry(session: Session, entry_id: str, *, reason: str, actor: str = "admin") -> None:
    """Remove a clock entry made by mistake. The record of what it was is kept."""
    reason = _reason(reason)
    entry = get_entry(session, entry_id)
    location_id, staff_id, day = entry.location_id, entry.staff_id, entry.business_date
    _refuse_approved(session, location_id, staff_id, {day})
    _record(session, entry, "remove", before=_snapshot(entry), after=None, reason=reason, actor=actor)
    session.delete(entry)
    session.flush()
    refresh_day(session, location_id, staff_id, day)


def changes_for(session: Session, entry_ids: list[str]) -> dict[str, list[ClockEntryChange]]:
    """The fix-up record of each of these entries, oldest change first."""
    if not entry_ids:
        return {}
    rows = session.scalars(
        select(ClockEntryChange)
        .where(ClockEntryChange.clock_entry_id.in_(entry_ids))
        .order_by(ClockEntryChange.id)
    ).all()
    grouped: dict[str, list[ClockEntryChange]] = {}
    for change in rows:
        grouped.setdefault(change.clock_entry_id, []).append(change)
    return grouped


def recent_changes(
    session: Session, location_id: str, *, limit: int = 100
) -> list[ClockEntryChange]:
    """The location's latest clock fix-ups, newest first, removals included."""
    return list(
        session.scalars(
            select(ClockEntryChange)
            .where(ClockEntryChange.location_id == location_id)
            .order_by(ClockEntryChange.id.desc())
            .limit(limit)
        ).all()
    )
