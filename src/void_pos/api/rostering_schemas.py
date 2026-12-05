"""Request and response shapes for the roster, time clock, timesheet and pay-rule routes.

Times of day are the venue's own clock ("17:00"); instants are UTC ISO text, and where a
screen needs the venue-local wall time it is given alongside (``*_local``). A datetime
sent without an offset is read as venue-local time.
"""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..clock import as_aware
from ..models import ClockEntry, RosteredShift, Staff, Timesheet
from ..models.rostering import ClockEntryChange, PublicHoliday
from ..rostering.pay import RATE_CLASS_LABELS, RuleSet
from ..rostering.roster import DayTotal, PersonTotal, RosterView, shift_minutes, to_local


def _hm(value: time) -> str:
    return f"{value.hour:02d}:{value.minute:02d}"


def local_text(timezone: str, value: datetime | None) -> str | None:
    """A stored instant as venue-local ``YYYY-MM-DDTHH:MM`` (what a datetime-local field uses)."""
    if value is None:
        return None
    return to_local(timezone, value).strftime("%Y-%m-%dT%H:%M")


# --- shifts -----------------------------------------------------------------------------


class ShiftIn(BaseModel):
    staff_id: str
    day: date
    start: time
    end: time  # at or before the start means it finishes the next day
    role: str | None = Field(default=None, max_length=40)
    notes: str | None = Field(default=None, max_length=300)


class ShiftPatch(BaseModel):
    staff_id: str | None = None
    day: date | None = None
    start: time | None = None
    end: time | None = None
    role: str | None = Field(default=None, max_length=40)
    notes: str | None = Field(default=None, max_length=300)


class CopyWeekIn(BaseModel):
    from_start: date  # the first day of the week to copy
    to_start: date  # the first day of the week to copy onto


class ShiftOut(BaseModel):
    id: str
    staff_id: str
    day: date
    start: str
    end: str
    ends_next_day: bool
    minutes: int
    role: str | None
    notes: str | None
    source: str

    @classmethod
    def of(cls, shift: RosteredShift, timezone: str) -> ShiftOut:
        start, end = to_local(timezone, shift.starts_at), to_local(timezone, shift.ends_at)
        return cls(
            id=shift.id,
            staff_id=shift.staff_id,
            day=shift.business_date,
            start=_hm(start.time()),
            end=_hm(end.time()),
            ends_next_day=end.date() > shift.business_date,
            minutes=shift_minutes(shift),
            role=shift.role,
            notes=shift.notes,
            source=shift.source,
        )


class SkippedOut(BaseModel):
    staff_name: str
    day: date
    reason: str


class CopyWeekOut(BaseModel):
    created: list[ShiftOut]
    skipped: list[SkippedOut]


class PersonTotalOut(BaseModel):
    staff_id: str
    name: str
    role: str
    active: bool
    hourly_rate_cents: int | None
    minutes: int
    paid_minutes: int
    cost_cents: int | None

    @classmethod
    def of(cls, total: PersonTotal) -> PersonTotalOut:
        person: Staff = total.staff
        return cls(
            staff_id=person.id,
            name=person.name,
            role=person.role,
            active=person.active,
            hourly_rate_cents=total.hourly_rate_cents,
            minutes=total.minutes,
            paid_minutes=total.paid_minutes,
            cost_cents=total.cost_cents,
        )


class DayTotalOut(BaseModel):
    day: date
    holiday: bool
    holiday_name: str | None
    minutes: int
    paid_minutes: int
    cost_cents: int

    @classmethod
    def of(cls, total: DayTotal) -> DayTotalOut:
        return cls(
            day=total.day,
            holiday=total.holiday,
            holiday_name=total.holiday_name,
            minutes=total.minutes,
            paid_minutes=total.paid_minutes,
            cost_cents=total.cost_cents,
        )


class RosterOut(BaseModel):
    start: date
    end: date
    timezone: str
    shifts: list[ShiftOut]
    people: list[PersonTotalOut]
    days: list[DayTotalOut]
    rates_set: bool
    missing_rates: list[str]
    total_minutes: int
    total_paid_minutes: int
    total_cost_cents: int

    @classmethod
    def of(cls, view: RosterView) -> RosterOut:
        return cls(
            start=view.start,
            end=view.end,
            timezone=view.timezone,
            shifts=[ShiftOut.of(s, view.timezone) for s in view.shifts],
            people=[PersonTotalOut.of(p) for p in view.people],
            days=[DayTotalOut.of(d) for d in view.days],
            rates_set=view.rates_set,
            missing_rates=view.missing_rates,
            total_minutes=view.total_minutes,
            total_paid_minutes=view.total_paid_minutes,
            total_cost_cents=view.total_cost_cents,
        )


# --- clock entries ----------------------------------------------------------------------


class ClockChangeOut(BaseModel):
    id: str
    clock_entry_id: str
    staff_id: str
    action: str
    before: dict[str, object] | None
    after: dict[str, object] | None
    reason: str
    actor: str
    at: datetime

    @classmethod
    def of(cls, change: ClockEntryChange) -> ClockChangeOut:
        return cls(
            id=change.id,
            clock_entry_id=change.clock_entry_id,
            staff_id=change.staff_id,
            action=change.action,
            before=change.before,
            after=change.after,
            reason=change.reason,
            actor=change.actor,
            at=change.created_at,
        )


class ClockEntryOut(BaseModel):
    id: str
    staff_id: str
    business_date: date
    clock_in_at: datetime
    clock_out_at: datetime | None
    clock_in_local: str
    clock_out_local: str | None
    break_minutes: int
    worked_minutes: int | None  # None while still on
    source: str
    changes: list[ClockChangeOut]

    @classmethod
    def of(
        cls, entry: ClockEntry, timezone: str, changes: list[ClockEntryChange]
    ) -> ClockEntryOut:
        worked = (
            int((as_aware(entry.clock_out_at) - as_aware(entry.clock_in_at)).total_seconds() // 60)
            if entry.clock_out_at is not None
            else None
        )
        return cls(
            id=entry.id,
            staff_id=entry.staff_id,
            business_date=entry.business_date,
            clock_in_at=entry.clock_in_at,
            clock_out_at=entry.clock_out_at,
            clock_in_local=local_text(timezone, entry.clock_in_at) or "",
            clock_out_local=local_text(timezone, entry.clock_out_at),
            break_minutes=entry.break_minutes,
            worked_minutes=worked,
            source=entry.source,
            changes=[ClockChangeOut.of(c) for c in changes],
        )


class ClockEntryIn(BaseModel):
    staff_id: str
    clock_in_at: datetime
    clock_out_at: datetime | None = None
    break_minutes: int | None = Field(default=None, ge=0)
    reason: str = Field(min_length=1, max_length=300)


class ClockEntryPatch(BaseModel):
    clock_in_at: datetime | None = None
    clock_out_at: datetime | None = None
    break_minutes: int | None = Field(default=None, ge=0)
    reason: str = Field(min_length=1, max_length=300)


class ClockEntryRemoveIn(BaseModel):
    reason: str = Field(min_length=1, max_length=300)


# --- timesheets -------------------------------------------------------------------------


class RangeIn(BaseModel):
    start: date
    end: date


class ApproveIn(BaseModel):
    timesheet_ids: list[str] = Field(min_length=1, max_length=500)
    manager_pin: str | None = None


class PayLineOut(BaseModel):
    rate_class: str
    label: str
    minutes: int
    pct: int
    cents: int | None


class TimesheetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    staff_id: str
    business_date: date
    scheduled_minutes: int
    worked_minutes: int
    break_minutes: int
    paid_minutes: int
    status: str
    approved_by_staff_id: str | None
    approved_at: datetime | None
    synced: bool
    hourly_rate_cents: int | None
    estimated_gross_cents: int | None
    pay_lines: list[PayLineOut]

    @classmethod
    def of(cls, sheet: Timesheet) -> TimesheetOut:
        lines = [
            PayLineOut(
                rate_class=str(line["rate_class"]),
                label=RATE_CLASS_LABELS.get(str(line["rate_class"]), str(line["rate_class"])),
                minutes=int(line["minutes"]),  # type: ignore[call-overload]
                pct=int(line["pct"]),  # type: ignore[call-overload]
                cents=None if line["cents"] is None else int(line["cents"]),  # type: ignore[call-overload]
            )
            for line in (sheet.pay_breakdown or [])
        ]
        return cls(
            id=sheet.id,
            staff_id=sheet.staff_id,
            business_date=sheet.business_date,
            scheduled_minutes=sheet.scheduled_minutes,
            worked_minutes=sheet.worked_minutes,
            break_minutes=sheet.break_minutes,
            paid_minutes=sheet.paid_minutes,
            status=sheet.status,
            approved_by_staff_id=sheet.approved_by_staff_id,
            approved_at=sheet.approved_at,
            synced=sheet.synced_at is not None,
            hourly_rate_cents=sheet.hourly_rate_cents,
            estimated_gross_cents=sheet.estimated_gross_cents,
            pay_lines=lines,
        )


class TimesheetsOut(BaseModel):
    start: date
    end: date
    timezone: str
    timesheets: list[TimesheetOut]
    open_days: list[dict[str, object]]  # people still clocked on, per day


# --- the till's clock -------------------------------------------------------------------


class PunchIn(BaseModel):
    pin: str = Field(min_length=1, max_length=20)
    punch_id: str = Field(min_length=26, max_length=26)  # the till's ULID for this tap


class PunchOut(BaseModel):
    action: Literal["in", "out"]
    staff_id: str
    name: str
    at: datetime
    at_local: str  # venue-local HH:MM, e.g. for "Asha clocked in 4:02 pm"
    break_minutes: int
    worked_minutes: int | None
    replayed: bool


class OnNowOut(BaseModel):
    staff_id: str
    name: str
    role: str
    since: datetime
    since_local: str


# --- pay settings -----------------------------------------------------------------------


class PayRulesIO(BaseModel):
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

    def as_rules(self) -> RuleSet:
        return RuleSet(**self.model_dump())

    @classmethod
    def of(cls, rules: RuleSet) -> PayRulesIO:
        return cls(
            saturday_pct=rules.saturday_pct,
            sunday_pct=rules.sunday_pct,
            public_holiday_pct=rules.public_holiday_pct,
            evening_from=rules.evening_from,
            evening_to=rules.evening_to,
            evening_pct=rules.evening_pct,
            overtime_after_minutes=rules.overtime_after_minutes,
            overtime_pct=rules.overtime_pct,
            break_after_minutes=rules.break_after_minutes,
            break_minutes=rules.break_minutes,
        )


class HolidayIn(BaseModel):
    holiday_date: date
    name: str | None = Field(default=None, max_length=80)


class HolidayOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    holiday_date: date
    name: str | None

    @classmethod
    def of(cls, holiday: PublicHoliday) -> HolidayOut:
        return cls(id=holiday.id, holiday_date=holiday.holiday_date, name=holiday.name)


class PayRateIn(BaseModel):
    hourly_rate_cents: int | None = Field(default=None, ge=0)  # None clears it


class PayRateOut(BaseModel):
    staff_id: str
    hourly_rate_cents: int | None
