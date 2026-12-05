"""The hub side of hub mode: mirror the upstream's reference data for the venue, and fold
in the events other tills recorded there.

The reference data is a mirror: rows the upstream no longer has are removed here too, unless
an order the hub took still points at them (then they stay, and the next refresh retries).
A till's ``last_seq`` only ever moves forward, so a refresh in the middle of a busy service
never hands a till a sequence number it has already used on the hub.
"""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from sqlalchemy import Date, DateTime, Numeric, Table, Time, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..clock import as_aware
from ..events import ingest_event
from ..models import (
    Base,
    Customer,
    Device,
    DiningTable,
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
from .upstream import TABLE_ORDER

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
KEEP_LOCAL_MAX = {"device": ("last_seq",)}
TIMESTAMPS = ("created_at", "updated_at")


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


def _pk(table: Table, row: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(row[c.name] for c in table.primary_key.columns)


def _upsert(session: Session, name: str, rows: list[dict[str, Any]]) -> int:
    model = MODELS[name]
    table: Table = model.__table__  # type: ignore[assignment]
    keep_max = KEEP_LOCAL_MAX.get(name, ())
    touched = 0
    for raw in rows:
        values = {
            c.name: _coerce(c.type, raw[c.name])
            for c in table.columns
            if c.name in raw and c.name not in TIMESTAMPS
        }
        existing = session.get(model, _pk(table, values))
        if existing is None:
            session.add(model(**values))
            touched += 1
            continue
        for col, value in values.items():
            if col in keep_max:
                value = max(value or 0, getattr(existing, col) or 0)
            if getattr(existing, col) != value:
                setattr(existing, col, value)
                touched += 1
    session.flush()
    return touched


def _drop_missing(session: Session, name: str, rows: list[dict[str, Any]], scope: Any) -> int:
    """Remove this location's rows the upstream no longer lists. A row an order still points
    at (a foreign key refuses the delete) is left for the next refresh."""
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
                session.delete(row)
                session.flush()
            removed += 1
        except IntegrityError:
            session.expire_all()
    return removed


def apply_bootstrap(session: Session, payload: dict[str, Any]) -> dict[str, int]:
    """Make the hub's reference data match ``payload["tables"]``. Returns rows changed per
    table (including removals)."""
    tables: dict[str, list[dict[str, Any]]] = payload["tables"]
    location_id: str = payload["location_id"]
    changed: dict[str, int] = {}
    scopes = _scopes(location_id)
    early: dict[str, int] = {}
    for name in DROP_BEFORE_UPSERT:
        early[name] = _drop_missing(session, name, tables.get(name, []), scopes[name])
    for name in TABLE_ORDER:
        changed[name] = _upsert(session, name, tables.get(name, [])) + early.get(name, 0)
    if session.get(SyncCounter, location_id) is None:
        session.add(SyncCounter(location_id=location_id, last_seq=0))
        session.flush()

    for name in MIRRORED_DELETES:
        if name not in DROP_BEFORE_UPSERT:
            changed[name] += _drop_missing(session, name, tables.get(name, []), scopes[name])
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

