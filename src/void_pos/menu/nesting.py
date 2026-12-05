"""Nested modifiers: the groups a modifier opens once it is chosen.

Thali -> "Choose curry" -> Butter Chicken -> "Spice level" -> Medium. "Spice level" sits
under the Butter Chicken modifier through ``ModifierModifierGroup``, the way a group sits
on an item through ``MenuItemModifierGroup``, and the same group can be reused under
several modifiers and on items directly.

One level of nesting only, which also rules out loops: an order line tree is item ->
modifier -> sub-modifier (``linetree.MAX_LINE_DEPTH``). So a group may go under a modifier
only if

* it isn't the modifier's own group,
* the modifier's own group doesn't itself sit under a modifier, and
* none of the group's modifiers open groups of their own.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..errors import InvalidRequest
from ..models import Modifier, ModifierGroup
from ..models.catalog import ModifierModifierGroup


def sits_under_a_modifier(session: Session, group_id: str) -> bool:
    return (
        session.scalar(
            select(ModifierModifierGroup.modifier_id)
            .where(ModifierModifierGroup.modifier_group_id == group_id)
            .limit(1)
        )
        is not None
    )


def _has_modifiers_that_open_groups(session: Session, group_id: str) -> bool:
    return (
        session.scalar(
            select(ModifierModifierGroup.modifier_id)
            .join(Modifier, Modifier.id == ModifierModifierGroup.modifier_id)
            .where(Modifier.group_id == group_id)
            .limit(1)
        )
        is not None
    )


def check_nesting(session: Session, modifier: Modifier, group: ModifierGroup) -> None:
    """Refuse (``invalid_nesting``, 422) putting ``group`` under ``modifier`` when that
    would loop or go deeper than item -> modifier -> sub-modifier."""
    own = session.get(ModifierGroup, modifier.group_id)
    own_name = own.name if own is not None else "its group"
    if group.id == modifier.group_id:
        raise InvalidRequest(
            f"{modifier.name} is one of the choices in {group.name}, so it can't open it",
            code="invalid_nesting",
        )
    if sits_under_a_modifier(session, modifier.group_id):
        raise InvalidRequest(
            f"{own_name} is already offered under another modifier, and choices only go "
            f"two levels deep: {modifier.name} can't open a group of its own",
            code="invalid_nesting",
        )
    if _has_modifiers_that_open_groups(session, group.id):
        raise InvalidRequest(
            f"{group.name} has modifiers that open groups of their own, and choices only go "
            f"two levels deep: it can't go under {modifier.name}",
            code="invalid_nesting",
        )
