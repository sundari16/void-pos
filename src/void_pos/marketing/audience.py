"""Who a campaign goes to: the venue's own opted-in customers who can be reached on the
channel, narrowed by one rule. The same phone number or email is only ever listed once."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..clock import local_date
from ..crm import normalize_email, normalize_phone
from ..errors import InvalidRequest, NotFound
from ..events.types import VOIDED
from ..models import Customer, Location, LoyaltyLedger, Order
from .sender import Channel

AUDIENCE_KINDS = ("all", "ordered_recent", "lapsed", "min_orders", "min_points")
_NEEDS_VALUE = {"ordered_recent", "lapsed", "min_orders", "min_points"}
_MAX_DAYS = 3650


@dataclass(frozen=True)
class Recipient:
    customer: Customer
    address: str  # the phone number or email to use


def check_audience(kind: str, value: int | None) -> None:
    if kind not in AUDIENCE_KINDS:
        raise InvalidRequest("choose who the message goes to", code="invalid_audience")
    if kind in _NEEDS_VALUE:
        if value is None or value < 1:
            raise InvalidRequest("give a number of 1 or more", code="invalid_audience")
        if kind in ("ordered_recent", "lapsed") and value > _MAX_DAYS:
            raise InvalidRequest("that is too many days", code="invalid_audience")


def audience(
    session: Session, location_id: str, channel: Channel, kind: str, value: int | None
) -> list[Recipient]:
    check_audience(kind, value)
    location = session.get(Location, location_id)
    if location is None:
        raise NotFound("location not found")
    orders = (
        select(
            Order.customer_id.label("customer_id"),
            func.count(Order.id).label("orders"),
            func.max(Order.business_date).label("last_order_date"),
        )
        .where(
            Order.customer_id.is_not(None),
            Order.state != VOIDED,
            Order.location_id == location_id,
        )
        .group_by(Order.customer_id)
        .subquery()
    )
    points = (
        select(
            LoyaltyLedger.customer_id.label("customer_id"),
            func.sum(LoyaltyLedger.points_delta).label("points"),
        )
        .group_by(LoyaltyLedger.customer_id)
        .subquery()
    )
    contact = Customer.phone if channel == "sms" else Customer.email
    stmt = (
        select(Customer)
        .outerjoin(orders, orders.c.customer_id == Customer.id)
        .outerjoin(points, points.c.customer_id == Customer.id)
        .where(
            Customer.org_id == location.org_id,
            or_(Customer.location_id == location_id, orders.c.customer_id.is_not(None)),
            Customer.marketing_opt_in.is_(True),
            contact.is_not(None),
            contact != "",
        )
        .order_by(Customer.id)
    )
    if kind in ("ordered_recent", "lapsed"):
        assert value is not None
        cutoff = local_date(location.timezone) - timedelta(days=value)
        if kind == "ordered_recent":
            stmt = stmt.where(orders.c.last_order_date >= cutoff)
        else:
            stmt = stmt.where(
                or_(orders.c.last_order_date.is_(None), orders.c.last_order_date < cutoff)
            )
    elif kind == "min_orders":
        assert value is not None
        stmt = stmt.where(func.coalesce(orders.c.orders, 0) >= value)
    elif kind == "min_points":
        assert value is not None
        stmt = stmt.where(func.coalesce(points.c.points, 0) >= value)

    seen: set[str] = set()
    found: list[Recipient] = []
    for customer in session.scalars(stmt).all():
        raw = customer.phone if channel == "sms" else customer.email
        address = normalize_phone(raw) if channel == "sms" else normalize_email(raw)
        if not address or address in seen:
            continue
        seen.add(address)
        found.append(Recipient(customer=customer, address=address))
    return found
