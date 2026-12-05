"""Bulk menu edits and category selling hours (admin only)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from ..errors import NotFound
from ..menu.bulk import apply_bulk, plan_bulk
from ..menu.schedule import clear_schedule, list_schedules, set_schedule
from ..models import Location
from .auth import AdminDep
from .deps import get_session
from .menu_bulk_schemas import BulkEdit, BulkResult, CategoryHoursIn, CategoryHoursOut

router = APIRouter(tags=["menu"])

SessionDep = Annotated[Session, Depends(get_session)]


@router.post("/locations/{location_id}/menu/bulk", response_model=BulkResult)
def bulk_menu_edit(
    location_id: str, body: BulkEdit, session: SessionDep, _: AdminDep
) -> BulkResult:
    """Apply a batch of changes to many items, all or nothing. With ``preview`` set,
    nothing is saved and the result shows each item before and after."""
    operations = [op.to_service() for op in body.operations]
    if body.preview:
        return BulkResult.of(plan_bulk(session, location_id, operations), preview=True)
    plans = apply_bulk(session, location_id, operations)
    session.commit()
    return BulkResult.of(plans, preview=False)


def _require_location(session: Session, location_id: str) -> None:
    if session.get(Location, location_id) is None:
        raise NotFound("location not found")


@router.get("/locations/{location_id}/menu/category-hours", response_model=list[CategoryHoursOut])
def read_category_hours(location_id: str, session: SessionDep, _: AdminDep) -> list[CategoryHoursOut]:
    """The hours set for whole categories ("Lunch specials, 11:00 to 15:00, Monday to Friday")."""
    _require_location(session, location_id)
    return [CategoryHoursOut.of(rule) for rule in list_schedules(session, location_id)]


@router.put("/locations/{location_id}/menu/category-hours", response_model=list[CategoryHoursOut])
def write_category_hours(
    location_id: str, body: CategoryHoursIn, session: SessionDep, _: AdminDep
) -> list[CategoryHoursOut]:
    """Set (or, with no times and every day, remove) one category's hours."""
    _require_location(session, location_id)
    set_schedule(
        session,
        location_id,
        body.category,
        available_from=body.available_from,
        available_to=body.available_to,
        days=body.days,
    )
    session.commit()
    return [CategoryHoursOut.of(rule) for rule in list_schedules(session, location_id)]


@router.delete("/locations/{location_id}/menu/category-hours", status_code=status.HTTP_204_NO_CONTENT)
def delete_category_hours(
    location_id: str, session: SessionDep, _: AdminDep, category: Annotated[str, Query(min_length=1)]
) -> None:
    _require_location(session, location_id)
    clear_schedule(session, location_id, category)
    session.commit()
