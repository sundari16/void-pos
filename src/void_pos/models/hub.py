from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..ids import new_ulid
from .base import Base, TimestampMixin

HUB_STATE_ID = "hub"


class HubKey(Base, TimestampMixin):
    """Upstream side: a key a venue's hub box uses to read that venue's reference data and
    replicate the events it took. Only the SHA-256 hash of the key is stored; the key is
    shown once when issued. One key opens one location."""

    __tablename__ = "hub_key"
    __table_args__ = (UniqueConstraint("key_hash", name="uq_hub_key_key_hash"),)

    id: Mapped[str] = mapped_column(String(26), primary_key=True, default=new_ulid)
    location_id: Mapped[str] = mapped_column(ForeignKey("location.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class HubState(Base):
    """Hub side: one row of bookkeeping for the replica (cursors, last success, last error)."""

    __tablename__ = "hub_state"

    id: Mapped[str] = mapped_column(String(10), primary_key=True, default=HUB_STATE_ID)
    location_id: Mapped[str | None] = mapped_column(String(26), nullable=True)
    bootstrap_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # The upstream's sync position up to which its events have been applied here.
    pull_cursor: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # This hub's own sync position up to which events have been sent upstream.
    push_cursor: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    last_pull_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_push_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_pull_error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    last_push_error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    pushed_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rejected_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_rejection: Mapped[str | None] = mapped_column(String(300), nullable=True)


class HubUpstreamEvent(Base):
    """Hub side: an event that came from the upstream, so the hub never sends it back."""

    __tablename__ = "hub_upstream_event"

    event_id: Mapped[str] = mapped_column(String(26), primary_key=True)


class HubDeviceCounter(Base):
    """Hub side: where the upstream says a till's order numbering carries on. A hub holds
    only the venue's recent orders, so its own highest order number for a till can be lower
    than the upstream's; without this a till paired on the hub could be handed a number the
    upstream already has. Only ever raised."""

    __tablename__ = "hub_device_counter"

    device_id: Mapped[str] = mapped_column(ForeignKey("device.id"), primary_key=True)
    next_order_number: Mapped[int] = mapped_column(Integer, nullable=False)
