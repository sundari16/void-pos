"""Setting up a venue's kitchen stations: add, change and remove them, and say which
station each menu category goes to.

The rules that keep routing predictable: station names are unique at a location; as long
as a location has any station, exactly one is the default (the first one added starts as
it); and a category has at most one station. Removing a station sends its categories back
to the default.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..errors import Conflict, InvalidRequest, NotFound
from ..models import KitchenStation, KitchenStationCategory, Location, MenuItem

DEFAULT_PORT = 9100  # raw ESC/POS over TCP, what network kitchen printers listen on

_HOST = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,253}[A-Za-z0-9])?$")
_HOST_AND_PORT = re.compile(r"^(?P<host>[^:]+):(?P<port>\d{1,5})$")


def category_key(category: str | None) -> str:
    """How categories are matched: "Mains", " mains" and "MAINS" are one category."""
    return " ".join((category or "").split()).casefold()


def _order(station: KitchenStation) -> tuple[Any, ...]:
    return (not station.is_default, station.name.casefold(), station.id)


def list_stations(session: Session, location_id: str) -> list[KitchenStation]:
    """The location's stations: the default first, then by name."""
    if session.get(Location, location_id) is None:
        raise NotFound("location not found")
    return stations_at(session, location_id)


def stations_at(session: Session, location_id: str) -> list[KitchenStation]:
    stations = session.scalars(
        select(KitchenStation).where(KitchenStation.location_id == location_id)
    )
    return sorted(stations, key=_order)


def get_station(session: Session, station_id: str) -> KitchenStation:
    station = session.get(KitchenStation, station_id)
    if station is None:
        raise NotFound("kitchen station not found")
    return station


def station_at(session: Session, location_id: str, station_id: str) -> KitchenStation:
    """The station, if it is this location's (another venue's is not found)."""
    station = session.get(KitchenStation, station_id)
    if station is None or station.location_id != location_id:
        raise NotFound("kitchen station not found")
    return station


def _clean_name(name: str) -> str:
    name = " ".join(name.split())
    if not name:
        raise InvalidRequest("a station needs a name, like Grill or Bar", code="invalid_request")
    if len(name) > 60:
        raise InvalidRequest("keep the station's name under 60 characters", code="invalid_request")
    return name


def clean_printer(host: str | None, port: int | None) -> tuple[str | None, int | None]:
    """The printer address as stored. A blank address means no printer (screen-only), and
    "192.168.1.50:9100" typed into the address is split into its two parts."""
    host = (host or "").strip()
    if not host:
        return None, None
    both = _HOST_AND_PORT.match(host)
    if both is not None:
        host = both["host"].strip()
        port = port if port is not None else int(both["port"])
    if not _HOST.match(host):
        raise InvalidRequest(
            "type just the printer's address, like 192.168.1.50",
            code="invalid_printer_address",
        )
    if port is not None and not 1 <= port <= 65535:
        raise InvalidRequest("a printer port is between 1 and 65535", code="invalid_printer_address")
    return host, port


def _check_name_free(
    session: Session, location_id: str, name: str, *, other_than: str | None
) -> None:
    for station in stations_at(session, location_id):
        if station.id != other_than and category_key(station.name) == category_key(name):
            raise Conflict(
                f"there is already a station called {station.name}", code="station_exists"
            )


def _make_default(session: Session, station: KitchenStation) -> None:
    for other in stations_at(session, station.location_id):
        other.is_default = other.id == station.id
    station.is_default = True


def create_station(
    session: Session,
    *,
    location_id: str,
    name: str,
    printer_host: str | None = None,
    printer_port: int | None = None,
    is_default: bool = False,
) -> KitchenStation:
    """Add a station. The first one at a location is its default, whatever was asked."""
    if session.get(Location, location_id) is None:
        raise NotFound("location not found")
    name = _clean_name(name)
    _check_name_free(session, location_id, name, other_than=None)
    host, port = clean_printer(printer_host, printer_port)
    first = not stations_at(session, location_id)
    station = KitchenStation(
        location_id=location_id, name=name, printer_host=host, printer_port=port, is_default=False
    )
    session.add(station)
    session.flush()
    if first or is_default:
        _make_default(session, station)
        session.flush()
    return station


def update_station(session: Session, station_id: str, fields: dict[str, Any]) -> KitchenStation:
    """Change a station's name, printer or default flag; only the fields given. Making a
    station the default takes it from the one that was; the default can't simply be
    switched off, because unassigned categories need somewhere to go."""
    station = get_station(session, station_id)
    if fields.get("name") is not None:
        name = _clean_name(fields["name"])
        _check_name_free(session, station.location_id, name, other_than=station.id)
        station.name = name
    if "printer_host" in fields or "printer_port" in fields:
        host = fields.get("printer_host", station.printer_host)
        port = fields.get("printer_port", station.printer_port)
        station.printer_host, station.printer_port = clean_printer(host, port)
    wanted = fields.get("is_default")
    if wanted is True:
        _make_default(session, station)
    elif wanted is False and station.is_default:
        raise InvalidRequest(
            "one station has to be the default; make another station the default instead",
            code="default_station_required",
        )
    session.flush()
    return station


def delete_station(session: Session, station_id: str) -> None:
    """Remove a station; its categories go back to the default station. The default can
    only go last: removing it returns the venue to its one kitchen printer."""
    station = get_station(session, station_id)
    others = [s for s in stations_at(session, station.location_id) if s.id != station.id]
    if station.is_default and others:
        raise Conflict(
            f"{station.name} is the default station; make another station the default first",
            code="default_station_required",
        )
    for row in session.scalars(
        select(KitchenStationCategory).where(KitchenStationCategory.station_id == station.id)
    ):
        session.delete(row)
    session.flush()
    session.delete(station)
    session.flush()


@dataclass(frozen=True)
class CategoryStation:
    category: str
    station_id: str | None  # None: it goes to the default station
    on_menu: bool  # False: assigned once, but no dish on the menu has this category now


def station_categories(session: Session, location_id: str) -> list[CategoryStation]:
    """Every category on the location's menu with the station it goes to, A to Z, plus any
    category that still has a station but has left the menu."""
    names: dict[str, str] = {}
    for category in session.scalars(
        select(MenuItem.category)
        .where(
            MenuItem.location_id == location_id,
            MenuItem.deleted_at.is_(None),
            MenuItem.category.is_not(None),
        )
        .distinct()
        .order_by(MenuItem.category)
    ):
        key = category_key(category)
        if key:
            names.setdefault(key, " ".join((category or "").split()))
    assigned: dict[str, KitchenStationCategory] = {}
    for row in session.scalars(
        select(KitchenStationCategory)
        .where(KitchenStationCategory.location_id == location_id)
        .order_by(KitchenStationCategory.id)
    ):
        assigned[category_key(row.category)] = row
    listed = [
        CategoryStation(name, assigned[key].station_id if key in assigned else None, True)
        for key, name in names.items()
    ]
    listed += [
        CategoryStation(row.category, row.station_id, False)
        for key, row in assigned.items()
        if key not in names
    ]
    return sorted(listed, key=lambda c: (category_key(c.category), c.category))


def set_category_station(
    session: Session, location_id: str, category: str, station_id: str | None
) -> None:
    """Send a category to a station, or (``station_id`` None) back to the default."""
    if session.get(Location, location_id) is None:
        raise NotFound("location not found")
    category = " ".join(category.split())
    if not category:
        raise InvalidRequest("say which category", code="invalid_request")
    if station_id is not None:
        station_at(session, location_id, station_id)
    key = category_key(category)
    for row in session.scalars(
        select(KitchenStationCategory).where(KitchenStationCategory.location_id == location_id)
    ):
        if category_key(row.category) == key:
            session.delete(row)
    session.flush()
    if station_id is not None:
        session.add(
            KitchenStationCategory(
                location_id=location_id, station_id=station_id, category=category[:120]
            )
        )
        session.flush()
