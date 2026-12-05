from __future__ import annotations

from datetime import time
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from ..events.payloads import MAX_LINE_CENTS
from ..ids import Ulid
from ..menu.bulk import MAX_OPERATIONS, ItemPlan
from ..menu.schedule import days_of, describe
from ..models import MenuCategorySchedule
from .schemas import LocalTime


class BulkOperation(BaseModel):
    """One step of a bulk edit; ``op`` says which fields it needs (see ``menu.bulk``)."""

    op: Literal[
        "move",
        "price_amount",
        "price_percent",
        "set_price",
        "set_tax_rate",
        "set_available",
        "set_hours",
        "rename",
        "delete",
    ]
    item_ids: list[Ulid] = Field(min_length=1, max_length=1000)
    category: str | None = Field(default=None, max_length=120)
    cents: int | None = Field(default=None, ge=-MAX_LINE_CENTS, le=MAX_LINE_CENTS)
    percent: float | None = Field(default=None, gt=-100, le=1000)
    tax_rate: float | None = Field(default=None, ge=0, le=1)
    is_available: bool | None = None
    available_from: LocalTime | None = None
    available_to: LocalTime | None = None
    name: str | None = Field(default=None, max_length=200)
    find: str | None = Field(default=None, min_length=1, max_length=200)
    replace: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _has_what_it_needs(self) -> BulkOperation:
        need = {
            "price_amount": "cents",
            "price_percent": "percent",
            "set_price": "cents",
            "set_tax_rate": "tax_rate",
            "set_available": "is_available",
        }.get(self.op)
        if need and getattr(self, need) is None:
            raise ValueError(f"{self.op} needs {need}")
        if self.op == "set_price" and (self.cents or 0) < 0:
            raise ValueError("a price can't be negative")
        if self.op == "rename" and (self.name is None) == (self.find is None):
            raise ValueError("rename needs either name or find")
        return self

    def to_service(self) -> dict[str, Any]:
        data = self.model_dump(exclude_unset=True)
        for key in ("available_from", "available_to"):
            if self.op == "set_hours":
                data.setdefault(key, None)
        return data


class BulkEdit(BaseModel):
    operations: list[BulkOperation] = Field(min_length=1, max_length=MAX_OPERATIONS)
    preview: bool = False  # work it out and show it, but change nothing


class BulkItemResult(BaseModel):
    id: str
    name: str
    action: Literal["update", "delete", "unchanged"]
    before: dict[str, Any]
    after: dict[str, Any]

    @classmethod
    def of(cls, plan: ItemPlan) -> BulkItemResult:
        def json(values: dict[str, Any]) -> dict[str, Any]:
            return {k: v.isoformat() if isinstance(v, time) else v for k, v in values.items()}

        return cls(
            id=plan.item_id,
            name=plan.name,
            action="delete" if plan.delete else "update" if plan.after else "unchanged",
            before=json(plan.before),
            after=json(plan.after),
        )


class BulkResult(BaseModel):
    preview: bool
    updated: int
    deleted: int
    items: list[BulkItemResult]

    @classmethod
    def of(cls, plans: list[ItemPlan], *, preview: bool) -> BulkResult:
        return cls(
            preview=preview,
            updated=sum(1 for p in plans if p.after and not p.delete),
            deleted=sum(1 for p in plans if p.delete),
            items=[BulkItemResult.of(p) for p in plans],
        )


class CategoryHoursIn(BaseModel):
    """Hours a whole category is sold. ``days`` is Monday = 0 to Sunday = 6; no times and
    every day removes the hours."""

    category: str = Field(min_length=1, max_length=120)
    available_from: LocalTime | None = None
    available_to: LocalTime | None = None
    days: list[int] = Field(default_factory=lambda: list(range(7)), max_length=7)


class CategoryHoursOut(BaseModel):
    category: str
    available_from: time | None
    available_to: time | None
    days: list[int]
    summary: str

    @classmethod
    def of(cls, rule: MenuCategorySchedule) -> CategoryHoursOut:
        return cls(
            category=rule.category,
            available_from=rule.available_from,
            available_to=rule.available_to,
            days=days_of(rule.weekdays),
            summary=describe(rule),
        )
