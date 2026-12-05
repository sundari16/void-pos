"""Selling hours for a whole menu category: "Lunch specials, 11:00 to 15:00, Monday to
Friday".

A category's hours are kept per location (``MenuCategorySchedule``) and work like an
item's own window (``availability.in_window``) plus the days of the week. They are checked
in the two places an item's own hours are: the menu every till, the online storefront and
the delivery apps read (``scheduled_till_menu`` wraps ``till_menu``), and when an order is
taken (``CategoryHours.require_open``, called by ``orders.rules``). An item's own hours,
when it has them, narrow the category's further. A category with no schedule is untouched.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, time
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..clock import as_aware, utcnow
from ..errors import Conflict, InvalidRequest
from ..models import MenuCategorySchedule
from ..models.menu_schedule import EVERY_DAY
from .availability import check_window, in_window
from .service import TillMenu, till_menu

DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def _key(category: str) -> str:
    return category.strip().casefold()


def days_of(weekdays: int) -> list[int]:
    """The days in a weekday bit set, Monday = 0."""
    return [d for d in range(7) if weekdays >> d & 1]


def weekdays_of(days: list[int]) -> int:
    bits = 0
    for day in days:
        bits |= 1 << day
    return bits


def _days_label(weekdays: int) -> str:
    days = days_of(weekdays)
    if len(days) == 7:
        return "every day"
    if days == list(range(days[0], days[-1] + 1)) and len(days) > 2:
        return f"{DAY_NAMES[days[0]]} to {DAY_NAMES[days[-1]]}"
    return ", ".join(DAY_NAMES[d][:3] for d in days)


def describe(rule: MenuCategorySchedule) -> str:
    start, end = rule.available_from, rule.available_to
    if start is None and end is None:
        hours = "all day"
    elif end is None:
        hours = f"from {start:%H:%M}"
    elif start is None:
        hours = f"until {end:%H:%M}"
    else:
        hours = f"{start:%H:%M} to {end:%H:%M}"
    return f"{hours}, {_days_label(rule.weekdays)}"


def local_now(timezone: str, at: datetime | None = None) -> datetime:
    """The location's wall-clock date and time, without a zone."""
    return as_aware(at or utcnow()).astimezone(ZoneInfo(timezone)).replace(tzinfo=None)


def _is_open(rule: MenuCategorySchedule, now: datetime) -> bool:
    t = now.time()
    if not in_window(rule.available_from, rule.available_to, t):
        return False
    day = now.weekday()
    start, end = rule.available_from, rule.available_to
    if start is not None and end is not None and start > end and t < end:
        day = (day - 1) % 7  # the small hours belong to the window that began yesterday
    return bool(rule.weekdays >> day & 1)


class CategoryHours:
    def __init__(self, rules: list[MenuCategorySchedule]) -> None:
        self._rules = {_key(rule.category): rule for rule in rules}

    @property
    def has_rules(self) -> bool:
        return bool(self._rules)

    def rule_for(self, category: str | None) -> MenuCategorySchedule | None:
        return self._rules.get(_key(category)) if category else None

    def is_open(self, category: str | None, now: datetime) -> bool:
        rule = self.rule_for(category)
        return rule is None or _is_open(rule, now)

    def require_open(
        self,
        category: str | None,
        *,
        name: str,
        line_id: str,
        menu_item_id: str | None,
        timezone: str,
        at: datetime | None = None,
    ) -> None:
        """Refuse an item whose category isn't being sold now (``item_unavailable``)."""
        rule = self.rule_for(category)
        now = local_now(timezone, at)
        if rule is not None and not _is_open(rule, now):
            raise Conflict(
                f"{name} isn't on sale now: {rule.category} is sold {describe(rule)}",
                code="item_unavailable",
                line_id=line_id,
                menu_item_id=menu_item_id,
            )


def list_schedules(session: Session, location_id: str) -> list[MenuCategorySchedule]:
    return list(
        session.scalars(
            select(MenuCategorySchedule)
            .where(MenuCategorySchedule.location_id == location_id)
            .order_by(MenuCategorySchedule.category)
        ).all()
    )


def load_hours(session: Session, location_id: str) -> CategoryHours:
    return CategoryHours(list_schedules(session, location_id))


def set_schedule(
    session: Session,
    location_id: str,
    category: str,
    *,
    available_from: time | None,
    available_to: time | None,
    days: list[int],
) -> MenuCategorySchedule | None:
    """Set a category's hours, replacing any earlier ones. No times and every day means
    "no restriction", which removes the schedule (returns None)."""
    category = category.strip()
    if not category or len(category) > 120:
        raise InvalidRequest("name a category", code="invalid_category")
    check_window(available_from, available_to)
    if not days or any(d < 0 or d > 6 for d in days):
        raise InvalidRequest("pick at least one day, Monday to Sunday", code="invalid_days")
    weekdays = weekdays_of(days)
    existing = next(
        (r for r in list_schedules(session, location_id) if _key(r.category) == _key(category)),
        None,
    )
    if available_from is None and available_to is None and weekdays == EVERY_DAY:
        if existing is not None:
            session.delete(existing)
            session.flush()
        return None
    if existing is None:
        existing = MenuCategorySchedule(location_id=location_id, category=category)
        session.add(existing)
    existing.category = category
    existing.available_from = available_from
    existing.available_to = available_to
    existing.weekdays = weekdays
    session.flush()
    return existing


def clear_schedule(session: Session, location_id: str, category: str) -> None:
    set_schedule(session, location_id, category, available_from=None, available_to=None, days=list(range(7)))


def scheduled_till_menu(session: Session, location_id: str, at: datetime | None = None) -> TillMenu:
    """``till_menu`` with each item's ``available_now`` also asking its category's hours."""
    menu = till_menu(session, location_id, at)
    hours = load_hours(session, location_id)
    if not hours.has_rules:
        return menu
    now = local_now(menu.location.timezone, at)
    return replace(
        menu,
        items=[
            replace(entry, available_now=False)
            if entry.available_now and not hours.is_open(entry.item.category, now)
            else entry
            for entry in menu.items
        ],
    )
