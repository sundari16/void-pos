"""ready_at on order lines, for the kitchen screen

Revision ID: a7c3e9d1f5b2
Revises: f2a1b3c4d5e6
Create Date: 2026-12-04 18:00:00.000000

Additive and nullable. Lines the kitchen was sent before it had a screen are marked ready
as of when they were sent, so the screen starts empty rather than with every past order.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "a7c3e9d1f5b2"
down_revision: Union[str, None] = "f2a1b3c4d5e6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("order_line") as batch:
        batch.add_column(sa.Column("ready_at", sa.DateTime(timezone=True), nullable=True))
    op.execute("UPDATE order_line SET ready_at = sent_at WHERE sent_at IS NOT NULL")


def downgrade() -> None:
    with op.batch_alter_table("order_line") as batch:
        batch.drop_column("ready_at")
