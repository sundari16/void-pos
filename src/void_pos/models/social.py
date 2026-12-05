from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ..ids import new_ulid
from .base import Base, TimestampMixin

# A post is written (draft), then sent: it went out (posted) or the network refused it
# (failed). A failed post can be fixed and sent again; a posted one is history.
POST_STATUSES = ("draft", "posted", "failed")


class SocialPostRecord(Base, TimestampMixin):
    """One social post for one network (Facebook or Instagram) at one venue.

    Reference data like the request board, not part of the event-sourced order pipeline:
    it mirrors something that lives on an outside network. Keyed on a ULID the back office
    mints, so saving a draft twice is one draft; the network's own post id lives beside it
    in ``external_ref``, never as the key (the rule payments follow). ``poster`` records
    which backend handled the last attempt, so a post the log-only poster "posted" is never
    mistaken for one that was really published.
    """

    __tablename__ = "social_post"

    id: Mapped[str] = mapped_column(String(26), primary_key=True, default=new_ulid)
    location_id: Mapped[str] = mapped_column(ForeignKey("location.id"), nullable=False, index=True)
    network: Mapped[str] = mapped_column(String(20), nullable=False)  # facebook|instagram
    text: Mapped[str] = mapped_column(Text, nullable=False)
    image_url: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    link: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")
    poster: Mapped[str | None] = mapped_column(String(20), nullable=True)  # log|meta
    external_ref: Mapped[str | None] = mapped_column(String(200), nullable=True)
    error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by: Mapped[str] = mapped_column(String(80), nullable=False, default="admin")
    posted_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
