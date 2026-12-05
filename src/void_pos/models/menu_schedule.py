from __future__ import annotations

from datetime import time

from sqlalchemy import ForeignKey, Integer, String, Time, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..ids import new_ulid
from .base import Base, TimestampMixin

EVERY_DAY = 0b1111111


class MenuCategorySchedule(Base, TimestampMixin):
    """When a whole menu category is sold at a location ("Lunch specials: 11:00 to 15:00,
    Monday to Friday"). The window works like an item's own (see ``menu.availability``),
    in the location's local time; ``weekdays`` is a bit per day, Monday = 1 up to
    Sunday = 64, naming the days a window *starts* on. A category without a row, or with
    no times and every day, sells whenever its items do."""

    __tablename__ = "menu_category_schedule"
    __table_args__ = (
        UniqueConstraint(
            "location_id", "category", name="uq_menu_category_schedule_location_category"
        ),
    )

    id: Mapped[str] = mapped_column(String(26), primary_key=True, default=new_ulid)
    location_id: Mapped[str] = mapped_column(ForeignKey("location.id"), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(120), nullable=False)
    available_from: Mapped[time | None] = mapped_column(Time, nullable=True)
    available_to: Mapped[time | None] = mapped_column(Time, nullable=True)
    weekdays: Mapped[int] = mapped_column(Integer, nullable=False, default=EVERY_DAY)
