"""Reports over a range of business dates.

The close-out (``service.py``) answers for one business date; these answer for any run of
them, with the same arithmetic, so a range of one day agrees with that day's close-out.

- **Sales** are paid orders (``paid`` or later ``refunded``), on the order's business date,
  GST included, after whole-order discounts and surcharges: the close-out's "paid sales".
- **Items and categories** are what was sold at the price it was sold for, before
  whole-order discounts and surcharges (an order's discount belongs to no one item). The
  totals carry the discounts and surcharges, so they tie back to sales.
- **Payments, tips and refunds** are on their own business dates, like the close-out's.
- **Hours of the day** are the location's local time the order was rung up.

Staff and shifts report only what is recorded. An order records the till that took it, not
a person; a person is recorded where a manager's PIN approved something (a void, a
discount, a refund, taking off an item the kitchen had, a timesheet) and on the time clock.
So sales are split per till per business date, never per person: see ``NOT_RECORDED``.

Everything is read in windows of a month and bucketed in Python, so it runs the same on
SQLite and PostgreSQL and a year's range never sits in memory at once.
"""

from __future__ import annotations

import csv
from collections import defaultdict
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from io import StringIO
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..clock import as_aware, local_date
from ..errors import InvalidRequest, NotFound
from ..events.types import VOIDED, EventType
from ..models import (
    ClockEntry,
    Device,
    Event,
    Location,
    Order,
    OrderAdjustment,
    OrderLine,
    Payment,
    Refund,
    RosteredShift,
    Staff,
    Timesheet,
)
from ..orders.views import SETTLED_SALES
from ..totals import OrderMath, extended_quantities, order_math
from .service import tips_and_refunds

MAX_RANGE_DAYS = 366
_WINDOW_DAYS = 31

CHANNEL_LABELS = {
    "pos": "Till",
    "web": "Web ordering",
    "qr": "QR at the table",
    "aggregator": "Delivery apps",
    "voice": "Voice ordering",
}
PROVIDER_LABELS = {
    "cash": "Cash",
    "external": "Card on terminal",
    "stripe": "Card (Stripe)",
    "loyalty": "Loyalty points",
    "aggregator": "Delivery app",
}
_CARD_PROVIDERS = frozenset({"external", "stripe"})

# What the staff and shift reports can't say, and why, in the owner's words.
NOT_RECORDED = (
    ("Who rang up each order. A till doesn't ask who is using it, so an order records the "
        "till that took it, not a person. Sales are split per till (By shift), not per staff "
        "member."),
    ("Who took each payment or tip. The same: payments and tips are shown for the till "
        "that took them."),
    ("Sales while someone was clocked on. The time clock says who was at work, not who "
        "served. With more than one person on, or an owner serving without clocking on, any "
        "split would be a guess, so none is shown."),
    ("Who approved a void, discount or refund made before the venue had a manager. No PIN "
        "was asked for, so these are counted under 'No manager recorded'."),
)


# --- the range ----------------------------------------------------------------------


@dataclass(frozen=True)
class DateRange:
    """Business dates from ``start`` to ``end``, both included."""

    start: date
    end: date

    @property
    def days(self) -> list[date]:
        return [self.start + timedelta(days=n) for n in range((self.end - self.start).days + 1)]

    def windows(self, size: int = _WINDOW_DAYS) -> Iterator[DateRange]:
        first = self.start
        while first <= self.end:
            last = min(first + timedelta(days=size - 1), self.end)
            yield DateRange(first, last)
            first = last + timedelta(days=1)


def resolve_range(location: Location, start: date | None, end: date | None) -> DateRange:
    """The range asked for. With neither date it is today at the location; with one, that
    one day."""
    today = local_date(location.timezone)
    first = start or end or today
    last = end or start or today
    if last < first:
        raise InvalidRequest("the range ends before it starts", code="invalid_date_range")
    if (last - first).days >= MAX_RANGE_DAYS:
        raise InvalidRequest(
            f"a report covers at most {MAX_RANGE_DAYS} days", code="invalid_date_range"
        )
    return DateRange(first, last)


def _location(session: Session, location_id: str) -> Location:
    location = session.get(Location, location_id)
    if location is None:
        raise NotFound("location not found")
    return location


def _envelope(location: Location, rng: DateRange) -> dict[str, Any]:
    return {
        "location_id": location.id,
        "start": rng.start.isoformat(),
        "end": rng.end.isoformat(),
        "timezone": location.timezone,
        "generated_at": datetime.now(UTC).isoformat(),
    }


def _share_bp(part: int, whole: int) -> int:
    """``part`` as a share of ``whole`` in basis points (1234 = 12.34%)."""
    if whole <= 0:
        return 0
    return int((Decimal(part) * 10_000 / whole).quantize(Decimal(1), ROUND_HALF_UP))


def _iso(at: datetime | None) -> str | None:
    return as_aware(at).astimezone(UTC).isoformat() if at is not None else None


def _minutes(start: datetime, end: datetime) -> int:
    return int((as_aware(end) - as_aware(start)).total_seconds() // 60)


# --- orders and their money ------------------------------------------------------------


@dataclass(frozen=True)
class _Sale:
    order: Order
    lines: list[OrderLine]  # the ones that count (not taken off)
    adjustments: list[OrderAdjustment]  # the ones in force
    money: OrderMath

    @property
    def discounts_cents(self) -> int:
        return -sum(c for c in self.money.adjustments.values() if c < 0)

    @property
    def surcharges_cents(self) -> int:
        return sum(c for c in self.money.adjustments.values() if c > 0)


def _orders(
    session: Session, location_id: str, rng: DateRange, states: Sequence[str] = SETTLED_SALES
) -> Iterator[_Sale]:
    """The range's orders in ``states`` with their money, worked out exactly as each
    receipt and the close-out do (``totals.order_math`` over lines and adjustments in id
    order)."""
    for window in rng.windows():
        where = (
            Order.location_id == location_id,
            Order.business_date.between(window.start, window.end),
            Order.state.in_(states),
        )
        orders = list(session.scalars(select(Order).where(*where).order_by(Order.id)))
        lines: dict[str, list[OrderLine]] = defaultdict(list)
        for line in session.scalars(
            select(OrderLine)
            .join(Order, Order.id == OrderLine.order_id)
            .where(*where, OrderLine.removed_at.is_(None))
            .order_by(OrderLine.id)
        ):
            lines[line.order_id].append(line)
        adjustments: dict[str, list[OrderAdjustment]] = defaultdict(list)
        for adj in session.scalars(
            select(OrderAdjustment)
            .join(Order, Order.id == OrderAdjustment.order_id)
            .where(*where, OrderAdjustment.removed_at.is_(None))
            .order_by(OrderAdjustment.id)
        ):
            adjustments[adj.order_id].append(adj)
        for order in orders:
            yield _Sale(
                order,
                lines[order.id],
                adjustments[order.id],
                order_math(lines[order.id], adjustments[order.id]),
            )


# --- sales by day -----------------------------------------------------------------------

_DAY_SUMS = (
    "orders",
    "voided_orders",
    "sales_cents",
    "gst_cents",
    "sales_ex_gst_cents",
    "discounts_cents",
    "surcharges_cents",
    "payments_cents",
    "tips_cents",
    "refunds_cents",
    "net_sales_cents",
)


def sales_by_day(
    session: Session, location_id: str, start: date | None = None, end: date | None = None
) -> dict[str, Any]:
    """One row per business date, quiet days included. Each row is that day's close-out:
    paid sales and the GST in them, discounts and surcharges, payments and tips taken,
    refunds given, and sales net of the sale part of those refunds."""
    location = _location(session, location_id)
    rng = resolve_range(location, start, end)
    days: dict[date, dict[str, int]] = {d: dict.fromkeys(_DAY_SUMS, 0) for d in rng.days}

    for sale in _orders(session, location_id, rng):
        row = days[sale.order.business_date]
        row["orders"] += 1
        row["sales_cents"] += sale.money.total_cents
        row["gst_cents"] += sale.money.gst_cents
        row["discounts_cents"] += sale.discounts_cents
        row["surcharges_cents"] += sale.surcharges_cents

    in_range = (Order.location_id == location_id, Order.business_date.between(rng.start, rng.end))
    for day, count in session.execute(
        select(Order.business_date, func.count())
        .where(*in_range, Order.state == VOIDED)
        .group_by(Order.business_date)
    ):
        days[day]["voided_orders"] = int(count)
    for day, amount, tips in session.execute(
        select(Payment.business_date, func.sum(Payment.amount_cents), func.sum(Payment.tip_cents))
        .where(
            Payment.location_id == location_id,
            Payment.business_date.between(rng.start, rng.end),
            Payment.status == "captured",
        )
        .group_by(Payment.business_date)
    ):
        days[day]["payments_cents"] = int(amount or 0)
        days[day]["tips_cents"] = int(tips or 0)
    refund_days = session.execute(
        select(Refund.business_date, func.sum(Refund.amount_cents))
        .where(Refund.location_id == location_id, Refund.business_date.between(rng.start, rng.end))
        .group_by(Refund.business_date)
    ).all()
    refund_sales: dict[date, int] = {}
    for day, amount in refund_days:
        days[day]["refunds_cents"] = int(amount or 0)
        # The close-out's own split of each refund into its sale part and its tip part.
        refund_sales[day] = tips_and_refunds(session, location_id, day)["refund_sales_cents"]

    rows = []
    for day, row in days.items():
        row["sales_ex_gst_cents"] = row["sales_cents"] - row["gst_cents"]
        row["net_sales_cents"] = row["sales_cents"] - refund_sales.get(day, 0)
        rows.append({"business_date": day.isoformat(), "weekday": day.strftime("%a"), **row})
    return {
        **_envelope(location, rng),
        "rows": rows,
        "totals": {key: sum(r[key] for r in rows) for key in _DAY_SUMS},
    }


# --- sales by hour of the day -----------------------------------------------------------


def sales_by_hour(
    session: Session, location_id: str, start: date | None = None, end: date | None = None
) -> dict[str, Any]:
    """Paid sales by the hour the order was rung up, on the location's own clock: 24 rows,
    midnight to 11pm, summed over every day in the range."""
    location = _location(session, location_id)
    rng = resolve_range(location, start, end)
    zone = ZoneInfo(location.timezone)
    hours = [{"hour": hour, "orders": 0, "sales_cents": 0} for hour in range(24)]
    for sale in _orders(session, location_id, rng):
        rung_up = sale.order.placed_at or sale.order.created_at
        row = hours[as_aware(rung_up).astimezone(zone).hour]
        row["orders"] += 1
        row["sales_cents"] += sale.money.total_cents
    return {
        **_envelope(location, rng),
        "days": len(rng.days),
        "rows": hours,
        "totals": {
            "orders": sum(r["orders"] for r in hours),
            "sales_cents": sum(r["sales_cents"] for r in hours),
        },
    }


# --- sales by item and by category ------------------------------------------------------


def _mix_totals(rows: list[dict[str, Any]], discounts: int, surcharges: int) -> dict[str, int]:
    """What the items come to, and how that ties back to sales."""
    sold = sum(r["sales_cents"] for r in rows)
    return {
        "quantity": sum(r["quantity"] for r in rows),
        "sales_cents": sold,
        "discounts_cents": discounts,
        "surcharges_cents": surcharges,
        "paid_sales_cents": sold - discounts + surcharges,
    }


def sales_by_item(
    session: Session, location_id: str, start: date | None = None, end: date | None = None
) -> dict[str, Any]:
    """What sold, best seller first: each item as it was named and filed when it was sold
    (the order line's snapshot, never today's menu), how many, what they came to with
    their extras, and that as a share of everything sold."""
    location = _location(session, location_id)
    rng = resolve_range(location, start, end)
    items: dict[tuple[str, str | None], dict[str, int]] = {}
    discounts = surcharges = 0
    for sale in _orders(session, location_id, rng):
        discounts += sale.discounts_cents
        surcharges += sale.surcharges_cents
        quantity = extended_quantities(sale.lines)
        by_id = {line.id: line for line in sale.lines}
        for line in sale.lines:
            item = by_id.get(line.parent_line_id or "", line)
            key = (item.name_snapshot, item.category_snapshot or None)
            row = items.setdefault(key, {"quantity": 0, "sales_cents": 0, "extras_cents": 0})
            cents = line.unit_price_cents * quantity[line.id]
            row["sales_cents"] += cents
            if line.parent_line_id is None:
                row["quantity"] += line.quantity
            else:
                row["extras_cents"] += cents
    total = sum(r["sales_cents"] for r in items.values())
    rows: list[dict[str, Any]] = [
        {"name": name, "category": category, **row, "share_bp": _share_bp(row["sales_cents"], total)}
        for (name, category), row in items.items()
    ]
    rows.sort(
        key=lambda r: (-r["sales_cents"], -r["quantity"], r["name"], r["category"] or "")
    )
    return {
        **_envelope(location, rng),
        "rows": rows,
        "totals": _mix_totals(rows, discounts, surcharges),
    }


def sales_by_category(
    session: Session, location_id: str, start: date | None = None, end: date | None = None
) -> dict[str, Any]:
    """Sales by category, the close-out's "revenue by class" over a range: an extra with
    no category of its own counts in its item's, once per unit of the item. ``category`` is
    null for items filed under none."""
    location = _location(session, location_id)
    rng = resolve_range(location, start, end)
    classes: dict[str | None, dict[str, int]] = {}
    discounts = surcharges = 0
    for sale in _orders(session, location_id, rng):
        discounts += sale.discounts_cents
        surcharges += sale.surcharges_cents
        quantity = extended_quantities(sale.lines)
        by_id = {line.id: line for line in sale.lines}
        for line in sale.lines:
            category = line.category_snapshot
            if category is None and line.parent_line_id is not None:
                parent = by_id.get(line.parent_line_id)
                category = parent.category_snapshot if parent is not None else None
            row = classes.setdefault(category or None, {"quantity": 0, "sales_cents": 0})
            row["sales_cents"] += line.unit_price_cents * quantity[line.id]
            if line.parent_line_id is None:
                row["quantity"] += line.quantity
    total = sum(r["sales_cents"] for r in classes.values())
    rows: list[dict[str, Any]] = [
        {"category": category, **row, "share_bp": _share_bp(row["sales_cents"], total)}
        for category, row in classes.items()
    ]
    rows.sort(key=lambda r: (-r["sales_cents"], r["category"] or ""))
    return {
        **_envelope(location, rng),
        "rows": rows,
        "totals": _mix_totals(rows, discounts, surcharges),
    }


# --- sales by channel -------------------------------------------------------------------


def sales_by_channel(
    session: Session, location_id: str, start: date | None = None, end: date | None = None
) -> dict[str, Any]:
    """Paid orders and sales by where the order came from. Every channel is listed, so a
    quiet one shows as nothing rather than going missing."""
    location = _location(session, location_id)
    rng = resolve_range(location, start, end)
    channels: dict[str, dict[str, int]] = {
        channel: {"orders": 0, "sales_cents": 0} for channel in CHANNEL_LABELS
    }
    for sale in _orders(session, location_id, rng):
        row = channels.setdefault(sale.order.channel, {"orders": 0, "sales_cents": 0})
        row["orders"] += 1
        row["sales_cents"] += sale.money.total_cents
    total = sum(r["sales_cents"] for r in channels.values())
    rows: list[dict[str, Any]] = [
        {
            "channel": channel,
            "label": CHANNEL_LABELS.get(channel, channel),
            **row,
            "share_bp": _share_bp(row["sales_cents"], total),
            "average_cents": _average(row["sales_cents"], row["orders"]),
        }
        for channel, row in channels.items()
    ]
    orders = sum(r["orders"] for r in rows)
    return {
        **_envelope(location, rng),
        "rows": rows,
        "totals": {
            "orders": orders,
            "sales_cents": total,
            "average_cents": _average(total, orders),
        },
    }


def _average(cents: int, count: int) -> int:
    if count <= 0:
        return 0
    return int((Decimal(cents) / count).quantize(Decimal(1), ROUND_HALF_UP))


# --- payments by type -------------------------------------------------------------------

_PAYMENT_SUMS = ("payments", "amount_cents", "tips_cents", "refunds", "refunds_cents", "net_cents")


def payments_by_type(
    session: Session, location_id: str, start: date | None = None, end: date | None = None
) -> dict[str, Any]:
    """Money taken by how it was paid: payments toward orders, tips on top, refunds given
    back the same way, and what is left (payments + tips - refunds)."""
    location = _location(session, location_id)
    rng = resolve_range(location, start, end)
    types: dict[str, dict[str, int]] = {}

    def row(provider: str) -> dict[str, int]:
        return types.setdefault(provider, dict.fromkeys(_PAYMENT_SUMS, 0))

    for provider, count, amount, tips in session.execute(
        select(
            Payment.provider,
            func.count(),
            func.sum(Payment.amount_cents),
            func.sum(Payment.tip_cents),
        )
        .where(
            Payment.location_id == location_id,
            Payment.business_date.between(rng.start, rng.end),
            Payment.status == "captured",
        )
        .group_by(Payment.provider)
    ):
        row(provider).update(
            payments=int(count), amount_cents=int(amount or 0), tips_cents=int(tips or 0)
        )
    for provider, count, amount in session.execute(
        select(Refund.provider, func.count(), func.sum(Refund.amount_cents))
        .where(Refund.location_id == location_id, Refund.business_date.between(rng.start, rng.end))
        .group_by(Refund.provider)
    ):
        row(provider).update(refunds=int(count), refunds_cents=int(amount or 0))

    rows: list[dict[str, Any]] = []
    for provider, sums in types.items():
        sums["net_cents"] = sums["amount_cents"] + sums["tips_cents"] - sums["refunds_cents"]
        rows.append(
            {"provider": provider, "label": PROVIDER_LABELS.get(provider, provider), **sums}
        )
    rows.sort(key=lambda r: (-r["amount_cents"], r["provider"]))
    return {
        **_envelope(location, rng),
        "rows": rows,
        "totals": {key: sum(r[key] for r in rows) for key in _PAYMENT_SUMS},
    }


# --- what the event log knows that the projections don't ----------------------------------


def _events(
    session: Session, location_id: str, rng: DateRange, types: Sequence[str]
) -> Iterator[tuple[str, str, date, dict[str, Any]]]:
    """``(type, device_id, business_date, payload)`` for the range's events of ``types``,
    in the log's canonical order, so the first one seen for an order, payment or refund
    is the one that was applied."""
    for window in rng.windows():
        yield from (
            (kind, device_id, day, payload or {})
            for kind, device_id, day, payload in session.execute(
                select(Event.type, Event.device_id, Event.business_date, Event.payload)
                .where(
                    Event.location_id == location_id,
                    Event.business_date.between(window.start, window.end),
                    Event.type.in_(types),
                )
                .order_by(Event.occurred_at, Event.event_id)
            )
        )


# --- staff ------------------------------------------------------------------------------

_APPROVALS = (
    "voids",
    "voids_cents",
    "discounts",
    "discounts_cents",
    "refunds",
    "refunds_cents",
    "items_removed",
)
_STAFF_SUMS = (
    "days_worked",
    "worked_minutes",
    "break_minutes",
    "paid_minutes",
    "rostered_minutes",
    *_APPROVALS,
    "timesheets_approved",
)


def _hours(session: Session, location: Location, rng: DateRange) -> list[dict[str, Any]]:
    """Each person's day at work: what the roster planned and what the time clock recorded.
    Paid minutes are attendance less unpaid breaks, as a timesheet totals them; someone
    still clocked on has no finished time yet."""
    days: dict[tuple[date, str], dict[str, Any]] = {}

    def day(business_date: date, staff_id: str) -> dict[str, Any]:
        return days.setdefault(
            (business_date, staff_id),
            {
                "rostered_start": None,
                "rostered_end": None,
                "rostered_minutes": 0,
                "clock_in_at": None,
                "clock_out_at": None,
                "worked_minutes": 0,
                "break_minutes": 0,
                "still_on": False,
            },
        )

    in_range = RosteredShift.business_date.between(rng.start, rng.end)
    for shift in session.scalars(
        select(RosteredShift)
        .where(RosteredShift.location_id == location.id, in_range)
        .order_by(RosteredShift.starts_at, RosteredShift.id)
    ):
        row = day(shift.business_date, shift.staff_id)
        starts, ends = as_aware(shift.starts_at), as_aware(shift.ends_at)
        row["rostered_start"] = min(row["rostered_start"] or starts, starts)
        row["rostered_end"] = max(row["rostered_end"] or ends, ends)
        row["rostered_minutes"] += _minutes(starts, ends)
    for entry in session.scalars(
        select(ClockEntry)
        .where(
            ClockEntry.location_id == location.id,
            ClockEntry.business_date.between(rng.start, rng.end),
        )
        .order_by(ClockEntry.clock_in_at, ClockEntry.id)
    ):
        row = day(entry.business_date, entry.staff_id)
        clocked_on = as_aware(entry.clock_in_at)
        row["clock_in_at"] = min(row["clock_in_at"] or clocked_on, clocked_on)
        if entry.clock_out_at is None:
            row["still_on"] = True
            continue
        clocked_off = as_aware(entry.clock_out_at)
        row["clock_out_at"] = max(row["clock_out_at"] or clocked_off, clocked_off)
        row["worked_minutes"] += _minutes(clocked_on, clocked_off)
        row["break_minutes"] += entry.break_minutes

    names = _staff_names(session, location.id)
    rows = []
    for (business_date, staff_id), row in days.items():
        rows.append(
            {
                "business_date": business_date.isoformat(),
                "staff_id": staff_id,
                "name": names.get(staff_id, "Unknown staff member"),
                **row,
                "rostered_start": _iso(row["rostered_start"]),
                "rostered_end": _iso(row["rostered_end"]),
                "clock_in_at": _iso(row["clock_in_at"]),
                "clock_out_at": None if row["still_on"] else _iso(row["clock_out_at"]),
                "paid_minutes": max(row["worked_minutes"] - row["break_minutes"], 0),
            }
        )
    rows.sort(key=lambda r: (r["business_date"], r["name"], r["staff_id"]))
    return rows


def _staff_names(session: Session, location_id: str) -> dict[str, str]:
    return {
        staff_id: name
        for staff_id, name in session.execute(
            select(Staff.id, Staff.name).where(Staff.location_id == location_id)
        )
    }


def staff_hours(
    session: Session, location_id: str, start: date | None = None, end: date | None = None
) -> dict[str, Any]:
    """The roster and the time clock, one row per person per business date."""
    location = _location(session, location_id)
    rng = resolve_range(location, start, end)
    return {**_envelope(location, rng), "rows": _hours(session, location, rng)}


def staff_report(
    session: Session, location_id: str, start: date | None = None, end: date | None = None
) -> dict[str, Any]:
    """Each staff member over the range, from what records a person: their days and hours
    on the time clock against the roster, and what their manager's PIN approved (voids,
    discounts on paid orders, refunds, items taken off after the kitchen had them,
    timesheets). Approvals nobody is recorded for are in ``unattributed``. Sales are not
    here: nothing records who rang up an order (``not_recorded``)."""
    location = _location(session, location_id)
    rng = resolve_range(location, start, end)
    people: dict[str, dict[str, int]] = {}
    unattributed = dict.fromkeys(_APPROVALS, 0)
    named: dict[str, str] = {}  # the name an event recorded, for someone no longer on file

    def person(staff_id: str | None) -> dict[str, int]:
        if not staff_id:
            return unattributed
        return people.setdefault(staff_id, dict.fromkeys(_STAFF_SUMS, 0))

    for row in _hours(session, location, rng):
        sums = person(row["staff_id"])
        sums["days_worked"] += 1 if row["clock_in_at"] else 0
        for key in ("worked_minutes", "break_minutes", "paid_minutes", "rostered_minutes"):
            sums[key] += row[key]

    # Who approved what is only in the events for voids and for items taken off.
    void_approver: dict[str, str | None] = {}
    removal_approver: dict[str, str | None] = {}
    for kind, _, _, payload in _events(
        session, location_id, rng, (EventType.ORDER_VOIDED, EventType.ORDER_LINES_REMOVED)
    ):
        approver = payload.get("approved_by")
        if approver and payload.get("approved_by_name"):
            named.setdefault(approver, payload["approved_by_name"])
        if kind == EventType.ORDER_VOIDED:
            void_approver.setdefault(payload.get("order_id", ""), approver)
        else:
            for line_id in payload.get("line_ids") or []:
                removal_approver.setdefault(line_id, approver)

    for voided in _orders(session, location_id, rng, states=(VOIDED,)):
        sums = person(void_approver.get(voided.order.id))
        sums["voids"] += 1
        sums["voids_cents"] += voided.money.total_cents
    for sale in _orders(session, location_id, rng):
        for adj in sale.adjustments:
            if adj.kind == "discount":
                sums = person(adj.approved_by)
                sums["discounts"] += 1
                sums["discounts_cents"] += -sale.money.adjustments[adj.id]
    for refund in session.scalars(
        select(Refund).where(
            Refund.location_id == location_id, Refund.business_date.between(rng.start, rng.end)
        )
    ):
        sums = person(refund.approved_by)
        sums["refunds"] += 1
        sums["refunds_cents"] += refund.amount_cents
    for line_id in session.scalars(
        select(OrderLine.id)
        .join(Order, Order.id == OrderLine.order_id)
        .where(
            Order.location_id == location_id,
            Order.business_date.between(rng.start, rng.end),
            OrderLine.parent_line_id.is_(None),
            OrderLine.removed_at.is_not(None),
            OrderLine.sent_at.is_not(None),
        )
    ):
        person(removal_approver.get(line_id))["items_removed"] += 1
    for approver, count in session.execute(
        select(Timesheet.approved_by_staff_id, func.count())
        .where(
            Timesheet.location_id == location_id,
            Timesheet.business_date.between(rng.start, rng.end),
            Timesheet.approved_by_staff_id.is_not(None),
        )
        .group_by(Timesheet.approved_by_staff_id)
    ):
        person(approver)["timesheets_approved"] += int(count)

    staff = {
        s.id: s for s in session.scalars(select(Staff).where(Staff.location_id == location_id))
    }
    rows: list[dict[str, Any]] = []
    for staff_id in {*people, *(s.id for s in staff.values() if s.active)}:
        member = staff.get(staff_id)
        rows.append(
            {
                "staff_id": staff_id,
                "name": member.name if member else named.get(staff_id, "Unknown staff member"),
                "role": member.role if member else None,
                "active": member.active if member else False,
                **people.get(staff_id, dict.fromkeys(_STAFF_SUMS, 0)),
            }
        )
    rows.sort(key=lambda r: (r["name"], r["staff_id"]))
    return {
        **_envelope(location, rng),
        "rows": rows,
        "unattributed": unattributed,
        "totals": {
            key: sum(r[key] for r in rows) + unattributed.get(key, 0) for key in _STAFF_SUMS
        },
        "not_recorded": list(NOT_RECORDED),
    }


# --- shifts -----------------------------------------------------------------------------

_SHIFT_SUMS = (
    "orders",
    "voided_orders",
    "sales_cents",
    "payments_cents",
    "cash_cents",
    "card_cents",
    "other_cents",
    "tips_cents",
    "refunds_cents",
)


def shift_report(
    session: Session, location_id: str, start: date | None = None, end: date | None = None
) -> dict[str, Any]:
    """A shift, as far as the records go, is one till on one business date: the orders it
    rang up (and how many of them were voided), their paid sales, the payments and tips it
    took by type, and the refunds it gave. Payments and refunds belong to the till that
    took or gave them, which the event log records, so each till's cash is its own drawer's.
    ``staff_hours`` lists who was rostered and clocked on those dates; the two are not
    joined, because nothing ties a person to a till."""
    location = _location(session, location_id)
    rng = resolve_range(location, start, end)
    shifts: dict[tuple[date, str | None], dict[str, Any]] = {}

    def shift(business_date: date, device_id: str | None) -> dict[str, Any]:
        return shifts.setdefault(
            (business_date, device_id),
            {**dict.fromkeys(_SHIFT_SUMS, 0), "first_order_at": None, "last_order_at": None},
        )

    for day, device_id, state, count, first, last in session.execute(
        select(
            Order.business_date,
            Order.device_id,
            Order.state,
            func.count(),
            func.min(Order.placed_at),
            func.max(Order.placed_at),
        )
        .where(Order.location_id == location_id, Order.business_date.between(rng.start, rng.end))
        .group_by(Order.business_date, Order.device_id, Order.state)
    ):
        row = shift(day, device_id)
        row["voided_orders" if state == VOIDED else "orders"] += int(count)
        if first is not None and last is not None:
            first, last = as_aware(first), as_aware(last)
            row["first_order_at"] = min(row["first_order_at"] or first, first)
            row["last_order_at"] = max(row["last_order_at"] or last, last)
    for sale in _orders(session, location_id, rng):
        shift(sale.order.business_date, sale.order.device_id)["sales_cents"] += sale.money.total_cents

    # The till that took a payment or gave a refund is on the event, not on the row.
    taken_on: dict[str, str] = {}
    refunded_on: dict[str, str] = {}
    for kind, device_id, _, payload in _events(
        session, location_id, rng, (EventType.ORDER_PAID, EventType.ORDER_REFUNDED)
    ):
        if kind == EventType.ORDER_PAID:
            taken_on.setdefault((payload.get("payment") or {}).get("id", ""), device_id)
        else:
            refunded_on.setdefault((payload.get("refund") or {}).get("id", ""), device_id)
    for payment in session.scalars(
        select(Payment).where(
            Payment.location_id == location_id,
            Payment.business_date.between(rng.start, rng.end),
            Payment.status == "captured",
        )
    ):
        row = shift(payment.business_date, taken_on.get(payment.id))
        row["payments_cents"] += payment.amount_cents
        row["tips_cents"] += payment.tip_cents
        if payment.provider == "cash":
            row["cash_cents"] += payment.amount_cents
        elif payment.provider in _CARD_PROVIDERS:
            row["card_cents"] += payment.amount_cents
        else:
            row["other_cents"] += payment.amount_cents
    for refund in session.scalars(
        select(Refund).where(
            Refund.location_id == location_id, Refund.business_date.between(rng.start, rng.end)
        )
    ):
        shift(refund.business_date, refunded_on.get(refund.id))["refunds_cents"] += (
            refund.amount_cents
        )

    tills = {
        device_id: name
        for device_id, name in session.execute(
            select(Device.id, Device.name).where(Device.location_id == location_id)
        )
    }
    rows: list[dict[str, Any]] = [
        {
            "business_date": day.isoformat(),
            "device_id": device_id,
            "till": tills.get(device_id or "", "Till not recorded"),
            **row,
            "first_order_at": _iso(row["first_order_at"]),
            "last_order_at": _iso(row["last_order_at"]),
        }
        for (day, device_id), row in shifts.items()
    ]
    rows.sort(key=lambda r: (r["business_date"], r["till"], r["device_id"] or ""))
    return {
        **_envelope(location, rng),
        "rows": rows,
        "totals": {key: sum(r[key] for r in rows) for key in _SHIFT_SUMS},
        "staff_hours": _hours(session, location, rng),
        "not_recorded": list(NOT_RECORDED),
    }


# --- CSV --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Column:
    key: str
    heading: str
    kind: str = "text"  # text | count | money | percent | hours | time | yes_no


@dataclass(frozen=True)
class Report:
    build: Callable[[Session, str, date | None, date | None], dict[str, Any]]
    columns: tuple[Column, ...]
    total: bool = True  # end with a Total row from the report's totals


def _money(key: str, heading: str) -> Column:
    return Column(key, heading, "money")


def _count(key: str, heading: str) -> Column:
    return Column(key, heading, "count")


REPORTS: dict[str, Report] = {
    "by-day": Report(
        sales_by_day,
        (
            Column("business_date", "Date"),
            Column("weekday", "Day"),
            _count("orders", "Paid orders"),
            _count("voided_orders", "Voided orders"),
            _money("sales_cents", "Sales"),
            _money("gst_cents", "GST"),
            _money("sales_ex_gst_cents", "Sales ex GST"),
            _money("discounts_cents", "Discounts"),
            _money("surcharges_cents", "Surcharges"),
            _money("payments_cents", "Payments taken"),
            _money("tips_cents", "Tips"),
            _money("refunds_cents", "Refunds"),
            _money("net_sales_cents", "Net sales"),
        ),
    ),
    "by-hour": Report(
        sales_by_hour,
        (
            Column("hour", "Hour", "hour"),
            _count("orders", "Paid orders"),
            _money("sales_cents", "Sales"),
        ),
    ),
    "by-item": Report(
        sales_by_item,
        (
            Column("name", "Item"),
            Column("category", "Category", "category"),
            _count("quantity", "Quantity"),
            _money("sales_cents", "Sales"),
            _money("extras_cents", "Of which extras"),
            Column("share_bp", "Share of total %", "percent"),
        ),
    ),
    "by-category": Report(
        sales_by_category,
        (
            Column("category", "Category", "category"),
            _count("quantity", "Quantity"),
            _money("sales_cents", "Sales"),
            Column("share_bp", "Share of total %", "percent"),
        ),
    ),
    "by-channel": Report(
        sales_by_channel,
        (
            Column("label", "Channel"),
            _count("orders", "Paid orders"),
            _money("sales_cents", "Sales"),
            Column("share_bp", "Share of total %", "percent"),
            _money("average_cents", "Average order"),
        ),
    ),
    "by-payment": Report(
        payments_by_type,
        (
            Column("label", "Payment type"),
            _count("payments", "Payments"),
            _money("amount_cents", "Paid toward orders"),
            _money("tips_cents", "Tips"),
            _count("refunds", "Refunds"),
            _money("refunds_cents", "Refunded"),
            _money("net_cents", "Net"),
        ),
    ),
    "by-staff": Report(
        staff_report,
        (
            Column("name", "Staff member"),
            Column("role", "Role"),
            _count("days_worked", "Days clocked on"),
            Column("paid_minutes", "Paid hours", "hours"),
            Column("rostered_minutes", "Rostered hours", "hours"),
            _count("voids", "Voids approved"),
            _money("voids_cents", "Voids value"),
            _count("discounts", "Discounts approved"),
            _money("discounts_cents", "Discounts value"),
            _count("refunds", "Refunds approved"),
            _money("refunds_cents", "Refunds value"),
            _count("items_removed", "Sent items taken off"),
            _count("timesheets_approved", "Timesheets approved"),
        ),
    ),
    "by-shift": Report(
        shift_report,
        (
            Column("business_date", "Date"),
            Column("till", "Till"),
            Column("first_order_at", "First order", "time"),
            Column("last_order_at", "Last order", "time"),
            _count("orders", "Orders"),
            _count("voided_orders", "Voided orders"),
            _money("sales_cents", "Paid sales"),
            _money("cash_cents", "Cash taken"),
            _money("card_cents", "Card taken"),
            _money("other_cents", "Other payments"),
            _money("tips_cents", "Tips"),
            _money("refunds_cents", "Refunds given"),
        ),
    ),
    "staff-hours": Report(
        staff_hours,
        (
            Column("business_date", "Date"),
            Column("name", "Staff member"),
            Column("rostered_start", "Rostered from", "time"),
            Column("rostered_end", "Rostered to", "time"),
            Column("rostered_minutes", "Rostered hours", "hours"),
            Column("clock_in_at", "Clocked on", "time"),
            Column("clock_out_at", "Clocked off", "time"),
            _count("break_minutes", "Break minutes"),
            Column("paid_minutes", "Paid hours", "hours"),
            Column("still_on", "Still clocked on", "yes_no"),
        ),
        total=False,
    ),
}


def _dollars(cents: int) -> str:
    """Integer cents as dollars for a spreadsheet: 1850 -> "18.50", never through a float."""
    sign = "-" if cents < 0 else ""
    return f"{sign}{abs(cents) // 100}.{abs(cents) % 100:02d}"


def _text(value: Any) -> str:
    """A cell a spreadsheet won't run as a formula: a name starting with = + - or @ is
    quoted, so a dish called "=SUM(A1)" stays a name."""
    text = "" if value is None else str(value)
    return f"'{text}" if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _cell(column: Column, value: Any, zone: ZoneInfo) -> str:
    if column.kind == "category":
        return _text(value) if value else "No category"
    if value is None:
        return ""
    if column.kind == "money":
        return _dollars(int(value))
    if column.kind == "percent":
        return f"{Decimal(int(value)) / 100:.1f}"
    if column.kind == "hours":
        return f"{Decimal(int(value)) / 60:.2f}"
    if column.kind == "hour":
        return f"{int(value):02d}:00"
    if column.kind == "time":
        return datetime.fromisoformat(value).astimezone(zone).strftime("%Y-%m-%d %H:%M")
    if column.kind == "yes_no":
        return "yes" if value else ""
    if column.kind == "count":
        return str(int(value))
    return _text(value)


def report_csv(
    session: Session,
    location_id: str,
    name: str,
    start: date | None = None,
    end: date | None = None,
) -> str:
    """One report as a spreadsheet: a heading row, the report's rows and, where the report
    has totals, a last row labelled Total. Money is in dollars, times are the location's
    local time, shares are percentages and hours are decimal hours."""
    report = REPORTS.get(name)
    if report is None:
        raise NotFound(
            f"unknown report {name!r}; one of {', '.join(REPORTS)}", code="unknown_report"
        )
    data = report.build(session, location_id, start, end)
    zone = ZoneInfo(data["timezone"])
    buf = StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow([column.heading for column in report.columns])
    for row in data["rows"]:
        writer.writerow([_cell(column, row.get(column.key), zone) for column in report.columns])
    if name == "by-staff" and any(data["unattributed"].values()):
        blank = {"name": "No manager recorded", **data["unattributed"]}
        writer.writerow([_cell(column, blank.get(column.key), zone) for column in report.columns])
    if report.total and data["rows"]:
        totals = data["totals"]
        cells = [
            _cell(column, totals[column.key], zone)
            if column.key in totals and column.kind not in ("text", "category", "time", "hour")
            else ""
            for column in report.columns
        ]
        cells[0] = "Total"
        writer.writerow(cells)
    return buf.getvalue()
