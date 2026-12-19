from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from ..linetree import walk
from ..models import Order, OrderLine


@dataclass
class TicketLine:
    text: str
    quantity: int
    is_modifier: bool
    depth: int = 0  # 0 an item, 1 its modifier, 2 a modifier's own choice (sub-modifier)


@dataclass
class KitchenTicket:
    order_number: int
    channel: str
    fulfillment: str
    business_date: date
    lines: list[TicketLine]
    void_reason: str | None = None  # set: this ticket cancels the order in the kitchen
    heading: str = "ORDER"  # ADDED for items added later, REPRINT for a copy
    table_label: str | None = None
    station: str | None = None  # the kitchen station this ticket is for, when there are several


def build_kitchen_ticket(
    order: Order,
    lines: Iterable[OrderLine],
    *,
    void_reason: str | None = None,
    heading: str = "ORDER",
) -> KitchenTicket:
    """Group modifier child lines under their parent item, and a modifier's own choices
    under that modifier, preferring the kitchen-facing name (any script) over the
    customer-facing one."""
    ticket_lines = [
        TicketLine(
            text=line.kitchen_name_snapshot or line.name_snapshot,
            quantity=line.quantity,
            is_modifier=depth > 0,
            depth=depth,
        )
        for line, depth in walk(lines)
    ]

    return KitchenTicket(
        order_number=order.order_number,
        channel=order.channel,
        fulfillment=order.fulfillment,
        business_date=order.business_date,
        lines=ticket_lines,
        void_reason=void_reason,
        heading=heading,
        table_label=order.table_label,
    )
