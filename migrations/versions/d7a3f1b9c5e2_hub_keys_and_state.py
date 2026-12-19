"""hub mode: per-venue hub keys (upstream) and the replica's bookkeeping (hub)

Revision ID: d7a3f1b9c5e2
Revises: 4f24b4abf55a
Create Date: 2026-12-05 16:00:00.000000

Additive: four new tables. hub_key holds only the hash of each key; hub_state,
hub_upstream_event and hub_device_counter are used only on a box running as a hub and stay
empty elsewhere.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "d7a3f1b9c5e2"
down_revision: Union[str, None] = "4f24b4abf55a"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "hub_key",
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.Column("location_id", sa.String(length=26), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.ForeignKeyConstraint(["location_id"], ["location.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key_hash", name="uq_hub_key_key_hash"),
    )
    op.create_index(op.f("ix_hub_key_location_id"), "hub_key", ["location_id"], unique=False)
    op.create_table(
        "hub_state",
        sa.Column("id", sa.String(length=10), nullable=False),
        sa.Column("location_id", sa.String(length=26), nullable=True),
        sa.Column("bootstrap_digest", sa.String(length=64), nullable=True),
        sa.Column("pull_cursor", sa.String(length=40), nullable=True),
        sa.Column("push_cursor", sa.BigInteger(), nullable=False),
        sa.Column("last_pull_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_push_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_pull_error", sa.String(length=300), nullable=True),
        sa.Column("last_push_error", sa.String(length=300), nullable=True),
        sa.Column("pushed_total", sa.Integer(), nullable=False),
        sa.Column("rejected_total", sa.Integer(), nullable=False),
        sa.Column("last_rejection", sa.String(length=300), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "hub_upstream_event",
        sa.Column("event_id", sa.String(length=26), nullable=False),
        sa.PrimaryKeyConstraint("event_id"),
    )
    op.create_table(
        "hub_device_counter",
        sa.Column("device_id", sa.String(length=26), nullable=False),
        sa.Column("next_order_number", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["device_id"], ["device.id"]),
        sa.PrimaryKeyConstraint("device_id"),
    )


def downgrade() -> None:
    op.drop_table("hub_device_counter")
    op.drop_table("hub_upstream_event")
    op.drop_table("hub_state")
    op.drop_index(op.f("ix_hub_key_location_id"), table_name="hub_key")
    op.drop_table("hub_key")
