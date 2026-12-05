from __future__ import annotations

from datetime import date, datetime, time
from typing import Any

from sqlalchemy import (
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Time,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from ..ids import new_ulid
from .base import Base, TimestampMixin
from .event import JsonType


class RosteredShift(Base, TimestampMixin):
    """A planned shift: who is expected, from when to when. The scheduled side of a
    timesheet. Built by hand (``source='manual'``) or pulled from the venue's Deputy
    roster (``source='deputy'``, ``external_ref`` = the Deputy roster id, so a re-pull
    updates the same row instead of making a duplicate)."""

    __tablename__ = "rostered_shift"
    __table_args__ = (
        # A Deputy roster maps to one row; re-pulling it updates in place. Manual rows
        # leave external_ref NULL, which no database counts as a duplicate.
        UniqueConstraint("location_id", "source", "external_ref", name="uq_shift_external_ref"),
    )

    id: Mapped[str] = mapped_column(String(26), primary_key=True, default=new_ulid)
    location_id: Mapped[str] = mapped_column(ForeignKey("location.id"), nullable=False, index=True)
    staff_id: Mapped[str] = mapped_column(ForeignKey("staff.id"), nullable=False, index=True)
    # Stored UTC; displayed in the location's timezone.
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # The location-local date the shift starts: what a roster and a timesheet are grouped by.
    business_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    role: Mapped[str | None] = mapped_column(String(40), nullable=True)  # e.g. kitchen, front
    source: Mapped[str] = mapped_column(String(20), nullable=False, default="manual")
    external_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    notes: Mapped[str | None] = mapped_column(String(300), nullable=True)


class ClockEntry(Base, TimestampMixin):
    """A clock-on/clock-off record: when someone actually worked. The actual side of a
    timesheet. ``clock_out_at`` is NULL while they are still on; a break is recorded as
    unpaid minutes rather than a separate pair of rows."""

    __tablename__ = "clock_entry"
    __table_args__ = (UniqueConstraint("clock_out_punch_id", name="uq_clock_entry_out_punch"),)

    # A till mints the id of the entry it clocks on (its punch id), so a retried request
    # finds the entry it already made instead of starting a second one.
    id: Mapped[str] = mapped_column(String(26), primary_key=True, default=new_ulid)
    location_id: Mapped[str] = mapped_column(ForeignKey("location.id"), nullable=False, index=True)
    staff_id: Mapped[str] = mapped_column(ForeignKey("staff.id"), nullable=False, index=True)
    clock_in_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    clock_out_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    business_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    break_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # The shift this was worked against, when clocked on for a planned one.
    shift_id: Mapped[str | None] = mapped_column(
        ForeignKey("rostered_shift.id"), nullable=True, index=True
    )
    source: Mapped[str] = mapped_column(String(20), nullable=False, default="manual")
    # The till's punch id that clocked this entry off, for the same retry safety.
    clock_out_punch_id: Mapped[str | None] = mapped_column(String(26), nullable=True)


class Timesheet(Base, TimestampMixin):
    """One staff member's day: scheduled against actual, totalled into hours and approved.

    Built from the roster and the clock entries of a business date (a projection, like the
    other aggregates), it is a snapshot once approved: a manager's PIN records who approved
    it and when, and it is then frozen. ``paid_minutes`` is attendance minus breaks — what
    payroll pays. ``external_ref``/``synced_at`` mark it pushed to Deputy, so a re-push is a
    no-op."""

    __tablename__ = "timesheet"
    __table_args__ = (
        UniqueConstraint("location_id", "staff_id", "business_date", name="uq_timesheet_staff_day"),
    )

    id: Mapped[str] = mapped_column(String(26), primary_key=True, default=new_ulid)
    location_id: Mapped[str] = mapped_column(ForeignKey("location.id"), nullable=False, index=True)
    staff_id: Mapped[str] = mapped_column(ForeignKey("staff.id"), nullable=False, index=True)
    business_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    scheduled_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    worked_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # gross attendance
    break_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")  # draft|approved
    approved_by_staff_id: Mapped[str | None] = mapped_column(
        ForeignKey("staff.id"), nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    external_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)  # Deputy timesheet id
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The pay estimate, a snapshot taken when the sheet is built and frozen with approval:
    # the base rate used, the paid minutes by rate class (a list of
    # {rate_class, minutes, pct, cents}) and their total. NULL where no rate was set.
    hourly_rate_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    estimated_gross_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pay_breakdown: Mapped[list[dict[str, Any]] | None] = mapped_column(JsonType, nullable=True)

    @property
    def paid_minutes(self) -> int:
        """Attendance less unpaid breaks: the hours payroll pays."""
        return max(self.worked_minutes - self.break_minutes, 0)


class ClockEntryChange(Base, TimestampMixin):
    """The record of a clock entry being fixed in the back office: what it was before, what
    it became, why, and who did it. ``clock_entry_id`` is not a foreign key, so the record
    of an entry that was removed outlives it."""

    __tablename__ = "clock_entry_change"

    id: Mapped[str] = mapped_column(String(26), primary_key=True, default=new_ulid)
    location_id: Mapped[str] = mapped_column(ForeignKey("location.id"), nullable=False, index=True)
    clock_entry_id: Mapped[str] = mapped_column(String(26), nullable=False, index=True)
    staff_id: Mapped[str] = mapped_column(ForeignKey("staff.id"), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(20), nullable=False)  # add|correct|remove
    # {clock_in_at, clock_out_at, break_minutes}, times as UTC ISO text; NULL for the
    # side that doesn't exist (before an add, after a remove).
    before: Mapped[dict[str, Any] | None] = mapped_column(JsonType, nullable=True)
    after: Mapped[dict[str, Any] | None] = mapped_column(JsonType, nullable=True)
    reason: Mapped[str] = mapped_column(String(300), nullable=False)
    actor: Mapped[str] = mapped_column(String(80), nullable=False, default="admin")


class PayRules(Base, TimestampMixin):
    """A location's pay rules, used to estimate what hours cost. One row per location;
    no row means the neutral defaults (every hour at the base rate, no rules).

    A ``*_pct`` is a percentage of the base hourly rate: 100 is the base rate, 150 is time
    and a half. These are whatever the venue types in, not award figures."""

    __tablename__ = "pay_rules"
    __table_args__ = (UniqueConstraint("location_id", name="uq_pay_rules_location"),)

    id: Mapped[str] = mapped_column(String(26), primary_key=True, default=new_ulid)
    location_id: Mapped[str] = mapped_column(ForeignKey("location.id"), nullable=False)
    saturday_pct: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    sunday_pct: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    public_holiday_pct: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    # The evening loading: a daily local-time window (one that ends before it starts runs
    # past midnight) and the rate inside it. No window = no loading.
    evening_from: Mapped[time | None] = mapped_column(Time, nullable=True)
    evening_to: Mapped[time | None] = mapped_column(Time, nullable=True)
    evening_pct: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    # Paid minutes in one day past this are overtime. NULL = no overtime rule.
    overtime_after_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    overtime_pct: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    # A shift longer than ``break_after_minutes`` has ``break_minutes`` unpaid. NULL = off.
    break_after_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    break_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class PublicHoliday(Base, TimestampMixin):
    """A date the venue treats as a public holiday, for the public-holiday pay rate."""

    __tablename__ = "public_holiday"
    __table_args__ = (
        UniqueConstraint("location_id", "holiday_date", name="uq_public_holiday_location_date"),
    )

    id: Mapped[str] = mapped_column(String(26), primary_key=True, default=new_ulid)
    location_id: Mapped[str] = mapped_column(ForeignKey("location.id"), nullable=False, index=True)
    holiday_date: Mapped[date] = mapped_column(Date, nullable=False)
    name: Mapped[str | None] = mapped_column(String(80), nullable=True)


class StaffPayRate(Base, TimestampMixin):
    """A staff member's base hourly rate, in cents. No row = no rate set, so their hours
    show without a wage estimate."""

    __tablename__ = "staff_pay_rate"
    __table_args__ = (UniqueConstraint("staff_id", name="uq_staff_pay_rate_staff"),)

    id: Mapped[str] = mapped_column(String(26), primary_key=True, default=new_ulid)
    location_id: Mapped[str] = mapped_column(ForeignKey("location.id"), nullable=False, index=True)
    staff_id: Mapped[str] = mapped_column(ForeignKey("staff.id"), nullable=False)
    hourly_rate_cents: Mapped[int] = mapped_column(Integer, nullable=False)
