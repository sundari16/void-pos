"""Shapes of the date-range reports (``reporting/range_reports.py``). Money is integer
cents, shares are basis points (1234 = 12.34%), times are UTC and dates are the location's
business dates."""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel


class _Report(BaseModel):
    location_id: str
    start: date
    end: date  # included
    timezone: str
    generated_at: datetime


class DaySums(BaseModel):
    orders: int  # paid orders
    voided_orders: int
    sales_cents: int  # paid orders, GST included, after discounts and surcharges
    gst_cents: int
    sales_ex_gst_cents: int
    discounts_cents: int
    surcharges_cents: int
    payments_cents: int  # captured that day toward orders, part payments included
    tips_cents: int
    refunds_cents: int
    net_sales_cents: int  # sales less the sale part of the day's refunds


class DayRow(DaySums):
    business_date: date
    weekday: str  # "Mon"


class SalesByDay(_Report):
    rows: list[DayRow]
    totals: DaySums


class HourSums(BaseModel):
    orders: int
    sales_cents: int


class HourRow(HourSums):
    hour: int  # 0-23, the location's local time the order was rung up


class SalesByHour(_Report):
    days: int  # how many business dates the range covers
    rows: list[HourRow]
    totals: HourSums


class MixTotals(BaseModel):
    quantity: int
    sales_cents: int  # the items at the price sold
    discounts_cents: int  # whole-order discounts on those orders
    surcharges_cents: int
    paid_sales_cents: int  # sales - discounts + surcharges: the by-day sales


class ItemRow(BaseModel):
    name: str
    category: str | None
    quantity: int
    sales_cents: int  # the item with its extras
    extras_cents: int  # the part of that from modifiers
    share_bp: int


class SalesByItem(_Report):
    rows: list[ItemRow]
    totals: MixTotals


class CategoryRow(BaseModel):
    category: str | None  # None: items filed under no category
    quantity: int
    sales_cents: int
    share_bp: int


class SalesByCategory(_Report):
    rows: list[CategoryRow]
    totals: MixTotals


class ChannelSums(BaseModel):
    orders: int
    sales_cents: int
    average_cents: int


class ChannelRow(ChannelSums):
    channel: str  # pos | web | qr | aggregator | voice
    label: str
    share_bp: int


class SalesByChannel(_Report):
    rows: list[ChannelRow]
    totals: ChannelSums


class PaymentSums(BaseModel):
    payments: int
    amount_cents: int  # toward orders
    tips_cents: int
    refunds: int
    refunds_cents: int
    net_cents: int  # amount + tips - refunds


class PaymentRow(PaymentSums):
    provider: str
    label: str


class PaymentsByType(_Report):
    rows: list[PaymentRow]
    totals: PaymentSums


class ApprovalSums(BaseModel):
    voids: int
    voids_cents: int  # what the voided orders came to
    discounts: int  # on paid orders
    discounts_cents: int
    refunds: int
    refunds_cents: int
    items_removed: int  # items taken off after the kitchen had them


class StaffSums(ApprovalSums):
    days_worked: int  # business dates with a clock-on
    worked_minutes: int
    break_minutes: int
    paid_minutes: int  # worked less unpaid breaks
    rostered_minutes: int
    timesheets_approved: int


class StaffRow(StaffSums):
    staff_id: str
    name: str
    role: str | None
    active: bool


class StaffReport(_Report):
    rows: list[StaffRow]
    unattributed: ApprovalSums  # approvals with no manager recorded
    totals: StaffSums
    not_recorded: list[str]  # what can't be reported per person, and why


class StaffHoursRow(BaseModel):
    business_date: date
    staff_id: str
    name: str
    rostered_start: datetime | None
    rostered_end: datetime | None
    rostered_minutes: int
    clock_in_at: datetime | None
    clock_out_at: datetime | None  # None while still clocked on
    worked_minutes: int
    break_minutes: int
    paid_minutes: int
    still_on: bool


class StaffHours(_Report):
    rows: list[StaffHoursRow]


class ShiftSums(BaseModel):
    orders: int  # rung up on the till and not voided
    voided_orders: int
    sales_cents: int  # of its paid orders
    payments_cents: int  # taken on the till: cash + card + other
    cash_cents: int
    card_cents: int
    other_cents: int
    tips_cents: int
    refunds_cents: int


class ShiftRow(ShiftSums):
    business_date: date
    device_id: str | None
    till: str
    first_order_at: datetime | None
    last_order_at: datetime | None


class ShiftReport(_Report):
    rows: list[ShiftRow]
    totals: ShiftSums
    staff_hours: list[StaffHoursRow]
    not_recorded: list[str]
