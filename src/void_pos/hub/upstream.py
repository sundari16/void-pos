"""The upstream side of hub mode: what the cloud (or any Void POS server) gives a venue's
hub box, and how it takes back the events the hub recorded.

* ``build_bootstrap`` is the venue's reference data, everything a replica needs to stand in
  for this server for that venue, and nothing from any other venue. It carries staff PIN
  hashes and till token hashes (so the hub can check a manager's PIN and a till's token with
  no internet), never a PIN, a token or a pairing code; that is why it is only ever returned
  to a valid hub key, and is never logged.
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
from ..devices import next_order_number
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
    SyncCounter,
)
from ..models.catalog import ModifierModifierGroup
from ..sync import sequence_events

MAX_EVENTS = 500
VOLATILE_COLUMNS = ("created_at", "updated_at")
# Columns a hub is not sent. Pairing codes: a hub pairs a till with a code issued on the hub
# itself, so the upstream's short one-time codes never leave it. ``last_seq`` moves with every
# sale, so it travels in ``counters`` (sent on every call) instead of changing the digest.
OMITTED_COLUMNS: dict[str, tuple[str, ...]] = {
    "device": ("pairing_code_hash", "pairing_expires_at", "last_seq"),
}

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
        omit = OMITTED_COLUMNS.get(table.name, ())
        out.append(
            {c.name: _jsonable(getattr(row, c.key)) for c in table.columns if c.name not in omit}
        )
    return out


def _digest(tables: dict[str, list[dict[str, Any]]]) -> str:
    stable = {
        name: [{k: v for k, v in r.items() if k not in VOLATILE_COLUMNS} for r in rows]
        for name, rows in tables.items()
    }
    blob = json.dumps(stable, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _all(session: Session, model: type[Base], *where: Any, order: Any) -> list[Any]:
    return list(session.scalars(select(model).where(*where).order_by(*order)).all())


def build_bootstrap(session: Session, location_id: str, *, cursor: str | None = None) -> dict[str, Any]:
    """The venue's reference data. When ``cursor`` (a digest from an earlier call) still
    matches, ``tables`` is left out and ``unchanged`` is true: a cheap refresh. ``counters``
    (where each till's event and order numbering has got to) comes back either way."""
    location = session.get(Location, location_id)
    if location is None:
        raise NotFound("location not found")
    org = session.get(Org, location.org_id)
    assert org is not None
    devices = _all(session, Device, Device.location_id == location_id, order=(Device.id,))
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
        "device": _rows(devices),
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
    body: dict[str, Any] = {
        "location_id": location_id,
        "digest": digest,
        "generated_at": utcnow().isoformat(),
        "counters": [
            {
                "device_id": d.id,
                "last_seq": d.last_seq,
                "next_order_number": next_order_number(session, d),
            }
            for d in devices
        ],
    }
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
    if not has_more:
        # Nothing more for now: hand back the newest position there is, so the next call
        # starts there instead of walking past every older event that ``since`` leaves out.
        counter = session.get(SyncCounter, location_id)
        if counter is not None and counter.last_seq > after:
            next_cursor = str(counter.last_seq)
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
    """Apply a hub's batch. The hub key stands in for the till, with the guarantees
    ``/sync/push`` gives: an event for another venue, or from a till registered at another
    venue, refuses the whole batch (a bug or a forgery, not bad data). Everything else goes
    through the ingest path, which applies the batch in canonical order, skips an event id it
    already has, and rejects (without failing the rest) an unknown till, a seq the till has
    already used for another event, an order number out of the till's range, and so on."""
    devices: dict[str, Device | None] = {}
    for event in incoming:
        device_id = event["device_id"]
        if device_id not in devices:
            devices[device_id] = session.get(Device, device_id)
        device = devices[device_id]
        if event["location_id"] != key.location_id or (
            device is not None and device.location_id != key.location_id
        ):
            raise Forbidden(
                "this hub key can only replicate events for its own venue",
                code="foreign_event",
                event_id=event["event_id"],
            )
    results = apply_events(session, incoming)
    session.flush()
    return results
