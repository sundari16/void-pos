from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..ids import new_ulid
from .base import Base, TimestampMixin


class Campaign(Base, TimestampMixin):
    """One SMS or email campaign a venue wrote in the back office. A draft is editable; a
    campaign is sent once, and its counts and deliveries are the record of what happened."""

    __tablename__ = "campaign"

    id: Mapped[str] = mapped_column(String(26), primary_key=True, default=new_ulid)
    location_id: Mapped[str] = mapped_column(ForeignKey("location.id"), nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(10), nullable=False)  # sms | email
    subject: Mapped[str | None] = mapped_column(String(200), nullable=True)  # email only
    body: Mapped[str] = mapped_column(String(1600), nullable=False)
    # Who to send to: all | ordered_recent | lapsed | min_orders | min_points, with the
    # number (days, orders or points) where the kind needs one.
    audience_kind: Mapped[str] = mapped_column(String(20), nullable=False, default="all")
    audience_value: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="draft")
    # How it went out: log (nothing really sent), twilio or sendgrid. Set when sending.
    sender: Mapped[str | None] = mapped_column(String(20), nullable=True)
    recipients_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sent_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    skipped_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_by: Mapped[str] = mapped_column(String(80), nullable=False, default="Back office")
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CampaignDelivery(Base, TimestampMixin):
    """One recipient of a sent campaign: the address used and how the send went. The same
    address is contacted once per campaign."""

    __tablename__ = "campaign_delivery"
    __table_args__ = (
        UniqueConstraint("campaign_id", "address", name="uq_campaign_delivery_campaign_address"),
    )

    id: Mapped[str] = mapped_column(String(26), primary_key=True, default=new_ulid)
    campaign_id: Mapped[str] = mapped_column(ForeignKey("campaign.id"), nullable=False, index=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customer.id"), nullable=False, index=True)
    address: Mapped[str] = mapped_column(String(320), nullable=False)  # phone or email used
    status: Mapped[str] = mapped_column(String(10), nullable=False)  # sent | failed | skipped
    detail: Mapped[str | None] = mapped_column(String(300), nullable=True)
    external_ref: Mapped[str | None] = mapped_column(String(200), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
