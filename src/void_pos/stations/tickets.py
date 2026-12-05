"""Printing kitchen tickets, one per station.

``print_tickets`` is what the order commands call for an ORDER, ADDED, REPRINT, CANCEL or
VOID ticket. At a location with no stations it prints on the one configured kitchen
printer exactly as before. With stations it splits the lines by station and sends each
station's printer its own ticket, headed with the station's name; a station with no
printer is screen-only and gets nothing on paper.

One printer being down doesn't stop the others. If any station got its part (on paper, or
it is screen-only) the command goes ahead and the stations that didn't print are named, so
staff can tell them. Only when every station that should have printed couldn't does it
fail like a single printer does: nothing is recorded and the till can try again.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..clock import local_date
from ..models import KitchenStation, Order, OrderLine
from ..printing import (
    KitchenTicket,
    NetworkPrinter,
    Printer,
    PrinterUnavailable,
    Rasterizer,
    TicketLine,
    build_kitchen_ticket,
    encode_ticket,
    print_order,
)
from .routing import load_routing
from .service import DEFAULT_PORT

logger = logging.getLogger(__name__)

TEST_LINES = ("Print test", "மசாலா தோசை")  # Masala Dosa in Tamil: checks the font path

# What a send prints as when the station has nothing of the order yet, or already has some.
_FIRST, _MORE = "ORDER", "ADDED"


class StationPrinterUnavailable(PrinterUnavailable):
    """A station's printer can't be reached. Its own code, so a till shows the message
    naming the station rather than its generic kitchen-printer one."""

    code = "station_printer_unavailable"


@dataclass(frozen=True)
class Prints:
    """What came out on paper for one command."""

    printed: bool = False  # at least one ticket printed
    ticket_bytes: int = 0
    unprinted: tuple[str, ...] = ()  # stations whose printer couldn't be reached


def connect(station: KitchenStation) -> Printer | None:
    """The station's printer, or None when it is screen-only. The one place a station's
    address becomes a socket, so tests swap it for a fake."""
    if not station.printer_host:
        return None
    return NetworkPrinter(station.printer_host, station.printer_port or DEFAULT_PORT)


def _names(stations: list[KitchenStation]) -> str:
    names = [s.name for s in stations]
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def print_tickets(
    session: Session,
    order: Order,
    printer: Printer | None,
    rasterizer: Rasterizer | None = None,
    *,
    line_ids: list[str] | None = None,
    heading: str = "ORDER",
    void_reason: str | None = None,
) -> Prints:
    """Print the order's kitchen ticket(s): the lines in ``line_ids``, or every line still
    on the order. ``printer`` is the one configured kitchen printer, used only when the
    location has no stations."""
    routing = load_routing(session, order.location_id)
    if routing is None:
        if printer is None:
            return Prints()
        data = print_order(
            session,
            order.id,
            printer,
            rasterizer,
            void_reason=void_reason,
            line_ids=line_ids,
            heading=heading,
        )
        return Prints(printed=True, ticket_bytes=len(data))

    lines = list(
        session.scalars(
            select(OrderLine).where(OrderLine.order_id == order.id).order_by(OrderLine.id)
        )
    )
    by_id = {line.id: line for line in lines}
    on_order = [line for line in lines if line.removed_at is None]
    if line_ids is not None:
        wanted = set(line_ids)
        chosen = [line for line in lines if line.id in wanted]
    else:
        chosen = on_order
    # A station that already has part of the order gets "ADDED"; one seeing it for the
    # first time gets "ORDER", whatever the other stations have had.
    has_some = {
        station.id
        for station, theirs in routing.split(on_order, by_id)
        if any(line.sent_at is not None for line in theirs)
    }

    printed = 0
    size = 0
    on_screen = False
    down: list[KitchenStation] = []
    for station, theirs in routing.split(chosen, by_id):
        target = connect(station)
        if target is None:
            on_screen = True
            continue
        title = heading
        if void_reason is None and heading in (_FIRST, _MORE):
            title = _MORE if station.id in has_some else _FIRST
        ticket = build_kitchen_ticket(order, theirs, void_reason=void_reason, heading=title)
        ticket.station = station.name
        data = encode_ticket(ticket, rasterizer=rasterizer)
        try:
            target.send(data)
        except PrinterUnavailable:
            logger.warning(
                "kitchen station %s (%s) didn't print order %s", station.name, station.id, order.id
            )
            down.append(station)
            continue
        printed += 1
        size += len(data)
    if down and not printed and not on_screen:
        one = len(down) == 1
        raise StationPrinterUnavailable(
            f"The {_names(down)} printer{'' if one else 's'} {'is' if one else 'are'}n't "
            "answering. Check the printer is on and connected, then try again.",
            stations=[s.name for s in down],
        )
    return Prints(printed=printed > 0, ticket_bytes=size, unprinted=tuple(s.name for s in down))


def test_ticket(station_name: str | None = None) -> KitchenTicket:
    """A short ticket with a Tamil line, to check a printer and its font."""
    return KitchenTicket(
        order_number=0,
        channel="test",
        fulfillment="print test",
        business_date=local_date("Australia/Brisbane"),
        lines=[TicketLine(text=text, quantity=1, is_modifier=False) for text in TEST_LINES],
        station=station_name,
    )


def print_test_page(station: KitchenStation, rasterizer: Rasterizer | None = None) -> int:
    """Send a test ticket to the station's printer; returns its size in bytes."""
    target = connect(station)
    if target is None:
        raise StationPrinterUnavailable(
            f"{station.name} has no printer address, so it is screen-only. "
            "Give it a printer address first.",
            code="no_printer",
        )
    data = encode_ticket(test_ticket(station.name), rasterizer=rasterizer)
    try:
        target.send(data)
    except PrinterUnavailable as exc:
        raise StationPrinterUnavailable(
            f"The {station.name} printer at {station.printer_host}:"
            f"{station.printer_port or DEFAULT_PORT} isn't answering. Check it's on and "
            "connected, and that the address is right.",
            stations=[station.name],
        ) from exc
    return len(data)
