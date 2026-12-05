"""rosters, the time clock and timesheets on screens: pay rules, rates, clock corrections

Revision ID: e01bf5b87470
Revises: e9b2314cf936
Create Date: 2026-12-05 14:00:00.000000

Additive. Four new tables (pay rules per location, the dates it treats as public holidays,
an hourly rate per staff member, and the record of clock entries fixed in the back office),
plus nullable columns: the pay estimate on a timesheet, and the till's punch id on a
clock-off so a retried request can't clock someone straight back on.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "e01bf5b87470"
down_revision: Union[str, None] = "e9b2314cf936"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
_NOW = sa.text("(CURRENT_TIMESTAMP)")


def upgrade() -> None:
    op.create_table(
        "pay_rules",
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.Column("location_id", sa.String(length=26), nullable=False),
        sa.Column("saturday_pct", sa.Integer(), nullable=False),
        sa.Column("sunday_pct", sa.Integer(), nullable=False),
        sa.Column("public_holiday_pct", sa.Integer(), nullable=False),
        sa.Column("evening_from", sa.Time(), nullable=True),
        sa.Column("evening_to", sa.Time(), nullable=True),
        sa.Column("evening_pct", sa.Integer(), nullable=False),
        sa.Column("overtime_after_minutes", sa.Integer(), nullable=True),
        sa.Column("overtime_pct", sa.Integer(), nullable=False),
        sa.Column("break_after_minutes", sa.Integer(), nullable=True),
        sa.Column("break_minutes", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.ForeignKeyConstraint(["location_id"], ["location.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("location_id", name="uq_pay_rules_location"),
    )

    op.create_table(
        "public_holiday",
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.Column("location_id", sa.String(length=26), nullable=False),
        sa.Column("holiday_date", sa.Date(), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.ForeignKeyConstraint(["location_id"], ["location.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("location_id", "holiday_date", name="uq_public_holiday_location_date"),
    )
    op.create_index(op.f("ix_public_holiday_location_id"), "public_holiday", ["location_id"], unique=False)

    op.create_table(
        "staff_pay_rate",
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.Column("location_id", sa.String(length=26), nullable=False),
        sa.Column("staff_id", sa.String(length=26), nullable=False),
        sa.Column("hourly_rate_cents", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.ForeignKeyConstraint(["location_id"], ["location.id"]),
        sa.ForeignKeyConstraint(["staff_id"], ["staff.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("staff_id", name="uq_staff_pay_rate_staff"),
    )
    op.create_index(op.f("ix_staff_pay_rate_location_id"), "staff_pay_rate", ["location_id"], unique=False)

    op.create_table(
        "clock_entry_change",
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.Column("location_id", sa.String(length=26), nullable=False),
        sa.Column("clock_entry_id", sa.String(length=26), nullable=False),
        sa.Column("staff_id", sa.String(length=26), nullable=False),
        sa.Column("action", sa.String(length=20), nullable=False),
        sa.Column("before", _JSON, nullable=True),
        sa.Column("after", _JSON, nullable=True),
        sa.Column("reason", sa.String(length=300), nullable=False),
        sa.Column("actor", sa.String(length=80), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.ForeignKeyConstraint(["location_id"], ["location.id"]),
        sa.ForeignKeyConstraint(["staff_id"], ["staff.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_clock_entry_change_clock_entry_id"), "clock_entry_change", ["clock_entry_id"], unique=False)
    op.create_index(op.f("ix_clock_entry_change_location_id"), "clock_entry_change", ["location_id"], unique=False)
    op.create_index(op.f("ix_clock_entry_change_staff_id"), "clock_entry_change", ["staff_id"], unique=False)

    with op.batch_alter_table("clock_entry") as batch:
        batch.add_column(sa.Column("clock_out_punch_id", sa.String(length=26), nullable=True))
        batch.create_unique_constraint("uq_clock_entry_out_punch", ["clock_out_punch_id"])
    with op.batch_alter_table("timesheet") as batch:
        batch.add_column(sa.Column("hourly_rate_cents", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("estimated_gross_cents", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("pay_breakdown", _JSON, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("timesheet") as batch:
        batch.drop_column("pay_breakdown")
        batch.drop_column("estimated_gross_cents")
        batch.drop_column("hourly_rate_cents")
    with op.batch_alter_table("clock_entry") as batch:
        batch.drop_constraint("uq_clock_entry_out_punch", type_="unique")
        batch.drop_column("clock_out_punch_id")
    op.drop_index(op.f("ix_clock_entry_change_staff_id"), table_name="clock_entry_change")
    op.drop_index(op.f("ix_clock_entry_change_location_id"), table_name="clock_entry_change")
    op.drop_index(op.f("ix_clock_entry_change_clock_entry_id"), table_name="clock_entry_change")
    op.drop_table("clock_entry_change")
    op.drop_index(op.f("ix_staff_pay_rate_location_id"), table_name="staff_pay_rate")
    op.drop_table("staff_pay_rate")
    op.drop_index(op.f("ix_public_holiday_location_id"), table_name="public_holiday")
    op.drop_table("public_holiday")
    op.drop_table("pay_rules")
