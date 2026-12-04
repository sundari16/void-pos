"""A venue's tables. A table is a label ("12") in an optional area ("Patio"); an order sits
at a table by carrying that label, which is what a till has always typed in. The table's
id is only for its QR code, so customers can order from the table."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..errors import Conflict, InvalidRequest, NotFound
from ..events.types import UNSETTLED
from ..models import DiningTable, Location, Order

_DIGITS = re.compile(r"(\d+)")


def _key(label: str) -> str:
    """How labels are matched: a till typing " patio 3" finds the table "Patio 3"."""
    return " ".join(label.split()).casefold()


def _natural(text: str) -> list[tuple[int, int, str]]:
    """Sort "2" before "10", and "Patio 2" before "Patio 10"."""
    return [
        (0, int(part), "") if part.isdigit() else (1, 0, part.casefold())
        for part in _DIGITS.split(text)
        if part
    ]


def _order(table: DiningTable) -> tuple[Any, ...]:
    return (table.area is None, _natural(table.area or ""), _natural(table.label), table.id)


def list_tables(session: Session, location_id: str) -> list[DiningTable]:
    """The location's tables, area by area (tables with no area last), in label order."""
    if session.get(Location, location_id) is None:
        raise NotFound("location not found")
    tables = session.scalars(select(DiningTable).where(DiningTable.location_id == location_id))
    return sorted(tables, key=_order)


def get_table(session: Session, table_id: str) -> DiningTable:
    table = session.get(DiningTable, table_id)
    if table is None:
        raise NotFound("table not found")
    return table


def table_at(session: Session, location_id: str, table_id: str) -> DiningTable:
    """The table a QR code names. A removed table, or another venue's, is not found."""
    table = session.get(DiningTable, table_id)
    if table is None or table.location_id != location_id:
        raise NotFound("this table's code is no longer in use", code="table_not_found")
    return table


def _clean(label: str, area: str | None) -> tuple[str, str | None]:
    label = " ".join(label.split())
    if not label:
        raise InvalidRequest("a table needs a name or number", code="invalid_request")
    area = " ".join(area.split()) if area else ""
    return label, area or None


def _check_free(
    session: Session, location_id: str, label: str, *, other_than: str | None
) -> None:
    for table in session.scalars(
        select(DiningTable).where(DiningTable.location_id == location_id)
    ):
        if table.id != other_than and _key(table.label) == _key(label):
            raise Conflict(f"there is already a table {table.label}", code="table_exists")


def create_table(
    session: Session,
    *,
    location_id: str,
    label: str,
    area: str | None = None,
    seats: int | None = None,
) -> DiningTable:
    if session.get(Location, location_id) is None:
        raise NotFound("location not found")
    label, area = _clean(label, area)
    _check_free(session, location_id, label, other_than=None)
    table = DiningTable(location_id=location_id, label=label, area=area, seats=seats)
    session.add(table)
    session.flush()
    return table


def update_table(session: Session, table_id: str, fields: dict[str, Any]) -> DiningTable:
    """Change a table's label, area or seats; only the fields given. Orders already open at
    the table keep the label they were placed with."""
    table = get_table(session, table_id)
    label, area = _clean(fields.get("label", table.label), fields.get("area", table.area))
    _check_free(session, table.location_id, label, other_than=table.id)
    table.label, table.area = label, area
    if "seats" in fields:
        table.seats = fields["seats"]
    session.flush()
    return table


def delete_table(session: Session, table_id: str) -> None:
    """Remove a table. Its QR code stops working; its past orders keep their label."""
    session.delete(get_table(session, table_id))
    session.flush()


@dataclass(frozen=True)
class TableStatus:
    table: DiningTable
    orders: list[Order]  # unsettled orders at this table, the oldest first


def floor(session: Session, location_id: str) -> list[TableStatus]:
    """Every table with the unsettled orders sitting at it, matched on the label."""
    tables = list_tables(session, location_id)
    open_orders = session.scalars(
        select(Order)
        .where(
            Order.location_id == location_id,
            Order.state.in_(UNSETTLED),
            Order.table_label.is_not(None),
        )
        .order_by(Order.id)
    )
    seated: dict[str, list[Order]] = {}
    for order in open_orders:
        seated.setdefault(_key(order.table_label or ""), []).append(order)
    return [TableStatus(table, seated.get(_key(table.label), [])) for table in tables]
