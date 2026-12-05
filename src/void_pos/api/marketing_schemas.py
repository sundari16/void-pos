from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from ..clock import as_aware
from ..marketing.campaigns import Preview, SenderInfo
from ..models import Campaign, CampaignDelivery

AudienceKind = Literal["all", "ordered_recent", "lapsed", "min_orders", "min_points"]
Body = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class MessageIn(BaseModel):
    """What is being written: the message and who it goes to."""

    location_id: str
    channel: Literal["sms", "email"]
    subject: str | None = Field(default=None, max_length=200)
    body: Body
    audience_kind: AudienceKind = "all"
    audience_value: int | None = Field(default=None, ge=1, le=1_000_000)


class PreviewIn(MessageIn):
    # Preview works while the message is still being typed.
    body: str = Field(default="", max_length=1000)  # type: ignore[assignment]


class TestSendIn(BaseModel):
    location_id: str
    channel: Literal["sms", "email"]
    subject: str | None = Field(default=None, max_length=200)
    body: Body
    to: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=320)]


class SendIn(BaseModel):
    # The count the owner confirmed; a different audience now stops the send.
    expected_recipients: int | None = Field(default=None, ge=0)
    sent_by: str | None = Field(default=None, max_length=80)


class OptInIn(BaseModel):
    opt_in: bool


class SenderOut(BaseModel):
    mode: str  # log | twilio | sendgrid
    real: bool  # False: nothing is really sent
    problem: str | None

    @classmethod
    def of(cls, info: SenderInfo) -> SenderOut:
        return cls(mode=info.mode, real=info.real, problem=info.problem)


class SampleOut(BaseModel):
    to: str
    subject: str | None
    body: str


class PreviewOut(BaseModel):
    count: int
    sample: SampleOut | None
    sender: SenderOut
    link_base: str
    link_public: bool  # False: unsubscribe links only work on the shop's own network

    @classmethod
    def of(cls, p: Preview) -> PreviewOut:
        sample = (
            SampleOut(to=p.sample.to, subject=p.sample.subject, body=p.sample.body)
            if p.sample
            else None
        )
        return cls(
            count=p.count, sample=sample, sender=SenderOut.of(p.sender),
            link_base=p.link_base, link_public=p.link_public,
        )


class TestSendOut(BaseModel):
    status: str
    detail: str | None
    sender: SenderOut


class CampaignOut(BaseModel):
    id: str
    location_id: str
    channel: str
    subject: str | None
    body: str
    audience_kind: str
    audience_value: int | None
    status: str  # draft | sending | sent
    sender: str | None
    recipients_count: int
    sent_count: int
    failed_count: int
    skipped_count: int
    created_by: str
    created_at: datetime
    sent_at: datetime | None

    @classmethod
    def of(cls, c: Campaign) -> CampaignOut:
        return cls(
            id=c.id, location_id=c.location_id, channel=c.channel, subject=c.subject,
            body=c.body, audience_kind=c.audience_kind, audience_value=c.audience_value,
            status=c.status, sender=c.sender, recipients_count=c.recipients_count,
            sent_count=c.sent_count, failed_count=c.failed_count,
            skipped_count=c.skipped_count, created_by=c.created_by,
            created_at=as_aware(c.created_at),
            sent_at=as_aware(c.sent_at) if c.sent_at else None,
        )


class DeliveryOut(BaseModel):
    id: str
    customer_id: str
    customer_name: str | None
    address: str
    status: str
    detail: str | None
    sent_at: datetime | None

    @classmethod
    def of(cls, d: CampaignDelivery, name: str | None) -> DeliveryOut:
        return cls(
            id=d.id, customer_id=d.customer_id, customer_name=name, address=d.address,
            status=d.status, detail=d.detail,
            sent_at=as_aware(d.sent_at) if d.sent_at else None,
        )


class CampaignDetailOut(CampaignOut):
    deliveries: list[DeliveryOut]


class UnsubscribeOut(BaseModel):
    business_name: str
    subscribed: bool  # True: this customer still gets the venue's offers
