from __future__ import annotations

from sqlalchemy import Boolean, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..ids import new_ulid
from .base import Base, TimestampMixin


class KitchenStation(Base, TimestampMixin):
    """A place in the kitchen that makes part of an order ("Grill", "Bar"), with the
    printer its tickets go to. With no printer address it is screen-only. One station per
    location is the default: it gets every category that isn't assigned elsewhere. A
    location with no stations prints on the one printer from the server's settings."""

    __tablename__ = "kitchen_station"

    id: Mapped[str] = mapped_column(String(26), primary_key=True, default=new_ulid)
    location_id: Mapped[str] = mapped_column(ForeignKey("location.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    printer_host: Mapped[str | None] = mapped_column(String(255), nullable=True)
    printer_port: Mapped[int | None] = mapped_column(Integer, nullable=True)  # unset: 9100
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class KitchenStationCategory(Base, TimestampMixin):
    """A menu category's station. Categories are free text on the menu, so this holds the
    text; an order line is matched on its own category snapshot, ignoring case."""

    __tablename__ = "kitchen_station_category"
    __table_args__ = (
        UniqueConstraint(
            "location_id", "category", name="uq_kitchen_station_category_location_category"
        ),
    )

    id: Mapped[str] = mapped_column(String(26), primary_key=True, default=new_ulid)
    location_id: Mapped[str] = mapped_column(ForeignKey("location.id"), nullable=False, index=True)
    station_id: Mapped[str] = mapped_column(
        ForeignKey("kitchen_station.id"), nullable=False, index=True
    )
    category: Mapped[str] = mapped_column(String(120), nullable=False)
