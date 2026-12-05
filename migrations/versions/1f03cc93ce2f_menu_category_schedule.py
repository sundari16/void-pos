"""selling hours for a whole menu category

Revision ID: 1f03cc93ce2f
Revises: b8d4f0a2c6e3
Create Date: 2026-12-05 14:00:00.000000

Additive: one new reference table. A location with no rows in it sells as before.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "1f03cc93ce2f"
down_revision: Union[str, None] = "b8d4f0a2c6e3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "menu_category_schedule",
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.Column("location_id", sa.String(length=26), nullable=False),
        sa.Column("category", sa.String(length=120), nullable=False),
        sa.Column("available_from", sa.Time(), nullable=True),
        sa.Column("available_to", sa.Time(), nullable=True),
        sa.Column("weekdays", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.ForeignKeyConstraint(["location_id"], ["location.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("location_id", "category", name="uq_menu_category_schedule_location_category"),
    )
    op.create_index(op.f("ix_menu_category_schedule_location_id"), "menu_category_schedule", ["location_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_menu_category_schedule_location_id"), table_name="menu_category_schedule")
    op.drop_table("menu_category_schedule")
