"""Order commands from a paired till."""

from __future__ import annotations

from .kitchen import KitchenTicket, ReadyOutcome, kitchen_queue, mark_ready
from .service import (
    KitchenOutcome,
    OrderOutcome,
    VoidOutcome,
    add_lines,
    adjust_order,
    get_order,
    place_order,
    remove_adjustment,
    remove_lines,
    send_to_kitchen,
    void_order,
)
from .views import UNSETTLED, OrderView, list_orders, order_view, order_views

__all__ = [
    "UNSETTLED",
    "KitchenOutcome",
    "KitchenTicket",
    "OrderOutcome",
    "OrderView",
    "ReadyOutcome",
    "VoidOutcome",
    "add_lines",
    "adjust_order",
    "get_order",
    "kitchen_queue",
    "list_orders",
    "mark_ready",
    "order_view",
    "order_views",
    "place_order",
    "remove_adjustment",
    "remove_lines",
    "send_to_kitchen",
    "void_order",
]
