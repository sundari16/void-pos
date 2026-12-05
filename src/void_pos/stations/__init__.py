"""Kitchen stations: more than one kitchen printer, with each menu category routed to a
station. Off until a venue adds its first station; until then everything prints on the one
kitchen printer from the server's settings. The kitchen screen's per-station view is in
``stations.screen``."""

from __future__ import annotations

from .routing import Routing, load_routing, root_line
from .service import (
    DEFAULT_PORT,
    CategoryStation,
    category_key,
    create_station,
    delete_station,
    get_station,
    list_stations,
    set_category_station,
    station_at,
    station_categories,
    update_station,
)
from .tickets import (
    Prints,
    StationPrinterUnavailable,
    print_test_page,
    print_tickets,
    test_ticket,
)

__all__ = [
    "DEFAULT_PORT",
    "CategoryStation",
    "Prints",
    "Routing",
    "StationPrinterUnavailable",
    "category_key",
    "create_station",
    "delete_station",
    "get_station",
    "list_stations",
    "load_routing",
    "print_test_page",
    "print_tickets",
    "root_line",
    "set_category_station",
    "station_at",
    "station_categories",
    "test_ticket",
    "update_station",
]
