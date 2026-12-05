"""nested modifiers: the modifier groups a modifier opens once it is chosen

Revision ID: c4e8a2f6b0d9
Revises: b8d4f0a2c6e3
Create Date: 2026-12-05 14:00:00.000000

Additive: one new link table, shaped like menu_item_modifier_group. Order lines need no
change: a sub-modifier is an order line whose parent_line_id is its modifier's line.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c4e8a2f6b0d9"
down_revision: Union[str, None] = "b8d4f0a2c6e3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "modifier_modifier_group",
        sa.Column("modifier_id", sa.String(length=26), nullable=False),
        sa.Column("modifier_group_id", sa.String(length=26), nullable=False),
        sa.ForeignKeyConstraint(["modifier_group_id"], ["modifier_group.id"]),
        sa.ForeignKeyConstraint(["modifier_id"], ["modifier.id"]),
        sa.PrimaryKeyConstraint("modifier_id", "modifier_group_id"),
    )


def downgrade() -> None:
    op.drop_table("modifier_modifier_group")
