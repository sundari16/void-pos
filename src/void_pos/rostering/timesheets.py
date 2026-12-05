"""Timesheets over a pay period, as the back office works on them: build every day in a
range, approve many with one manager's PIN, reopen one, and hand the lot to payroll as CSV.

A timesheet is still one staff member's one day (``service.build_timesheet``); this module
only works on many at once. Building a range is safe to repeat: drafts are recalculated,
approved sheets are left exactly as approved, and a draft with nothing behind it any more
(its shift and clock entries were removed) is dropped.
"""

from __future__ import annotations

import csv
import io
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..clock import utcnow
from ..errors import Conflict, Forbidden, NotFound
from ..models import ClockEntry, Staff, Timesheet
from ..staff import approving_manager, list_staff
from .pay import RATE_CLASS_LABELS, RATE_CLASSES
from .paysetup import PayContext, load_pay_context
from .roster import check_range, shifts_between, to_local
from .service import build_timesheet, get_timesheet


def sheets_between(
    session: Session, location_id: str, start: date, end: date, *, status: str | None = None
) -> list[Timesheet]:
    stmt = select(Timesheet).where(
        Timesheet.location_id == location_id,
        Timesheet.business_date >= start,
        Timesheet.business_date <= end,
    )
    if status is not None:
        stmt = stmt.where(Timesheet.status == status)
    return list(session.scalars(stmt.order_by(Timesheet.business_date, Timesheet.staff_id)).all())


def entries_between(
    session: Session, location_id: str, start: date, end: date, *, staff_id: str | None = None
) -> list[ClockEntry]:
    """Clock entries whose business date is from ``start`` to ``end`` inclusive."""
    stmt = select(ClockEntry).where(
        ClockEntry.location_id == location_id,
        ClockEntry.business_date >= start,
        ClockEntry.business_date <= end,
    )
    if staff_id is not None:
        stmt = stmt.where(ClockEntry.staff_id == staff_id)
    return list(session.scalars(stmt.order_by(ClockEntry.clock_in_at, ClockEntry.id)).all())


def open_days(session: Session, location_id: str, start: date, end: date) -> set[tuple[str, date]]:
    """(staff id, business date) pairs with someone still clocked on: not ready to approve."""
    return {
        (entry.staff_id, entry.business_date)
        for entry in entries_between(session, location_id, start, end)
        if entry.clock_out_at is None
    }


def build_range(
    session: Session,
    location_id: str,
    start: date,
    end: date,
    *,
    pay: PayContext | None = None,
) -> list[Timesheet]:
    """Build or refresh the draft timesheet of everyone rostered or clocked on each day
    from ``start`` to ``end``, and return every timesheet in the range."""
    check_range(start, end)
    pay = pay or load_pay_context(session, location_id)
    wanted = {
        (shift.staff_id, shift.business_date)
        for shift in shifts_between(session, location_id, start, end)
    }
    wanted |= {
        (entry.staff_id, entry.business_date)
        for entry in entries_between(session, location_id, start, end)
    }
    existing = {
        (sheet.staff_id, sheet.business_date): sheet
        for sheet in sheets_between(session, location_id, start, end)
    }
    for key in sorted(wanted | existing.keys()):
        sheet = existing.get(key)
        if sheet is not None and sheet.status == "approved":
            continue
        if key not in wanted:
            assert sheet is not None
            session.delete(sheet)  # a draft with no shift or clock entry behind it now
            continue
        build_timesheet(
            session, location_id=location_id, staff_id=key[0], business_date=key[1], pay=pay
        )
    session.flush()
    return sheets_between(session, location_id, start, end)


def refresh_day(
    session: Session,
    location_id: str,
    staff_id: str,
    day: date,
    *,
    pay: PayContext | None = None,
) -> None:
    """Recalculate one person's draft for one day after its clock entries changed. Leaves
    an approved sheet alone, and a day with no timesheet yet without one."""
    for sheet in sheets_between(session, location_id, day, day):
        if sheet.staff_id == staff_id and sheet.status != "approved":
            build_timesheet(
                session, location_id=location_id, staff_id=staff_id, business_date=day, pay=pay
            )


def approved_on(session: Session, location_id: str, staff_id: str, day: date) -> bool:
    return any(
        sheet.staff_id == staff_id
        for sheet in sheets_between(session, location_id, day, day, status="approved")
    )


def approve_timesheets(
    session: Session,
    location_id: str,
    timesheet_ids: list[str],
    *,
    manager_pin: str | None,
) -> list[Timesheet]:
    """Approve a batch of timesheets with one manager's PIN: all of them, or none.

    Each draft is recalculated first, so what is approved is what the roster and the clock
    say now. A day with someone still clocked on is refused (that day's hours aren't
    finished); a sheet that is already approved is left as it is. Like the single approval,
    it needs a manager to exist, so the approval names a person.
    """
    sheets = [get_timesheet(session, timesheet_id) for timesheet_id in timesheet_ids]
    if any(sheet.location_id != location_id for sheet in sheets):
        raise NotFound("timesheet not found")
    manager = approving_manager(session, location_id, manager_pin)
    if manager is None:
        raise Forbidden(
            "a manager must approve timesheets; add one on the Staff page first",
            code="no_manager",
        )
    pay = load_pay_context(session, location_id)
    names = {p.id: p.name for p in list_staff(session, location_id, include_inactive=True)}
    now = utcnow()
    for sheet in sheets:
        if sheet.status == "approved":
            continue
        still_on = open_days(session, location_id, sheet.business_date, sheet.business_date)
        if (sheet.staff_id, sheet.business_date) in still_on:
            raise Conflict(
                f"{names.get(sheet.staff_id, 'someone')} is still clocked on for "
                f"{sheet.business_date}; clock them off or fix the entry before approving",
                code="still_clocked_on",
                timesheet_id=sheet.id,
            )
        build_timesheet(
            session,
            location_id=location_id,
            staff_id=sheet.staff_id,
            business_date=sheet.business_date,
            pay=pay,
        )
        sheet.status = "approved"
        sheet.approved_by_staff_id = manager.id
        sheet.approved_at = now
    session.flush()
    return sheets


def reopen_timesheet(session: Session, timesheet_id: str) -> Timesheet:
    """Turn an approved timesheet back into a draft so its clock entries can be fixed. One
    already sent to Deputy stays shut: payroll has it, so fix it there."""
    sheet = get_timesheet(session, timesheet_id)
    if sheet.status != "approved":
        return sheet
    if sheet.synced_at is not None:
        raise Conflict(
            "this timesheet has already gone to Deputy for payroll; change it in Deputy",
            code="timesheet_synced",
        )
    sheet.status = "draft"
    sheet.approved_by_staff_id = None
    sheet.approved_at = None
    session.flush()
    return build_timesheet(
        session,
        location_id=sheet.location_id,
        staff_id=sheet.staff_id,
        business_date=sheet.business_date,
    )


# --- CSV for payroll --------------------------------------------------------------------


def _hours(minutes: int) -> str:
    return f"{minutes / 60:.2f}"


def _dollars(cents: int | None) -> str:
    if cents is None:
        return ""
    sign, cents = ("-", -cents) if cents < 0 else ("", cents)
    return f"{sign}{cents // 100}.{cents % 100:02d}"


def _text(value: str) -> str:
    """A name as a spreadsheet cell: never a formula, whatever someone was called."""
    return f"'{value}" if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


def class_minutes(sheet: Timesheet) -> dict[str, int]:
    """A sheet's paid minutes per rate class, from its pay snapshot."""
    return {
        str(line["rate_class"]): int(line["minutes"]) for line in (sheet.pay_breakdown or [])
    }


CLASS_HEADINGS = [f"{RATE_CLASS_LABELS[c]} hours" for c in RATE_CLASSES]


def timesheets_csv(
    session: Session, location_id: str, start: date, end: date, *, by: str = "day"
) -> str:
    """The timesheets from ``start`` to ``end`` as CSV: one row per person per day
    (``by="day"``) or one row per person for the whole period (``by="person"``). Drafts are
    included and marked, so nothing in the period goes missing from the file."""
    check_range(start, end)
    timezone = load_pay_context(session, location_id).timezone
    people: dict[str, Staff] = {
        p.id: p for p in list_staff(session, location_id, include_inactive=True)
    }
    sheets = sorted(
        sheets_between(session, location_id, start, end),
        key=lambda s: (people[s.staff_id].name.casefold(), s.staff_id, s.business_date),
    )
    out = io.StringIO()
    writer = csv.writer(out)
    if by == "person":
        writer.writerow(
            ["Staff", "Days", "Rostered hours", "Worked hours", "Unpaid break (minutes)",
             "Paid hours", *CLASS_HEADINGS, "Estimated gross", "Days approved"]
        )
        grouped: dict[str, list[Timesheet]] = {}
        for sheet in sheets:
            grouped.setdefault(sheet.staff_id, []).append(sheet)
        for staff_id, group in grouped.items():
            totals: dict[str, int] = {}
            for sheet in group:
                for rate_class, minutes in class_minutes(sheet).items():
                    totals[rate_class] = totals.get(rate_class, 0) + minutes
            costed = [s.estimated_gross_cents for s in group if s.estimated_gross_cents is not None]
            writer.writerow(
                [
                    _text(people[staff_id].name),
                    len(group),
                    _hours(sum(s.scheduled_minutes for s in group)),
                    _hours(sum(s.worked_minutes for s in group)),
                    sum(s.break_minutes for s in group),
                    _hours(sum(s.paid_minutes for s in group)),
                    *(_hours(totals.get(c, 0)) for c in RATE_CLASSES),
                    _dollars(sum(costed)) if costed else "",
                    f"{sum(1 for s in group if s.status == 'approved')} of {len(group)}",
                ]
            )
        return out.getvalue()

    writer.writerow(
        ["Staff", "Date", "Day", "Status", "Rostered hours", "Worked hours",
         "Unpaid break (minutes)", "Paid hours", *CLASS_HEADINGS, "Hourly rate",
         "Estimated gross", "Approved by", "Approved at"]
    )
    for sheet in sheets:
        by_class = class_minutes(sheet)
        approver = people.get(sheet.approved_by_staff_id or "")
        approved_at = (
            to_local(timezone, sheet.approved_at).strftime("%Y-%m-%d %H:%M")
            if sheet.approved_at is not None
            else ""
        )
        writer.writerow(
            [
                _text(people[sheet.staff_id].name),
                sheet.business_date.isoformat(),
                sheet.business_date.strftime("%a"),
                "Approved" if sheet.status == "approved" else "Draft",
                _hours(sheet.scheduled_minutes),
                _hours(sheet.worked_minutes),
                sheet.break_minutes,
                _hours(sheet.paid_minutes),
                # A sheet built before pay estimates existed has no split to show.
                *(_hours(by_class.get(c, 0)) if sheet.pay_breakdown is not None else ""
                  for c in RATE_CLASSES),
                _dollars(sheet.hourly_rate_cents),
                _dollars(sheet.estimated_gross_cents),
                _text(approver.name) if approver else "",
                approved_at,
            ]
        )
    return out.getvalue()
