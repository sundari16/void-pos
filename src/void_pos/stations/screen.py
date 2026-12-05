"""The kitchen screen for one station: only that station's lines, and a Done that
finishes only them. With no station picked the screen uses the order-wide queue and Done
in ``orders.kitchen``, unchanged.

Kept out of the package's ``__init__`` because it builds on ``orders``, which itself
imports the ticket printing from this package.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..commands import Command, find_replay, record
from ..events import EventType
from ..models import Device, OrderLine
from ..orders import KitchenTicket, ReadyOutcome, get_order, kitchen_queue
from .routing import load_routing
from .service import station_at


def _order_lines(session: Session, order_ids: list[str]) -> dict[str, list[OrderLine]]:
    lines: dict[str, list[OrderLine]] = {}
    for line in session.scalars(
        select(OrderLine).where(OrderLine.order_id.in_(order_ids)).order_by(OrderLine.id)
    ):
        lines.setdefault(line.order_id, []).append(line)
    return lines


def station_queue(session: Session, location_id: str, station_id: str) -> list[KitchenTicket]:
    """The kitchen queue as one station sees it: each order's waiting lines that belong to
    the station, the longest-waiting first. An order with nothing for the station isn't
    listed. ``added`` means this station already finished earlier items of the order."""
    station = station_at(session, location_id, station_id)
    routing = load_routing(session, location_id)
    tickets = kitchen_queue(session, location_id)
    if routing is None or not tickets:
        return []
    all_lines = _order_lines(session, [ticket.order.id for ticket in tickets])
    queue: list[KitchenTicket] = []
    for ticket in tickets:
        lines = all_lines.get(ticket.order.id, [])
        by_id = {line.id: line for line in lines}
        here = {line.id for line in lines if routing.station_id(line, by_id) == station.id}
        waiting = [line for line in ticket.lines if line.id in here]
        if not waiting:
            continue
        queue.append(
            KitchenTicket(
                order=ticket.order,
                lines=waiting,
                sent_at=min(line.sent_at for line in waiting if line.sent_at is not None),
                added=any(line.ready_at is not None for line in lines if line.id in here),
            )
        )
    return sorted(queue, key=lambda t: (t.sent_at, t.order.id))


def mark_station_ready(
    session: Session, device: Device, order_id: str, station_id: str, command: Command
) -> ReadyOutcome:
    """Record ``order.ready`` for the order's waiting lines at one station, so its ticket
    leaves that station's screen and the other stations keep theirs. With nothing waiting
    there, nothing is recorded."""
    order = get_order(session, order_id, location_id=device.location_id, for_update=True)
    if find_replay(
        session, command, device=device, event_type=EventType.ORDER_READY, order_id=order_id
    ):
        return ReadyOutcome(order, lines_ready=0, replayed=True)
    station = station_at(session, device.location_id, station_id)
    routing = load_routing(session, device.location_id)
    lines = _order_lines(session, [order_id]).get(order_id, [])
    by_id = {line.id: line for line in lines}
    waiting = [
        line.id
        for line in lines
        if line.sent_at is not None
        and line.ready_at is None
        and line.removed_at is None
        and routing is not None
        and routing.station_id(line, by_id) == station.id
    ]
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
