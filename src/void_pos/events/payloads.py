"""Payload schemas for each event type the order pipeline understands.

Every event is validated against its schema before it reaches the log, whether it came
from an online command or a device's offline sync batch. Unknown keys are tolerated so a
newer device can send extra fields to an older server. Money and counts are strict
(``"1001"`` is not an order number), so the stored payload is exactly what passed
validation and the projection can read it as-is.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..ids import Ulid
from ..linetree import MAX_LINE_DEPTH
from ..totals import total_cents
from .types import EventType

MAX_LINE_CENTS = 10_000_000  # $100,000 per line: a typo guard, not a business limit
MAX_ORDER_LINES = 1000  # lines on one order, items and modifiers, however many adds

Channel = Literal["pos", "voice", "qr", "web", "aggregator"]
Fulfillment = Literal["pickup", "delivery", "dine_in"]
CURRENCY_PATTERN = r"^[A-Z]{3}$"


class _Payload(BaseModel):
    model_config = ConfigDict(extra="ignore")


class OrderLineIn(_Payload):
    """One order line. A modifier is a child line pointing at its item line; a modifier's
    own choice (a sub-modifier) is a child line pointing at that modifier's line."""

    id: Ulid
    parent_line_id: Ulid | None = None
    menu_item_id: Ulid | None = None
    modifier_id: Ulid | None = None
    quantity: int = Field(default=1, ge=1, le=999, strict=True)
    name_snapshot: str = Field(min_length=1, max_length=200)
    kitchen_name_snapshot: str | None = Field(default=None, max_length=200)
    unit_price_cents: int = Field(ge=-MAX_LINE_CENTS, le=MAX_LINE_CENTS, strict=True)
    tax_rate_snapshot: float = Field(default=0, ge=0, le=1, strict=True)
    category_snapshot: str | None = Field(default=None, max_length=120)
    seat_number: int | None = Field(default=None, ge=1, le=999, strict=True)
    course_number: int | None = Field(default=None, ge=1, le=20, strict=True)


def check_line_tree(lines: list[OrderLineIn]) -> None:
    """Modifiers sit under an item in the same order, and a modifier's own choices under
    that modifier: item -> modifier -> sub-modifier and no deeper. Prices add up to >= 0."""
    ids = [line.id for line in lines]
    if len(set(ids)) != len(ids):
        raise ValueError("line ids must be unique within an order")
    by_id = {line.id: line for line in lines}
    if all(line.parent_line_id is not None for line in lines):
        raise ValueError("an order needs at least one item line")
    for line in lines:
        if line.parent_line_id is None:
            if line.unit_price_cents < 0:
                raise ValueError(f"item line {line.id} can't have a negative price")
            continue
        parent = by_id.get(line.parent_line_id)
        if parent is None:
            raise ValueError(
                f"modifier line {line.id} must point at an item line in the same order"
            )
        if parent.parent_line_id is not None:
            # Under a modifier: that modifier must sit straight under an item.
            item = by_id.get(parent.parent_line_id)
            if item is None or item.parent_line_id is not None:
                raise ValueError(
                    f"modifier line {line.id} is nested too deep: an item, its modifiers and "
                    f"their own choices make {MAX_LINE_DEPTH} levels, and that is the limit"
                )
        if line.seat_number is not None or line.course_number is not None:
            raise ValueError(
                f"modifier line {line.id} can't have its own seat or course; set them on its item"
            )
    if total_cents(lines) < 0:
        raise ValueError("the order total can't be negative")


class OrderPlaced(_Payload):
    order_id: Ulid
    order_number: int = Field(ge=1, strict=True)
    channel: Channel
    fulfillment: Fulfillment
    customer_id: Ulid | None = None
    table_label: str | None = Field(default=None, min_length=1, max_length=40)  # "12", "Patio 3"
    # Online orders: where a delivery goes, and a note the customer left.
    delivery_address: str | None = Field(default=None, min_length=1, max_length=400)
    customer_note: str | None = Field(default=None, min_length=1, max_length=400)
    lines: list[OrderLineIn] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def _line_tree(self) -> OrderPlaced:
        check_line_tree(self.lines)
        return self


class OrderRef(_Payload):
    order_id: Ulid


class OrderLinesAdded(_Payload):
    """More items for an order already placed (a table orders dessert). New item lines,
    each with its own modifiers (and their sub-modifiers); the lines already on the order
    don't change."""

    order_id: Ulid
    lines: list[OrderLineIn] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def _line_tree(self) -> OrderLinesAdded:
        check_line_tree(self.lines)
        return self


class OrderSent(OrderRef):
    """The kitchen got these lines. Without ``line_ids`` (older tills): every line it
    hadn't had yet."""

    line_ids: list[Ulid] | None = Field(default=None, max_length=MAX_ORDER_LINES)


class OrderReady(OrderRef):
    """The kitchen finished these lines: they leave the kitchen screen."""

    line_ids: list[Ulid] = Field(min_length=1, max_length=MAX_ORDER_LINES)


class OrderVoided(OrderRef):
    reason: str | None = Field(default=None, max_length=200)
    approved_by: Ulid | None = None  # the manager whose PIN approved it
    approved_by_name: str | None = Field(default=None, max_length=120)


class PaymentIn(_Payload):
    id: Ulid
    provider: str = Field(min_length=1, max_length=40)
    external_ref: str | None = Field(default=None, max_length=200)
    amount_cents: int = Field(ge=0, le=100 * MAX_LINE_CENTS, strict=True)  # toward the order
    tip_cents: int = Field(default=0, ge=0, le=MAX_LINE_CENTS, strict=True)  # on top, not sales
    currency: str = Field(default="AUD", pattern=CURRENCY_PATTERN)
    status: Literal["captured", "pending", "failed"] = "captured"


class _Approved(_Payload):
    """Who approved a change that needs a manager (named by id and, as a snapshot, name)."""

    approved_by: Ulid | None = None
    approved_by_name: str | None = Field(default=None, max_length=120)


class OrderLinesRemoved(_Approved):
    """Items taken off an open order, each with everything under it (its modifiers and
    their sub-modifiers)."""

    order_id: Ulid
    line_ids: list[Ulid] = Field(min_length=1, max_length=500)
    reason: str = Field(min_length=1, max_length=200)


class AdjustmentIn(_Payload):
    id: Ulid
    kind: Literal["discount", "surcharge"]
    basis: Literal["percent", "amount"]
    value: int = Field(ge=1, le=MAX_LINE_CENTS, strict=True)  # basis points, or cents
    label: str | None = Field(default=None, max_length=80)

    @model_validator(mode="after")
    def _percent_at_most_whole(self) -> AdjustmentIn:
        if self.basis == "percent" and self.value > 10_000:
            raise ValueError("a percentage adjustment is at most 100% (10000 basis points)")
        return self


class OrderAdjusted(_Approved):
    order_id: Ulid
    adjustment: AdjustmentIn


class OrderAdjustmentRemoved(_Approved):
    order_id: Ulid
    adjustment_id: Ulid


class RefundIn(_Payload):
    id: Ulid
    payment_id: Ulid
    amount_cents: int = Field(ge=1, le=100 * MAX_LINE_CENTS, strict=True)
    reason: str = Field(min_length=1, max_length=200)
    provider: str = Field(min_length=1, max_length=40)
    external_ref: str | None = Field(default=None, max_length=200)


class OrderRefunded(_Approved):
    order_id: Ulid
    refund: RefundIn


class OrderPaid(_Payload):
    order_id: Ulid
    payment: PaymentIn | None = None


class LoyaltyRecorded(_Payload):
    id: Ulid
    customer_id: Ulid
    order_id: Ulid | None = None
    points_delta: int = Field(strict=True)
    reason: str = Field(min_length=1, max_length=80)


PAYLOAD_SCHEMAS: dict[str, type[BaseModel]] = {
    EventType.ORDER_PLACED: OrderPlaced,
    EventType.ORDER_LINES_ADDED: OrderLinesAdded,
    EventType.ORDER_LINES_REMOVED: OrderLinesRemoved,
    EventType.ORDER_ADJUSTED: OrderAdjusted,
    EventType.ORDER_ADJUSTMENT_REMOVED: OrderAdjustmentRemoved,
    EventType.ORDER_REFUNDED: OrderRefunded,
    EventType.ORDER_SENT: OrderSent,
    EventType.ORDER_READY: OrderReady,
    EventType.ORDER_VOIDED: OrderVoided,
    EventType.ORDER_PAID: OrderPaid,
    EventType.LOYALTY_RECORDED: LoyaltyRecorded,
}
