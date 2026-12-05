"""Nested modifiers: put a modifier group under a modifier, or take it off again.

Thali -> "Choose curry" -> Butter Chicken -> "Spice level": the admin offers "Spice level"
under the Butter Chicken modifier here. The till reads the result in the menu
(``GET /locations/{id}/menu``: each modifier lists the groups it opens).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from ..menu.service import attach_group_to_modifier, detach_group_from_modifier
from .auth import AdminDep
from .deps import get_session

router = APIRouter(tags=["menu"])

SessionDep = Annotated[Session, Depends(get_session)]


@router.post(
    "/menu/modifiers/{modifier_id}/modifier-groups/{group_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def attach_group_under_modifier(
    modifier_id: str, group_id: str, session: SessionDep, _: AdminDep
) -> None:
    """Offer the group's choices whenever this modifier is chosen. Refused with
    ``invalid_nesting`` when it would loop or go more than one level down."""
    attach_group_to_modifier(session, modifier_id=modifier_id, modifier_group_id=group_id)
    session.commit()


@router.delete(
    "/menu/modifiers/{modifier_id}/modifier-groups/{group_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def detach_group_under_modifier(
    modifier_id: str, group_id: str, session: SessionDep, _: AdminDep
) -> None:
    """Stop offering the group under this modifier. Recorded in the menu's change
    history, so it can be undone there."""
    detach_group_from_modifier(session, modifier_id=modifier_id, modifier_group_id=group_id)
    session.commit()
