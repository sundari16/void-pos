"""marketing campaigns, their deliveries, and when a customer opted out

Revision ID: c9e1a3b5d7f2
Revises: b8d4f0a2c6e3
Create Date: 2026-12-05 09:00:00.000000

Additive: two new tables and one nullable column on customer.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c9e1a3b5d7f2"
down_revision: Union[str, None] = "b8d4f0a2c6e3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "customer",
        sa.Column("marketing_opted_out_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "campaign",
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.Column("location_id", sa.String(length=26), nullable=False),
        sa.Column("channel", sa.String(length=10), nullable=False),
        sa.Column("subject", sa.String(length=200), nullable=True),
        sa.Column("body", sa.String(length=1600), nullable=False),
        sa.Column("audience_kind", sa.String(length=20), nullable=False),
        sa.Column("audience_value", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("sender", sa.String(length=20), nullable=True),
        sa.Column("recipients_count", sa.Integer(), nullable=False),
        sa.Column("sent_count", sa.Integer(), nullable=False),
        sa.Column("failed_count", sa.Integer(), nullable=False),
        sa.Column("skipped_count", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.String(length=80), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.ForeignKeyConstraint(["location_id"], ["location.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_campaign_location_id"), "campaign", ["location_id"], unique=False)
    op.create_table(
        "campaign_delivery",
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.Column("campaign_id", sa.String(length=26), nullable=False),
        sa.Column("customer_id", sa.String(length=26), nullable=False),
        sa.Column("address", sa.String(length=320), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("detail", sa.String(length=300), nullable=True),
        sa.Column("external_ref", sa.String(length=200), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.ForeignKeyConstraint(["campaign_id"], ["campaign.id"]),
        sa.ForeignKeyConstraint(["customer_id"], ["customer.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("campaign_id", "address", name="uq_campaign_delivery_campaign_address"),
    )
    op.create_index(op.f("ix_campaign_delivery_campaign_id"), "campaign_delivery", ["campaign_id"], unique=False)
    op.create_index(op.f("ix_campaign_delivery_customer_id"), "campaign_delivery", ["customer_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_campaign_delivery_customer_id"), table_name="campaign_delivery")
    op.drop_index(op.f("ix_campaign_delivery_campaign_id"), table_name="campaign_delivery")
    op.drop_table("campaign_delivery")
    op.drop_index(op.f("ix_campaign_location_id"), table_name="campaign")
    op.drop_table("campaign")
    op.drop_column("customer", "marketing_opted_out_at")
