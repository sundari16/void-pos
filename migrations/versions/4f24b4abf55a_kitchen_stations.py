"""kitchen stations: more than one kitchen printer, with categories routed to stations

Revision ID: 4f24b4abf55a
Revises: c4e8a2f6b0d9
Create Date: 2026-12-05 10:00:00.000000

Additive: two new reference tables, both empty. A location with no stations keeps printing
on the one kitchen printer from the server's settings.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "4f24b4abf55a"
down_revision: Union[str, None] = "c4e8a2f6b0d9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "kitchen_station",
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.Column("location_id", sa.String(length=26), nullable=False),
        sa.Column("name", sa.String(length=60), nullable=False),
        sa.Column("printer_host", sa.String(length=255), nullable=True),
        sa.Column("printer_port", sa.Integer(), nullable=True),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.ForeignKeyConstraint(["location_id"], ["location.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_kitchen_station_location_id"), "kitchen_station", ["location_id"], unique=False)
    op.create_table(
        "kitchen_station_category",
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.Column("location_id", sa.String(length=26), nullable=False),
        sa.Column("station_id", sa.String(length=26), nullable=False),
        sa.Column("category", sa.String(length=120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.ForeignKeyConstraint(["location_id"], ["location.id"]),
        sa.ForeignKeyConstraint(["station_id"], ["kitchen_station.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("location_id", "category", name="uq_kitchen_station_category_location_category"),
    )
    op.create_index(op.f("ix_kitchen_station_category_location_id"), "kitchen_station_category", ["location_id"], unique=False)
    op.create_index(op.f("ix_kitchen_station_category_station_id"), "kitchen_station_category", ["station_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_kitchen_station_category_station_id"), table_name="kitchen_station_category")
    op.drop_index(op.f("ix_kitchen_station_category_location_id"), table_name="kitchen_station_category")
    op.drop_table("kitchen_station_category")
    op.drop_index(op.f("ix_kitchen_station_location_id"), table_name="kitchen_station")
    op.drop_table("kitchen_station")
