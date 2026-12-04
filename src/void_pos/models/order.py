from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, DateTime, ForeignKey, Integer, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..ids import new_ulid
from .base import Base, TimestampMixin


class Order(Base, TimestampMixin):
    """Projected order header. Built by folding events — not written to directly in prod."""

    __tablename__ = "pos_order"
    # A till never reuses an order number: it's what the kitchen calls out.
    __table_args__ = (
        UniqueConstraint("device_id", "order_number", name="uq_order_device_number"),
    )

    id: Mapped[str] = mapped_column(String(26), primary_key=True, default=new_ulid)
    location_id: Mapped[str] = mapped_column(ForeignKey("location.id"), nullable=False, index=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("device.id"), nullable=False, index=True)
    customer_id: Mapped[str | None] = mapped_column(
        ForeignKey("customer.id"), nullable=True, index=True
    )
    order_number: Mapped[int] = mapped_column(Integer, nullable=False)  # from the device's range
    business_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(40), nullable=False)  # pos|voice|qr|web|aggregator
    fulfillment: Mapped[str] = mapped_column(String(20), nullable=False)  # pickup|delivery|dine_in
    state: Mapped[str] = mapped_column(String(20), nullable=False, default="open")  # open|sent|paid|voided
    table_label: Mapped[str | None] = mapped_column(String(40), nullable=True)  # "12", "Patio 3"
    # Where a delivery order goes, and a free-text note the customer left (online orders).
    # Unset for counter/dine-in orders.
    delivery_address: Mapped[str | None] = mapped_column(String(400), nullable=True)
    customer_note: Mapped[str | None] = mapped_column(String(400), nullable=True)
    # When the till rang it up (order.placed's occurred_at): an order synced later still
    # shows the time it was taken.
    placed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    lines: Mapped[list[OrderLine]] = relationship(
        back_populates="order", cascade="all, delete-orphan"
    )


class OrderLine(Base, TimestampMixin):
    """One line. A modifier selection is itself a line whose parent_line_id points at the
    item line it modifies. Name/price/tax/category are snapshots taken at sale time."""

    __tablename__ = "order_line"

    id: Mapped[str] = mapped_column(String(26), primary_key=True, default=new_ulid)
    order_id: Mapped[str] = mapped_column(ForeignKey("pos_order.id"), nullable=False, index=True)
    parent_line_id: Mapped[str | None] = mapped_column(
        ForeignKey("order_line.id"), nullable=True, index=True
    )
    menu_item_id: Mapped[str | None] = mapped_column(ForeignKey("menu_item.id"), nullable=True)
    modifier_id: Mapped[str | None] = mapped_column(ForeignKey("modifier.id"), nullable=True)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    name_snapshot: Mapped[str] = mapped_column(String(200), nullable=False)
    kitchen_name_snapshot: Mapped[str | None] = mapped_column(String(200), nullable=True)
    unit_price_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    tax_rate_snapshot: Mapped[Decimal] = mapped_column(Numeric(5, 4), nullable=False, default=0)
    category_snapshot: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # Dine-in: which seat the item is for and which course it fires with. Set on item
    # lines only; a modifier follows its item. Unset for counter and takeaway orders.
    seat_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    course_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # When the kitchen got this line (projected from order.sent); unset until then, so a
    # send after adding items prints only what's new.
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # When the kitchen finished this line (projected from order.ready); it then leaves the
    # kitchen screen.
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Taken off the order (with its modifiers); kept for the record, left out of totals.
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    order: Mapped[Order] = relationship(back_populates="lines")


class OrderAdjustment(Base, TimestampMixin):
    """A discount or a surcharge on the whole order: a percentage (in basis points, 1000 =
    10%) or a fixed amount in cents. Discounts apply to the items' subtotal, surcharges to
    the discounted subtotal; the amount follows the order as items change."""

    __tablename__ = "order_adjustment"

    id: Mapped[str] = mapped_column(String(26), primary_key=True, default=new_ulid)
    order_id: Mapped[str] = mapped_column(ForeignKey("pos_order.id"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # discount|surcharge
    basis: Mapped[str] = mapped_column(String(10), nullable=False)  # percent|amount
    value: Mapped[int] = mapped_column(Integer, nullable=False)
    label: Mapped[str | None] = mapped_column(String(80), nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(26), nullable=True)
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
