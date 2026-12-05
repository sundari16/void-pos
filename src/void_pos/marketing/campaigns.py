"""Campaigns kept on record: write one, preview it, test it, send it once, read the history.

Every message names the business and carries a working unsubscribe (an opt-out line on SMS,
a link in the footer of an email): Australian spam rules require both.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..clock import utcnow
from ..config import Settings
from ..errors import Conflict, InvalidRequest, NotFound
from ..models import Campaign, CampaignDelivery, Customer, Location
from .audience import Recipient, audience, check_audience
from .sender import CampaignMessage, Channel, Sender, SendResult
from .service import make_sender, render
from .unsubscribe import link_base, unsubscribe_url

log = logging.getLogger(__name__)

_COMMIT_EVERY = 25


def business_name(location: Location) -> str:
    return (location.business_name or location.name).strip()


def sender_mode(settings: Settings, channel: Channel) -> str:
    """How messages on ``channel`` go out: ``log`` (nothing is really sent), ``twilio`` or
    ``sendgrid``."""
    if channel == "sms":
        return "twilio" if settings.marketing_sms_sender == "twilio" else "log"
    return "sendgrid" if settings.marketing_email_sender == "sendgrid" else "log"


@dataclass(frozen=True)
class SenderInfo:
    mode: str
    real: bool  # False means nothing is really sent
    problem: str | None  # why the chosen real sender can't be used, if so


def sender_info(settings: Settings, channel: Channel) -> SenderInfo:
    mode = sender_mode(settings, channel)
    problem: str | None = None
    try:
        make_sender(settings, channel)
    except InvalidRequest as exc:
        problem = exc.message
    return SenderInfo(mode=mode, real=mode != "log" and problem is None, problem=problem)


def compose(
    settings: Settings,
    location: Location,
    *,
    channel: Channel,
    subject: str | None,
    body: str,
    customer: Customer,
    to: str,
    link: str | None,
) -> CampaignMessage:
    """The message one customer receives: their name filled in, the business named, and the
    unsubscribe line or footer."""
    name = business_name(location)
    text = render(body.strip(), customer)
    if channel == "sms":
        tail = f"{name}. Opt out: {link}" if link else name
        text = f"{text}\n{tail}"
    else:
        lines = [text, "", "--", f"Sent by {name}" + (f", {location.address}" if location.address else "")]
        if link:
            lines.append(f"To stop getting these emails, unsubscribe: {link}")
        text = "\n".join(lines)
    return CampaignMessage(
        channel=channel,
        to=to,
        body=text,
        subject=((subject or "").strip() or f"A message from {name}") if channel == "email" else None,
        customer_id=customer.id,
        customer_name=customer.name,
    )


def _location(session: Session, location_id: str) -> Location:
    location = session.get(Location, location_id)
    if location is None:
        raise NotFound("location not found")
    return location


def check_content(channel: Channel, subject: str | None, body: str) -> None:
    if not body.strip():
        raise InvalidRequest("write the message first", code="empty_body")
    if channel == "email" and not (subject or "").strip():
        raise InvalidRequest("an email needs a subject", code="subject_required")


@dataclass(frozen=True)
class Preview:
    count: int
    sample: CampaignMessage | None
    sender: SenderInfo
    link_base: str
    link_public: bool


def preview(
    session: Session,
    settings: Settings,
    *,
    location_id: str,
    channel: Channel,
    subject: str | None,
    body: str,
    kind: str,
    value: int | None,
) -> Preview:
    location = _location(session, location_id)
    people = audience(session, location_id, channel, kind, value)
    base, public = link_base(settings)
    sample = None
    if body.strip():
        who = people[0] if people else None
        customer = who.customer if who else Customer(org_id=location.org_id, name="Sam Example")
        to = who.address if who else ("0400 000 000" if channel == "sms" else "sam@example.com")
        sample = compose(
            settings, location, channel=channel, subject=subject, body=body,
            customer=customer, to=to,
            link=unsubscribe_url(settings, customer.id or "0" * 26, location_id),
        )
    return Preview(len(people), sample, sender_info(settings, channel), base, public)


def send_test(
    settings: Settings,
    session: Session,
    *,
    location_id: str,
    channel: Channel,
    subject: str | None,
    body: str,
    to: str,
    sender: Sender,
) -> SendResult:
    """Send the message to one number or address, marked TEST. Not recorded as a campaign."""
    location = _location(session, location_id)
    check_content(channel, subject, body)
    to = to.strip()
    if not to:
        raise InvalidRequest("give a phone number or email address", code="invalid_address")
    sample = Customer(org_id=location.org_id, name="Test")
    message = compose(
        settings, location, channel=channel, subject=subject, body=body,
        customer=sample, to=to, link=unsubscribe_url(settings, "0" * 26, location_id),
    )
    marked = CampaignMessage(
        channel=channel,
        to=to,
        body=f"[TEST] {message.body}",
        subject=f"[TEST] {message.subject}" if message.subject else None,
    )
    return _safe_send(sender, marked)


def _safe_send(sender: Sender, message: CampaignMessage) -> SendResult:
    try:
        return sender.send(message)
    except Exception:  # a provider failing must not stop the rest of the campaign
        log.exception("campaign send to %s crashed", message.to)
        return SendResult(
            to=message.to, status="failed", detail="the sender raised an error",
            customer_id=message.customer_id,
        )


def get_campaign(session: Session, campaign_id: str) -> Campaign:
    campaign = session.get(Campaign, campaign_id)
    if campaign is None:
        raise NotFound("campaign not found")
    return campaign


def save_draft(
    session: Session,
    *,
    campaign: Campaign | None,
    location_id: str,
    channel: Channel,
    subject: str | None,
    body: str,
    kind: str,
    value: int | None,
    created_by: str,
) -> Campaign:
    """Create a draft, or change an existing one. A sent campaign can't be changed."""
    _location(session, location_id)
    check_audience(kind, value)
    if not body.strip():
        raise InvalidRequest("write the message first", code="empty_body")
    if campaign is None:
        campaign = Campaign(location_id=location_id, created_by=created_by)
        session.add(campaign)
    elif campaign.status != "draft":
        raise Conflict("this campaign has already been sent", code="campaign_already_sent")
    campaign.channel = channel
    campaign.subject = (subject or "").strip() or None
    campaign.body = body.strip()
    campaign.audience_kind = kind
    campaign.audience_value = value if kind != "all" else None
    session.flush()
    return campaign


def list_campaigns(session: Session, location_id: str, limit: int = 100) -> list[Campaign]:
    return list(
        session.scalars(
            select(Campaign)
            .where(Campaign.location_id == location_id)
            .order_by(Campaign.id.desc())
            .limit(limit)
        ).all()
    )


def campaign_deliveries(session: Session, campaign_id: str) -> list[tuple[CampaignDelivery, str | None]]:
    rows = session.execute(
        select(CampaignDelivery, Customer.name)
        .join(Customer, Customer.id == CampaignDelivery.customer_id)
        .where(CampaignDelivery.campaign_id == campaign_id)
        .order_by(CampaignDelivery.id)
    ).all()
    return [(d, name) for d, name in rows]


def run_campaign(
    session: Session,
    settings: Settings,
    campaign_id: str,
    *,
    sender: Sender,
    sender_name: str,
    expected_recipients: int | None = None,
    sent_by: str | None = None,
) -> Campaign:
    """Send a draft to its audience, once. The same phone or email is contacted once. The
    draft is claimed first, so a second click, or a second device, can't send it again."""
    campaign = get_campaign(session, campaign_id)
    channel: Channel = "sms" if campaign.channel == "sms" else "email"
    if campaign.status != "draft":
        raise Conflict("this campaign has already been sent", code="campaign_already_sent")
    check_content(channel, campaign.subject, campaign.body)
    location = _location(session, campaign.location_id)
    people = audience(session, campaign.location_id, channel, campaign.audience_kind,
                      campaign.audience_value)
    if not people:
        raise InvalidRequest("nobody matches that audience", code="no_recipients")
    if expected_recipients is not None and expected_recipients != len(people):
        raise Conflict(
            f"the audience changed: it is now {len(people)} people, not {expected_recipients}",
            code="audience_changed",
            recipients=len(people),
        )
    claimed = session.execute(
        update(Campaign)
        .where(Campaign.id == campaign.id, Campaign.status == "draft")
        .values(status="sending")
    )
    if claimed.rowcount != 1:  # type: ignore[attr-defined]
        session.rollback()
        raise Conflict("this campaign has already been sent", code="campaign_already_sent")
    session.commit()
    session.refresh(campaign)

    campaign.sender = sender_name
    campaign.recipients_count = len(people)
    if sent_by:
        campaign.created_by = sent_by
    sent = failed = skipped = 0
    for index, person in enumerate(people, start=1):
        result = _deliver(session, settings, location, campaign, channel, person, sender)
        sent += result == "sent"
        failed += result == "failed"
        skipped += result == "skipped"
        if index % _COMMIT_EVERY == 0:
            session.commit()
    campaign.sent_count, campaign.failed_count, campaign.skipped_count = sent, failed, skipped
    campaign.status = "sent"
    campaign.sent_at = utcnow()
    session.commit()
    return campaign


def _deliver(
    session: Session,
    settings: Settings,
    location: Location,
    campaign: Campaign,
    channel: Channel,
    person: Recipient,
    sender: Sender,
) -> str:
    message = compose(
        settings, location, channel=channel, subject=campaign.subject, body=campaign.body,
        customer=person.customer, to=person.address,
        link=unsubscribe_url(settings, person.customer.id, location.id),
    )
    result = _safe_send(sender, message)
    session.add(
        CampaignDelivery(
            campaign_id=campaign.id,
            customer_id=person.customer.id,
            address=person.address,
            status=result.status,
            detail=result.detail[:300] if result.detail else None,
            external_ref=result.external_ref,
            sent_at=utcnow() if result.status == "sent" else None,
        )
    )
    return result.status
