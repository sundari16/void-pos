"""The kitchen screen: what the kitchen has been sent and hasn't finished, and marking it
done. A venue with no kitchen printer runs its kitchen from this; one with a printer can
use both."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..commands import Command, find_replay, record
from ..events import EventType
from ..events.types import REFUNDED, VOIDED
from ..models import Device, Order, OrderLine
from .service import get_order

# A line the kitchen has, hasn't finished, and that is still on the order.
_WAITING = (
    OrderLine.sent_at.is_not(None),
    OrderLine.ready_at.is_(None),
    OrderLine.removed_at.is_(None),
)


@dataclass(frozen=True)
class KitchenTicket:
    order: Order
    lines: list[OrderLine]  # items and their modifiers, in the order they were rung up
    sent_at: datetime  # when the longest-waiting of them reached the kitchen
    added: bool  # the kitchen already finished earlier items of this order


@dataclass(frozen=True)
class ReadyOutcome:
    order: Order
    lines_ready: int  # 0: nothing was waiting (another screen got there first)
    replayed: bool


def kitchen_queue(session: Session, location_id: str) -> list[KitchenTicket]:
    """One ticket per order with lines waiting in the kitchen, the longest-waiting first.
    A voided or refunded order drops off, and so does an item taken off its order."""
    rows = session.execute(
        select(OrderLine, Order)
        .join(Order, Order.id == OrderLine.order_id)
        .where(
            Order.location_id == location_id,
            Order.state.not_in((VOIDED, REFUNDED)),
            *_WAITING,
        )
        .order_by(OrderLine.id)
    ).all()
    orders: dict[str, Order] = {}
    lines: dict[str, list[OrderLine]] = {}
    for line, order in rows:
        orders[order.id] = order
        lines.setdefault(order.id, []).append(line)
    if not orders:
        return []
    had_before = set(
        session.scalars(
            select(OrderLine.order_id)
            .where(OrderLine.order_id.in_(list(orders)), OrderLine.ready_at.is_not(None))
            .distinct()
        )
    )
    tickets = [
        KitchenTicket(
            order=order,
            lines=lines[order_id],
            sent_at=min(line.sent_at for line in lines[order_id] if line.sent_at is not None),
            added=order_id in had_before,
        )
        for order_id, order in orders.items()
    ]
    return sorted(tickets, key=lambda t: (t.sent_at, t.order.id))


def mark_ready(session: Session, device: Device, order_id: str, command: Command) -> ReadyOutcome:
    """Record ``order.ready`` for every line of the order waiting in the kitchen, so its
    ticket leaves the kitchen screen. With nothing waiting, nothing is recorded."""
    order = get_order(session, order_id, location_id=device.location_id, for_update=True)
    if find_replay(
        session, command, device=device, event_type=EventType.ORDER_READY, order_id=order_id
    ):
        return ReadyOutcome(order, lines_ready=0, replayed=True)
    waiting = list(
        session.scalars(
            select(OrderLine.id)
            .where(OrderLine.order_id == order_id, *_WAITING)
            .order_by(OrderLine.id)
        )
    )
    if not waiting:
        return ReadyOutcome(order, lines_ready=0, replayed=False)
    record(
        session,
        device,
        command,
        event_type=EventType.ORDER_READY,
        payload={"order_id": order_id, "line_ids": waiting},
        business_date=order.business_date,
    )
    return ReadyOutcome(order, lines_ready=len(waiting), replayed=False)
