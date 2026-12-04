"""dining tables, for the table layout and QR ordering at the table

Revision ID: b8d4f0a2c6e3
Revises: a7c3e9d1f5b2
Create Date: 2026-12-04 22:00:00.000000

Additive: one new reference table. Orders keep carrying the table's label as text.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "b8d4f0a2c6e3"
down_revision: Union[str, None] = "a7c3e9d1f5b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "dining_table",
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.Column("location_id", sa.String(length=26), nullable=False),
        sa.Column("label", sa.String(length=40), nullable=False),
        sa.Column("area", sa.String(length=60), nullable=True),
        sa.Column("seats", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.ForeignKeyConstraint(["location_id"], ["location.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_dining_table_location_id"), "dining_table", ["location_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_dining_table_location_id"), table_name="dining_table")
    op.drop_table("dining_table")
