"""The upstream side of hub mode: what the cloud (or any Void POS server) gives a venue's
hub box, and how it takes back the events the hub recorded.

* ``build_bootstrap`` is the venue's reference data, everything a replica needs to stand in
  for this server for that venue. It carries staff PIN hashes and till token hashes (so the
  hub can check a manager's PIN and a till's token with no internet); that is why it is only
  ever returned to a valid hub key, and is never logged.
* ``events_after`` lets the hub catch up with orders other tills opened before the line
  dropped (the same positions ``/sync/pull`` uses).
* ``replicate`` applies a batch of the hub's events through the one ingest path every other
  write uses, so it is idempotent by event id and sorted into canonical order. It refuses
  anything claiming another venue, the way ``/sync/push`` refuses a till's foreign events.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, cast

from sqlalchemy import Table, select
from sqlalchemy.orm import Session

from ..clock import as_aware, utcnow
from ..errors import Forbidden, NotFound
from ..events import ApplyResult, apply_events
from ..models import (
    Base,
    Customer,
    Device,
    DiningTable,
    Event,
    HubKey,
    KitchenStation,
    KitchenStationCategory,
    Location,
    MenuCategorySchedule,
    MenuItem,
    MenuItemModifierGroup,
    Modifier,
    ModifierGroup,
    Org,
    Staff,
)
from ..models.catalog import ModifierModifierGroup
from ..sync import sequence_events

MAX_EVENTS = 500
VOLATILE_COLUMNS = ("created_at", "updated_at")
# Left out of the change digest: moves with every sale, and the hub learns it from events.
DIGEST_SKIP: dict[str, tuple[str, ...]] = {"device": ("last_seq",)}

# The order rows are applied on the hub (parents first) and, reversed, deleted.
TABLE_ORDER = (
    "org",
    "location",
    "device",
    "staff",
    "dining_table",
    "kitchen_station",
    "kitchen_station_category",
    "modifier_group",
    "menu_item",
    "modifier",
    "menu_item_modifier_group",
    "modifier_modifier_group",
    "menu_category_schedule",
    "customer",
)


def _jsonable(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return value


def _rows(rows: list[Any]) -> list[dict[str, Any]]:
    out = []
    for row in rows:
        table = cast(Table, row.__table__)
        out.append({c.name: _jsonable(getattr(row, c.key)) for c in table.columns})
    return out


def _digest(tables: dict[str, list[dict[str, Any]]]) -> str:
    stable: dict[str, list[dict[str, Any]]] = {}
    for name, rows in tables.items():
        skip = VOLATILE_COLUMNS + DIGEST_SKIP.get(name, ())
        stable[name] = [{k: v for k, v in r.items() if k not in skip} for r in rows]
    blob = json.dumps(stable, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _all(session: Session, model: type[Base], *where: Any, order: Any) -> list[Any]:
    return list(session.scalars(select(model).where(*where).order_by(*order)).all())


def build_bootstrap(session: Session, location_id: str, *, cursor: str | None = None) -> dict[str, Any]:
    """The venue's reference data. When ``cursor`` (a digest from an earlier call) still
    matches, only ``{"digest", "unchanged": true}`` comes back: a cheap refresh."""
    location = session.get(Location, location_id)
    if location is None:
        raise NotFound("location not found")
    org = session.get(Org, location.org_id)
    assert org is not None
    items = _all(session, MenuItem, MenuItem.location_id == location_id, order=(MenuItem.id,))
    groups = _all(session, ModifierGroup, ModifierGroup.location_id == location_id, order=(ModifierGroup.id,))
    group_ids = [g.id for g in groups]
    item_ids = [i.id for i in items]
    modifiers = (
        _all(session, Modifier, Modifier.group_id.in_(group_ids), order=(Modifier.id,)) if group_ids else []
    )
    modifier_ids = [m.id for m in modifiers]
    item_links = (
        _all(
            session,
            MenuItemModifierGroup,
            MenuItemModifierGroup.menu_item_id.in_(item_ids),
            order=(MenuItemModifierGroup.menu_item_id, MenuItemModifierGroup.modifier_group_id),
        )
        if item_ids
        else []
    )
    nested = (
        _all(
            session,
            ModifierModifierGroup,
            ModifierModifierGroup.modifier_id.in_(modifier_ids),
            order=(ModifierModifierGroup.modifier_id, ModifierModifierGroup.modifier_group_id),
        )
        if modifier_ids
        else []
    )
    tables: dict[str, list[dict[str, Any]]] = {
        "org": _rows([org]),
        "location": _rows([location]),
        "device": _rows(_all(session, Device, Device.location_id == location_id, order=(Device.id,))),
        "staff": _rows(_all(session, Staff, Staff.location_id == location_id, order=(Staff.id,))),
        "dining_table": _rows(
            _all(session, DiningTable, DiningTable.location_id == location_id, order=(DiningTable.id,))
        ),
        "kitchen_station": _rows(
            _all(
                session,
                KitchenStation,
                KitchenStation.location_id == location_id,
                order=(KitchenStation.id,),
            )
        ),
        "kitchen_station_category": _rows(
            _all(
                session,
                KitchenStationCategory,
                KitchenStationCategory.location_id == location_id,
                order=(KitchenStationCategory.id,),
            )
        ),
        "modifier_group": _rows(groups),
        "menu_item": _rows(items),
        "modifier": _rows(modifiers),
        "menu_item_modifier_group": _rows(item_links),
        "modifier_modifier_group": _rows(nested),
        "menu_category_schedule": _rows(
            _all(
                session,
                MenuCategorySchedule,
                MenuCategorySchedule.location_id == location_id,
                order=(MenuCategorySchedule.id,),
            )
        ),
        "customer": _rows(
            _all(
                session,
                Customer,
                Customer.org_id == org.id,
                (Customer.location_id.is_(None)) | (Customer.location_id == location_id),
                order=(Customer.id,),
            )
        ),
    }
    digest = _digest(tables)
    body: dict[str, Any] = {"location_id": location_id, "digest": digest, "generated_at": utcnow().isoformat()}
    if cursor is not None and cursor == digest:
        return {**body, "unchanged": True}
    return {**body, "unchanged": False, "tables": tables}


def events_after(
    session: Session, *, location_id: str, cursor: str | None, limit: int, since: date | None
) -> dict[str, Any]:
    """The venue's events after ``cursor`` (an upstream sync position), oldest first,
    optionally only those on or after the business date ``since``. Numbers newly committed
    events first, so the caller must commit afterwards."""
    after = int(cursor) if cursor and cursor.isdigit() else 0
    limit = max(1, min(limit, MAX_EVENTS))
    sequence_events(session, location_id)
    stmt = select(Event).where(Event.location_id == location_id, Event.sync_seq > after)
    if since is not None:
        stmt = stmt.where(Event.business_date >= since)
    rows = list(session.scalars(stmt.order_by(Event.sync_seq).limit(limit + 1)).all())
    has_more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = str(rows[-1].sync_seq) if rows else cursor
    return {
        "events": [
            {
                "event_id": e.event_id,
                "device_id": e.device_id,
                "seq": e.seq,
                "location_id": e.location_id,
                "business_date": e.business_date.isoformat(),
                "occurred_at": as_aware(e.occurred_at).isoformat(),
                "type": e.type,
                "payload": e.payload,
            }
            for e in rows
        ],
        "next_cursor": next_cursor,
        "has_more": has_more,
    }


def replicate(session: Session, incoming: list[dict[str, Any]], *, key: HubKey) -> list[ApplyResult]:
    """Apply a hub's batch. The hub key stands in for the till: any event for another
    venue refuses the whole batch (a bug or a forgery, not bad data). Each event's device
    must belong to the venue too; the ingest path checks that per event and rejects (not
    refuses) an unknown device or a seq already used by another event."""
    for event in incoming:
        if event["location_id"] != key.location_id:
            raise Forbidden(
                "this hub key can only replicate events for its own venue",
                code="foreign_event",
                event_id=event["event_id"],
            )
    results = apply_events(session, incoming)
    session.flush()
    return results
