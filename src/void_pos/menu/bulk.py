"""Bulk menu edits: one request applies a whole batch of changes, all or nothing.

A batch is a list of operations, each naming the items it applies to. Operations run in
order against a working copy of every item they touch, so "add 5%" followed by "round
to a set price" behaves the way it reads. ``plan_bulk`` only works out the result (the
before/after preview); ``apply_bulk`` then writes it through the same ``update_item`` and
``delete_item`` that single edits use, so each item's change is its own entry in the menu
change history and can be undone the same way. The caller commits, or nothing is saved.

Operations (``op``) and their fields:

- ``move``: ``category`` (blank clears it)
- ``price_amount``: ``cents`` added to (or, if negative, taken off) the price
- ``price_percent``: ``percent`` added to (or taken off) the price, rounded to the cent
- ``set_price``: ``cents``
- ``set_tax_rate``: ``tax_rate`` as a fraction, 0.10 for 10% GST
- ``set_available``: ``is_available``
- ``set_hours``: ``available_from`` / ``available_to`` (both empty clears the hours)
- ``rename``: ``name`` for one item, or ``find`` and ``replace`` inside each name
- ``delete``
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import time
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..errors import InvalidRequest, NotFound
from ..events.payloads import MAX_LINE_CENTS
from ..models import Location, MenuItem
from .availability import check_window
from .history import ITEM_FIELDS
from .service import delete_item, update_item

MAX_OPERATIONS = 50
OPS = (
    "move",
    "price_amount",
    "price_percent",
    "set_price",
    "set_tax_rate",
    "set_available",
    "set_hours",
    "rename",
    "delete",
)


@dataclass
class ItemPlan:
    item_id: str
    name: str
    delete: bool = False
    before: dict[str, Any] = field(default_factory=dict)
    after: dict[str, Any] = field(default_factory=dict)  # only the fields that change

    @property
    def changed(self) -> bool:
        return self.delete or bool(self.after)


def _current(item: MenuItem) -> dict[str, Any]:
    values = {name: getattr(item, name) for name in ITEM_FIELDS}
    values["tax_rate"] = float(item.tax_rate)
    return values


def _percent(price: int, percent: float) -> int:
    scaled = Decimal(price) * (Decimal(100) + Decimal(str(percent))) / Decimal(100)
    return int(scaled.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _check_price(cents: int, who: str) -> int:
    if cents < 0 or cents > MAX_LINE_CENTS:
        raise InvalidRequest(
            f"{who}: the price would be {cents / 100:.2f}, which isn't allowed",
            code="invalid_price",
        )
    return cents


def _apply_op(op: dict[str, Any], state: dict[str, Any], who: str) -> None:
    kind = op["op"]
    if kind == "move":
        category = (op.get("category") or "").strip()
        state["category"] = category or None
    elif kind == "price_amount":
        state["base_price_cents"] = _check_price(state["base_price_cents"] + op["cents"], who)
    elif kind == "price_percent":
        state["base_price_cents"] = _check_price(
            _percent(state["base_price_cents"], op["percent"]), who
        )
    elif kind == "set_price":
        state["base_price_cents"] = _check_price(op["cents"], who)
    elif kind == "set_tax_rate":
        state["tax_rate"] = op["tax_rate"]
    elif kind == "set_available":
        state["is_available"] = op["is_available"]
    elif kind == "set_hours":
        start: time | None = op.get("available_from")
        end: time | None = op.get("available_to")
        check_window(start, end)
        state["available_from"], state["available_to"] = start, end
    elif kind == "rename":
        name = op["name"] if op.get("name") is not None else state["name"].replace(
            op["find"], op.get("replace", "")
        )
        name = name.strip()
        if not name or len(name) > 200:
            raise InvalidRequest(f"{who}: the new name must be 1 to 200 characters", code="invalid_name")
        state["name"] = name


def plan_bulk(session: Session, location_id: str, operations: list[dict[str, Any]]) -> list[ItemPlan]:
    """Work out what the batch does to each item, writing nothing. Raises if any item
    isn't on this location's menu or any step is invalid."""
    if session.get(Location, location_id) is None:
        raise NotFound("location not found")
    if not operations:
        raise InvalidRequest("nothing to do", code="empty_batch")
    if len(operations) > MAX_OPERATIONS:
        raise InvalidRequest(f"at most {MAX_OPERATIONS} operations at a time", code="too_many")
    wanted: set[str] = set()
    for op in operations:
        if op["op"] not in OPS:
            raise InvalidRequest(f"unknown operation {op['op']!r}", code="unknown_operation")
        wanted.update(op["item_ids"])
    items = {
        item.id: item
        for item in session.scalars(
            select(MenuItem).where(
                MenuItem.id.in_(wanted),
                MenuItem.location_id == location_id,
                MenuItem.deleted_at.is_(None),
            )
        )
    }
    missing = sorted(wanted - items.keys())
    if missing:
        raise NotFound(
            f"{len(missing)} of the items aren't on this location's menu", item_ids=missing
        )
    states = {item_id: _current(item) for item_id, item in items.items()}
    originals = {item_id: dict(state) for item_id, state in states.items()}
    deleted: set[str] = set()
    for op in operations:
        if op["op"] == "rename" and op.get("name") is not None and len(set(op["item_ids"])) != 1:
            raise InvalidRequest("a new name can only be given to one item", code="rename_many")
        for item_id in dict.fromkeys(op["item_ids"]):
            if op["op"] == "delete":
                deleted.add(item_id)
            elif item_id not in deleted:
                _apply_op(op, states[item_id], items[item_id].name)
    plans = []
    for item_id in wanted:
        before, state = originals[item_id], states[item_id]
        changed = [f for f in ITEM_FIELDS if before[f] != state[f]]
        plans.append(
            ItemPlan(
                item_id=item_id,
                name=items[item_id].name,
                delete=item_id in deleted,
                before={f: before[f] for f in changed},
                after={f: state[f] for f in changed},
            )
        )
    plans.sort(key=lambda p: (p.name.lower(), p.item_id))
    return plans


def apply_bulk(session: Session, location_id: str, operations: list[dict[str, Any]]) -> list[ItemPlan]:
    """Apply the batch. Nothing is committed here; a failure part-way leaves the caller
    to roll back, so the menu never ends up half-edited."""
    plans = plan_bulk(session, location_id, operations)
    for plan in plans:
        if plan.delete:
            delete_item(session, plan.item_id)
        elif plan.after:
            update_item(session, plan.item_id, plan.after)
    return plans
