"""Rosters, the time clock, timesheets and pay settings on screens.

The back office (admin token) builds the roster, fixes clock entries, approves timesheets
and downloads them as CSV. A paired till clocks staff on and off by PIN and shows who is on.
All the rules live in ``void_pos.rostering``; these routes only read and shape requests.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from ..clock import as_aware
from ..errors import Forbidden, NotFound
from ..models import Location
from ..rostering.paysetup import (
    add_holiday,
    get_rules,
    list_holidays,
    pay_rates,
    remove_holiday,
    set_pay_rate,
    set_rules,
)
from ..rostering.roster import (
    add_shift,
    change_shift,
    check_range,
    copy_week,
    get_shift,
    remove_shift,
    roster_view,
    to_local,
)
from ..rostering.timeclock import (
    add_entry,
    changes_for,
    correct_entry,
    get_entry,
    on_now,
    punch,
    recent_changes,
    remove_entry,
    staff_for_pin,
)
from ..rostering.timesheets import (
    approve_timesheets,
    build_range,
    entries_between,
    open_days,
    reopen_timesheet,
    sheets_between,
    timesheets_csv,
)
from ..staff import get_staff
from .approval import PinLimiterDep
from .auth import AdminDep, DeviceDep, PrincipalDep
from .deps import get_session
from .rostering_schemas import (
    ApproveIn,
    ClockChangeOut,
    ClockEntryIn,
    ClockEntryOut,
    ClockEntryPatch,
    ClockEntryRemoveIn,
    CopyWeekIn,
    CopyWeekOut,
    HolidayIn,
    HolidayOut,
    OnNowOut,
    PayRateIn,
    PayRateOut,
    PayRulesIO,
    PunchIn,
    PunchOut,
    RangeIn,
    RosterOut,
    ShiftIn,
    ShiftOut,
    ShiftPatch,
    SkippedOut,
    TimesheetOut,
    TimesheetsOut,
    local_text,
)

router = APIRouter(tags=["rostering"])

SessionDep = Annotated[Session, Depends(get_session)]


def _location(session: Session, location_id: str) -> Location:
    location = session.get(Location, location_id)
    if location is None:
        raise NotFound("location not found")
    return location


def _utc(timezone: str, value: datetime | None) -> datetime | None:
    """A datetime from a screen as UTC; one sent without an offset is the venue's clock."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=ZoneInfo(timezone))
    return value.astimezone(UTC)


def _entry_out(session: Session, location: Location, entries: list) -> list[ClockEntryOut]:  # type: ignore[type-arg]
    changes = changes_for(session, [e.id for e in entries])
    return [ClockEntryOut.of(e, location.timezone, changes.get(e.id, [])) for e in entries]


# --- shifts -----------------------------------------------------------------------------


@router.get("/admin/locations/{location_id}/roster", response_model=RosterOut)
def read_roster(
    location_id: str,
    session: SessionDep,
    _: AdminDep,
    start: date,
    end: date,
) -> RosterOut:
    """The shifts from ``start`` to ``end`` with hours per person and per day, and the
    estimated wage cost where hourly rates are set."""
    _location(session, location_id)
    return RosterOut.of(roster_view(session, location_id, start, end))


@router.post(
    "/admin/locations/{location_id}/shifts",
    response_model=ShiftOut,
    status_code=status.HTTP_201_CREATED,
)
def create_shift(location_id: str, body: ShiftIn, session: SessionDep, _: AdminDep) -> ShiftOut:
    location = _location(session, location_id)
    shift = add_shift(
        session,
        location_id=location_id,
        staff_id=body.staff_id,
        day=body.day,
        start=body.start,
        end=body.end,
        role=body.role,
        notes=body.notes,
    )
    session.commit()
    return ShiftOut.of(shift, location.timezone)


@router.patch("/admin/shifts/{shift_id}", response_model=ShiftOut)
def update_shift(shift_id: str, body: ShiftPatch, session: SessionDep, _: AdminDep) -> ShiftOut:
    fields = body.model_dump(exclude_unset=True)
    shift = change_shift(session, shift_id, fields)
    location = _location(session, shift.location_id)
    session.commit()
    return ShiftOut.of(shift, location.timezone)


@router.delete("/admin/shifts/{shift_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_shift(shift_id: str, session: SessionDep, _: AdminDep) -> Response:
    get_shift(session, shift_id)
    remove_shift(session, shift_id)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/admin/locations/{location_id}/roster/copy", response_model=CopyWeekOut)
def copy_roster_week(
    location_id: str, body: CopyWeekIn, session: SessionDep, _: AdminDep
) -> CopyWeekOut:
    """Copy one week's shifts onto another week (typically the next)."""
    location = _location(session, location_id)
    result = copy_week(
        session, location_id=location_id, from_start=body.from_start, to_start=body.to_start
    )
    session.commit()
    return CopyWeekOut(
        created=[ShiftOut.of(s, location.timezone) for s in result.created],
        skipped=[SkippedOut(staff_name=s.staff_name, day=s.day, reason=s.reason) for s in result.skipped],
    )


# --- clock entries ----------------------------------------------------------------------


@router.get("/admin/locations/{location_id}/clock-entries", response_model=list[ClockEntryOut])
def read_clock_entries(
    location_id: str,
    session: SessionDep,
    _: AdminDep,
    start: date,
    end: date,
    staff_id: str | None = None,
) -> list[ClockEntryOut]:
    location = _location(session, location_id)
    check_range(start, end)
    entries = entries_between(session, location_id, start, end, staff_id=staff_id)
    return _entry_out(session, location, entries)


@router.post(
    "/admin/locations/{location_id}/clock-entries",
    response_model=ClockEntryOut,
    status_code=status.HTTP_201_CREATED,
)
def create_clock_entry(
    location_id: str, body: ClockEntryIn, session: SessionDep, _: AdminDep
) -> ClockEntryOut:
    """Add an entry someone forgot to make. Times without an offset is the venue's clock."""
    location = _location(session, location_id)
    entry = add_entry(
        session,
        location_id=location_id,
        staff_id=body.staff_id,
        clock_in_at=_utc(location.timezone, body.clock_in_at),  # type: ignore[arg-type]
        clock_out_at=_utc(location.timezone, body.clock_out_at),
        break_minutes=body.break_minutes,
        reason=body.reason,
    )
    session.commit()
    return _entry_out(session, location, [entry])[0]


@router.patch("/admin/clock-entries/{entry_id}", response_model=ClockEntryOut)
def fix_clock_entry(
    entry_id: str, body: ClockEntryPatch, session: SessionDep, _: AdminDep
) -> ClockEntryOut:
    """Correct an entry's times or break, with a reason; what it was is kept."""
    location = _location(session, get_entry(session, entry_id).location_id)
    entry = correct_entry(
        session,
        entry_id,
        clock_in_at=_utc(location.timezone, body.clock_in_at),
        clock_out_at=_utc(location.timezone, body.clock_out_at),
        break_minutes=body.break_minutes,
        reason=body.reason,
    )
    session.commit()
    return _entry_out(session, location, [entry])[0]


@router.post("/admin/clock-entries/{entry_id}/remove", status_code=status.HTTP_204_NO_CONTENT)
def delete_clock_entry(
    entry_id: str, body: ClockEntryRemoveIn, session: SessionDep, _: AdminDep
) -> Response:
    remove_entry(session, entry_id, reason=body.reason)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/admin/locations/{location_id}/clock-changes", response_model=list[ClockChangeOut])
def read_clock_changes(
    location_id: str,
    session: SessionDep,
    _: AdminDep,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[ClockChangeOut]:
    """The latest fix-ups, newest first, including entries since removed."""
    _location(session, location_id)
    return [ClockChangeOut.of(c) for c in recent_changes(session, location_id, limit=limit)]


# --- timesheets -------------------------------------------------------------------------


def _timesheets_out(
    session: Session, location: Location, start: date, end: date, status_: str | None = None
) -> TimesheetsOut:
    sheets = sheets_between(session, location.id, start, end, status=status_)
    return TimesheetsOut(
        start=start,
        end=end,
        timezone=location.timezone,
        timesheets=[TimesheetOut.of(s) for s in sheets],
        open_days=[
            {"staff_id": staff_id, "business_date": day.isoformat()}
            for staff_id, day in sorted(open_days(session, location.id, start, end))
        ],
    )


@router.post("/admin/locations/{location_id}/timesheets/build", response_model=TimesheetsOut)
def build_timesheets(
    location_id: str, body: RangeIn, session: SessionDep, _: AdminDep
) -> TimesheetsOut:
    """Build or refresh the draft timesheets for a date or range (approved ones stay as
    approved), and return everything in the range."""
    location = _location(session, location_id)
    build_range(session, location_id, body.start, body.end)
    session.commit()
    return _timesheets_out(session, location, body.start, body.end)


@router.get("/admin/locations/{location_id}/timesheets", response_model=TimesheetsOut)
def read_timesheets(
    location_id: str,
    session: SessionDep,
    _: AdminDep,
    start: date,
    end: date,
    sheet_status: Annotated[Literal["draft", "approved"] | None, Query(alias="status")] = None,
) -> TimesheetsOut:
    location = _location(session, location_id)
    check_range(start, end)
    return _timesheets_out(session, location, start, end, sheet_status)


@router.post("/admin/locations/{location_id}/timesheets/approve", response_model=list[TimesheetOut])
def approve(
    location_id: str, body: ApproveIn, session: SessionDep, _: AdminDep
) -> list[TimesheetOut]:
    """Approve a batch with one manager's PIN: all of them or none."""
    _location(session, location_id)
    sheets = approve_timesheets(
        session, location_id, body.timesheet_ids, manager_pin=body.manager_pin
    )
    session.commit()
    return [TimesheetOut.of(s) for s in sheets]


@router.post("/admin/timesheets/{timesheet_id}/reopen", response_model=TimesheetOut)
def reopen(timesheet_id: str, session: SessionDep, _: AdminDep) -> TimesheetOut:
    sheet = reopen_timesheet(session, timesheet_id)
    session.commit()
    return TimesheetOut.of(sheet)


@router.get("/admin/locations/{location_id}/timesheets.csv")
def timesheets_download(
    location_id: str,
    session: SessionDep,
    _: AdminDep,
    start: date,
    end: date,
    by: Literal["day", "person"] = "day",
) -> Response:
    """The pay period's timesheets as a CSV for payroll."""
    _location(session, location_id)
    body = timesheets_csv(session, location_id, start, end, by=by)
    name = f"timesheets-{start.isoformat()}-to-{end.isoformat()}.csv"
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


# --- the till's clock -------------------------------------------------------------------


@router.post("/clock/punch", response_model=PunchOut)
def clock_punch(
    body: PunchIn, session: SessionDep, device: DeviceDep, pins: PinLimiterDep
) -> PunchOut:
    """Clock the person with this PIN on if they are off, off if they are on. Send the same
    ``punch_id`` when retrying a tap and the answer is the same, not a second punch."""
    key = f"clock:{device.id}"
    pins.check(key)
    person = staff_for_pin(session, device.location_id, body.pin)
    if person is None:
        pins.failed(key)
        raise Forbidden("that PIN isn't recognised", code="wrong_pin")
    location = _location(session, device.location_id)
    result = punch(session, location_id=device.location_id, staff=person, punch_id=body.punch_id)
    session.commit()
    entry = result.entry
    when = entry.clock_in_at if result.action == "in" else entry.clock_out_at
    assert when is not None
    worked = (
        int((as_aware(entry.clock_out_at) - as_aware(entry.clock_in_at)).total_seconds() // 60)
        if result.action == "out" and entry.clock_out_at is not None
        else None
    )
    return PunchOut(
        action="in" if result.action == "in" else "out",
        staff_id=person.id,
        name=person.name,
        at=as_aware(when),
        at_local=to_local(location.timezone, when).strftime("%H:%M"),
        break_minutes=entry.break_minutes,
        worked_minutes=worked,
        replayed=result.replayed,
    )


@router.get("/clock/on-now", response_model=list[OnNowOut])
def clock_on_now(
    session: SessionDep, principal: PrincipalDep, location_id: str | None = None
) -> list[OnNowOut]:
    """Who is clocked on right now. A till sees its own location; the admin names one."""
    target = principal.location_id or location_id
    if target is None:
        raise NotFound("say which location with ?location_id=")
    principal.require_location(target)
    location = _location(session, target)
    return [
        OnNowOut(
            staff_id=person.id,
            name=person.name,
            role=person.role,
            since=as_aware(entry.clock_in_at),
            since_local=local_text(location.timezone, entry.clock_in_at) or "",
        )
        for entry, person in on_now(session, target)
    ]


# --- pay settings -----------------------------------------------------------------------


@router.get("/admin/locations/{location_id}/pay-rules", response_model=PayRulesIO)
def read_pay_rules(location_id: str, session: SessionDep, _: AdminDep) -> PayRulesIO:
    return PayRulesIO.of(get_rules(session, location_id))


@router.put("/admin/locations/{location_id}/pay-rules", response_model=PayRulesIO)
def write_pay_rules(
    location_id: str, body: PayRulesIO, session: SessionDep, _: AdminDep
) -> PayRulesIO:
    rules = set_rules(session, location_id, body.as_rules())
    session.commit()
    return PayRulesIO.of(rules)


@router.get("/admin/locations/{location_id}/public-holidays", response_model=list[HolidayOut])
def read_holidays(location_id: str, session: SessionDep, _: AdminDep) -> list[HolidayOut]:
    _location(session, location_id)
    return [HolidayOut.of(h) for h in list_holidays(session, location_id)]


@router.post(
    "/admin/locations/{location_id}/public-holidays",
    response_model=HolidayOut,
    status_code=status.HTTP_201_CREATED,
)
def create_holiday(
    location_id: str, body: HolidayIn, session: SessionDep, _: AdminDep
) -> HolidayOut:
    holiday = add_holiday(
        session, location_id, holiday_date=body.holiday_date, name=body.name
    )
    session.commit()
    return HolidayOut.of(holiday)


@router.delete("/admin/public-holidays/{holiday_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_holiday(holiday_id: str, session: SessionDep, _: AdminDep) -> Response:
    remove_holiday(session, holiday_id)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/admin/locations/{location_id}/pay-rates", response_model=list[PayRateOut])
def read_pay_rates(location_id: str, session: SessionDep, _: AdminDep) -> list[PayRateOut]:
    _location(session, location_id)
    rates = pay_rates(session, location_id)
    return [PayRateOut(staff_id=sid, hourly_rate_cents=cents) for sid, cents in rates.items()]


@router.put("/admin/staff/{staff_id}/pay-rate", response_model=PayRateOut)
def write_pay_rate(
    staff_id: str, body: PayRateIn, session: SessionDep, _: AdminDep
) -> PayRateOut:
    get_staff(session, staff_id)
    cents = set_pay_rate(session, staff_id, body.hourly_rate_cents)
    session.commit()
    return PayRateOut(staff_id=staff_id, hourly_rate_cents=cents)

