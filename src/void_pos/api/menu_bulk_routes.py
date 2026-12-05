"""Bulk menu edits and category selling hours (admin only)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..menu.bulk import apply_bulk, plan_bulk
from .auth import AdminDep
from .deps import get_session
from .menu_bulk_schemas import BulkEdit, BulkResult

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
