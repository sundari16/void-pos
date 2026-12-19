"""Which station an order line belongs to.

A line goes where its item's category goes: the category snapshot taken when the item was
sold (never the live menu), matched against the venue's category assignments, with the
default station for anything unassigned. A modifier follows its item, however deep it
sits: the walk goes up ``parent_line_id`` to the root line.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import KitchenStation, KitchenStationCategory, OrderLine
from .service import category_key, stations_at


def root_line(line: OrderLine, by_id: Mapping[str, OrderLine]) -> OrderLine:
    """The item a line hangs off: itself for an item, else the top of its parent chain. A
    parent that isn't there (or a loop in bad data) stops the walk where it is."""
    seen = {line.id}
    while line.parent_line_id is not None:
        parent = by_id.get(line.parent_line_id)
        if parent is None or parent.id in seen:
            break
        seen.add(parent.id)
        line = parent
    return line


@dataclass(frozen=True)
class Routing:
    """A location's stations (the default first) and its category assignments."""

    stations: tuple[KitchenStation, ...]
    default: KitchenStation
    by_category: Mapping[str, str]  # category key -> station id

    def station_id(self, line: OrderLine, by_id: Mapping[str, OrderLine]) -> str:
        category = root_line(line, by_id).category_snapshot
        return self.by_category.get(category_key(category), self.default.id)

    def split(
        self, lines: Iterable[OrderLine], by_id: Mapping[str, OrderLine]
    ) -> list[tuple[KitchenStation, list[OrderLine]]]:
        """``lines`` station by station, in station order, each keeping its line order.
        Stations with none of the lines are left out."""
        groups: dict[str, list[OrderLine]] = {}
        for line in lines:
            groups.setdefault(self.station_id(line, by_id), []).append(line)
        return [(s, groups[s.id]) for s in self.stations if s.id in groups]


def load_routing(session: Session, location_id: str) -> Routing | None:
    """The location's routing, or None when it has no stations (one kitchen printer)."""
    stations = stations_at(session, location_id)
    if not stations:
        return None
    default = next((s for s in stations if s.is_default), stations[0])
    known = {s.id for s in stations}
    by_category = {
        category_key(row.category): row.station_id
        for row in session.scalars(
            select(KitchenStationCategory)
            .where(KitchenStationCategory.location_id == location_id)
            .order_by(KitchenStationCategory.id)
        )
        if row.station_id in known
    }
    return Routing(tuple(stations), default, by_category)
