"""The hub side of hub mode: mirror the upstream's reference data for the venue, and fold
in the events other tills recorded there.

The reference data is a mirror: rows the upstream no longer has are removed here too (an
order line that pointed at a removed dish keeps its own snapshot of what was sold, exactly as
on the upstream). Two things are not a plain copy:

* **A till's sign-in.** A till paired upstream keeps working here with the token it has (the
  hub is sent the token's hash). A till paired *on the hub* (the pairing screen is where a
  till is told the hub's address) keeps that sign-in through later refreshes, until the
  upstream revokes the till or pairs it again later.
* **A till's counters.** Its last event number and next order number only ever move forward,
  so a refresh in the middle of a busy service never hands a till a number it has used.
"""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from sqlalchemy import Date, DateTime, Numeric, Table, Time, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..clock import as_aware
from ..events import ingest_event
from ..menu.history import remove_item_row, remove_modifier_row
from ..models import (
    Base,
    Customer,
    Device,
    DiningTable,
    HubDeviceCounter,
    HubUpstreamEvent,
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
from .upstream import OMITTED_COLUMNS, TABLE_ORDER

MODELS: dict[str, type[Base]] = {
    "org": Org,
    "location": Location,
    "device": Device,
    "staff": Staff,
    "dining_table": DiningTable,
    "kitchen_station": KitchenStation,
    "kitchen_station_category": KitchenStationCategory,
    "modifier_group": ModifierGroup,
    "menu_item": MenuItem,
    "modifier": Modifier,
    "menu_item_modifier_group": MenuItemModifierGroup,
    "modifier_modifier_group": ModifierModifierGroup,
    "menu_category_schedule": MenuCategorySchedule,
    "customer": Customer,
}
# Tables where a row the upstream dropped is dropped here too (links and menu structure).
# Devices, staff and customers are never deleted on the hub: orders and events refer to them.
MIRRORED_DELETES = (
    "menu_item_modifier_group",
    "modifier_modifier_group",
    "modifier",
    "modifier_group",
    "menu_item",
    "dining_table",
    "menu_category_schedule",
    "kitchen_station_category",
    "kitchen_station",
)
# Rows with a unique (location, category): the ones the upstream dropped go first, so a
# category that moved to another row there does not collide with its old row here.
DROP_BEFORE_UPSERT = ("menu_category_schedule", "kitchen_station_category")
TIMESTAMPS = ("created_at", "updated_at")
SIGN_IN = ("token_hash", "paired_at")


def _coerce(column_type: Any, value: Any) -> Any:
    if value is None:
        return None
    if isinstance(column_type, DateTime) and isinstance(value, str):
        return as_aware(datetime.fromisoformat(value))
    if isinstance(column_type, Time) and isinstance(value, str):
        return time.fromisoformat(value)
    if isinstance(column_type, Date) and not isinstance(column_type, DateTime) and isinstance(value, str):
        return date.fromisoformat(value)
    if isinstance(column_type, Numeric) and not isinstance(value, Decimal):
        return Decimal(str(value))
    return value


def _same(old: Any, new: Any) -> bool:
    if isinstance(old, datetime) and isinstance(new, datetime):
        return as_aware(old) == as_aware(new)  # SQLite hands stored times back without a zone
    return bool(old == new)


def _pk(table: Table, row: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(row[c.name] for c in table.primary_key.columns)


def _keeps_own_sign_in(existing: Device, values: dict[str, Any]) -> bool:
    """A till paired on this hub more recently than upstream keeps the token it got here,
    unless the upstream has revoked the till."""
    if values.get("revoked_at") is not None or existing.paired_at is None:
        return False
    theirs = values.get("paired_at")
    return theirs is None or as_aware(existing.paired_at) > theirs


def _upsert(session: Session, name: str, rows: list[dict[str, Any]]) -> int:
    model = MODELS[name]
    table: Table = model.__table__  # type: ignore[assignment]
    # Never taken from the upstream, even if an older one sends them: a pairing code issued
    # here stays valid, and last_seq only moves through apply_counters.
    skip = TIMESTAMPS + OMITTED_COLUMNS.get(name, ())
    key = list(table.primary_key.columns)
    if len(key) == 1:  # load what is already here in a few queries, not one per row
        ids = [raw[key[0].name] for raw in rows]
        for start in range(0, len(ids), 500):
            session.scalars(select(model).where(key[0].in_(ids[start : start + 500]))).all()
    touched = 0
    for raw in rows:
        values = {
            c.name: _coerce(c.type, raw[c.name])
            for c in table.columns
            if c.name in raw and c.name not in skip
        }
        existing = session.get(model, _pk(table, values))
        if existing is None:
            session.add(model(**values))
            touched += 1
            continue
        if isinstance(existing, Device) and _keeps_own_sign_in(existing, values):
            values = {k: v for k, v in values.items() if k not in SIGN_IN}
        changed = False
        for col, value in values.items():
            if not _same(getattr(existing, col), value):
                setattr(existing, col, value)
                changed = True
        touched += changed
    session.flush()
    return touched


def _remove(session: Session, row: Any) -> None:
    """Delete one mirrored row the way the upstream's own delete does: an order line that
    points at a dish or a modifier lets go of it first (its snapshot stays)."""
    if isinstance(row, MenuItem):
        remove_item_row(session, row)
    elif isinstance(row, Modifier):
        remove_modifier_row(session, row)
    else:
        session.delete(row)
        session.flush()


def _drop_missing(session: Session, name: str, rows: list[dict[str, Any]], scope: Any) -> int:
    """Remove this location's rows the upstream no longer lists. A row something here still
    points at (a foreign key refuses the delete) is left for the next refresh."""
    model = MODELS[name]
    table: Table = model.__table__  # type: ignore[assignment]
    keep = {_pk(table, r) for r in rows}
    removed = 0
    for row in session.scalars(select(model).where(scope)).all():
        key = tuple(getattr(row, c.key) for c in table.primary_key.columns)
        if key in keep:
            continue
        try:
            with session.begin_nested():
                _remove(session, row)
            removed += 1
        except IntegrityError:
            session.expire_all()
    return removed


def apply_bootstrap(session: Session, payload: dict[str, Any]) -> dict[str, int]:
    """Make the hub's reference data match ``payload["tables"]``. Returns rows changed per
    table (including removals). A table the payload does not carry at all (an older upstream)
    is left alone rather than emptied."""
    tables: dict[str, list[dict[str, Any]]] = payload["tables"]
    location_id: str = payload["location_id"]
    changed: dict[str, int] = {}
    scopes = _scopes(location_id)
    early: dict[str, int] = {}
    for name in DROP_BEFORE_UPSERT:
        if name in tables:
            early[name] = _drop_missing(session, name, tables[name], scopes[name])
    for name in TABLE_ORDER:
        changed[name] = _upsert(session, name, tables.get(name, [])) + early.get(name, 0)
    if session.get(SyncCounter, location_id) is None:
        session.add(SyncCounter(location_id=location_id, last_seq=0))
        session.flush()

    for name in MIRRORED_DELETES:
        if name in tables and name not in DROP_BEFORE_UPSERT:
            changed[name] += _drop_missing(session, name, tables[name], scopes[name])
    return changed


def _scopes(location_id: str) -> dict[str, Any]:
    group_ids = select(ModifierGroup.id).where(ModifierGroup.location_id == location_id)
    item_ids = select(MenuItem.id).where(MenuItem.location_id == location_id)
    modifier_ids = select(Modifier.id).where(Modifier.group_id.in_(group_ids))
    scopes: dict[str, Any] = {
        "menu_item_modifier_group": MenuItemModifierGroup.menu_item_id.in_(item_ids),
        "modifier_modifier_group": ModifierModifierGroup.modifier_id.in_(modifier_ids),
        "modifier": Modifier.group_id.in_(group_ids),
        "modifier_group": ModifierGroup.location_id == location_id,
        "menu_item": MenuItem.location_id == location_id,
        "dining_table": DiningTable.location_id == location_id,
        "menu_category_schedule": MenuCategorySchedule.location_id == location_id,
        "kitchen_station": KitchenStation.location_id == location_id,
        "kitchen_station_category": KitchenStationCategory.location_id == location_id,
    }
    return scopes


def apply_counters(session: Session, counters: list[dict[str, Any]]) -> None:
    """Take each till's numbering from the upstream, forwards only: the last event number it
    used and the next order number it may use. The hub holds only recent orders, so these are
    what stop it handing a till (at pairing, or when the till asks where it is up to) a number
    the upstream already has."""
    for counter in counters:
        device = session.get(Device, counter["device_id"])
        if device is None:
            continue
        # The same conditional UPDATE a sale uses, so the two can never undo each other.
        session.execute(
            update(Device)
            .where(Device.id == device.id, Device.last_seq < counter["last_seq"])
            .values(last_seq=counter["last_seq"])
            .execution_options(synchronize_session=False)
        )
        session.expire(device, ["last_seq"])
        row = session.get(HubDeviceCounter, device.id)
        if row is None:
            session.add(
                HubDeviceCounter(device_id=device.id, next_order_number=counter["next_order_number"])
            )
        elif counter["next_order_number"] > row.next_order_number:
            row.next_order_number = counter["next_order_number"]
    session.flush()


def apply_upstream_events(session: Session, events: list[dict[str, Any]]) -> dict[str, int]:
    """Fold events other tills recorded at the upstream into this hub, through the same
    ingest path as any till's write, and remember they came from upstream so they are not
    sent back."""
    counts = {"applied": 0, "duplicate": 0, "other": 0}
    for event in events:
        known = session.get(HubUpstreamEvent, event["event_id"])
        result = ingest_event(session, event)
        if result.status in ("applied", "conflict", "ignored", "duplicate") and known is None:
            session.add(HubUpstreamEvent(event_id=event["event_id"]))
        counts[result.status if result.status in counts else "other"] += 1
    session.flush()
    return counts
