"""Customer upsert and order-history reads.

Matching within an org is by phone first, then email, so a returning customer who gives
the same number is recognised and their history accrues against one record. Nothing here
goes through the event log: a customer is reference data (like the menu), referenced by
``Order.customer_id`` and the loyalty ledger.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..errors import InvalidRequest, NotFound
from ..events.types import VOIDED
from ..models import Customer, Location, LoyaltyLedger, Order


def normalize_phone(phone: str | None) -> str | None:
    """Drop spaces and the usual separators; keep a leading ``+`` and the digits."""
    if phone is None:
        return None
    cleaned = "".join(ch for ch in phone if ch.isdigit() or ch == "+")
    return cleaned or None


def normalize_email(email: str | None) -> str | None:
    if email is None:
        return None
    cleaned = email.strip().lower()
    return cleaned or None


def get_customer(session: Session, customer_id: str) -> Customer:
    customer = session.get(Customer, customer_id)
    if customer is None:
        raise NotFound("customer not found")
    return customer


def find_customer(
    session: Session, *, org_id: str, phone: str | None, email: str | None
) -> Customer | None:
    """The org's customer matching this phone (preferred) or email, if any."""
    if phone:
        match = session.scalars(
            select(Customer).where(Customer.org_id == org_id, Customer.phone == phone)
        ).first()
        if match is not None:
            return match
    if email:
        return session.scalars(
            select(Customer).where(Customer.org_id == org_id, Customer.email == email)
        ).first()
    return None


def upsert_customer(
    session: Session,
    *,
    org_id: str,
    location_id: str,
    name: str | None,
    phone: str | None,
    email: str | None,
    marketing_opt_in: bool = False,
) -> Customer:
    """Find the org's customer (by phone then email) and update them, or create one. At
    least one of phone/email is required so the record is identifiable and reachable."""
    phone = normalize_phone(phone)
    email = normalize_email(email)
    if not phone and not email:
        raise InvalidRequest("give a phone number or an email address", code="customer_contact_required")
    customer = find_customer(session, org_id=org_id, phone=phone, email=email)
    if customer is None:
        customer = Customer(
            org_id=org_id,
            location_id=location_id,
            name=name,
            phone=phone,
            email=email,
            marketing_opt_in=marketing_opt_in,
        )
        session.add(customer)
        session.flush()
        return customer
    # Latest details win; never drop a contact we already hold just because this order
    # left it out.
    if name:
        customer.name = name
    if phone:
        customer.phone = phone
    if email:
        customer.email = email
    customer.marketing_opt_in = marketing_opt_in
    session.flush()
    return customer


def customer_orders(
    session: Session, customer_id: str, *, location_id: str | None = None, limit: int = 100
) -> list[Order]:
    """The customer's orders, newest first; with ``location_id``, only those placed there."""
    get_customer(session, customer_id)
    stmt = select(Order).where(Order.customer_id == customer_id)
    if location_id is not None:
        stmt = stmt.where(Order.location_id == location_id)
    return list(session.scalars(stmt.order_by(Order.id.desc()).limit(limit)).all())


@dataclass(frozen=True)
class CustomerSummary:
    customer: Customer
    orders: int  # orders at this location that weren't voided
    last_order_date: date | None
    loyalty_balance: int  # across the org: points follow the customer


def list_customers(
    session: Session, location_id: str, *, search: str | None = None, limit: int = 200
) -> list[CustomerSummary]:
    """This location's customers, the most recent to order first, each with how often they
    have ordered here and their points. A customer record is shared across the org, so one
    belongs to a location's list if they first left their details here or have an order
    here. ``search`` matches part of a name, phone number or email."""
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
    stmt = (
        select(Customer, orders.c.orders, orders.c.last_order_date)
        .outerjoin(orders, orders.c.customer_id == Customer.id)
        .where(
            Customer.org_id == location.org_id,
            or_(Customer.location_id == location_id, orders.c.customer_id.is_not(None)),
        )
    )
    term = (search or "").strip()
    if term:
        like = f"%{term}%"
        matches = [Customer.name.ilike(like), Customer.email.ilike(like)]
        if all(ch.isdigit() or ch in "+-() " for ch in term):
            # A number typed the local way ("0400 000 001") finds one stored with its
            # country code ("+61400000001"): match on the digits after any leading 0.
            digits = "".join(ch for ch in term if ch.isdigit()).lstrip("0")
            if digits:
                matches.append(Customer.phone.like(f"%{digits}%"))
        stmt = stmt.where(or_(*matches))
    rows = session.execute(
        stmt.order_by(
            orders.c.last_order_date.is_(None), orders.c.last_order_date.desc(), Customer.id.desc()
        ).limit(limit)
    ).all()
    ids = [customer.id for customer, _, _ in rows]
    balances: dict[str, int] = {}
    if ids:
        balances = {
            customer_id: int(points)
            for customer_id, points in session.execute(
                select(LoyaltyLedger.customer_id, func.sum(LoyaltyLedger.points_delta))
                .where(LoyaltyLedger.customer_id.in_(ids))
                .group_by(LoyaltyLedger.customer_id)
            )
        }
    return [
        CustomerSummary(
            customer=customer,
            orders=int(count or 0),
            last_order_date=last,
            loyalty_balance=balances.get(customer.id, 0),
        )
        for customer, count, last in rows
    ]
