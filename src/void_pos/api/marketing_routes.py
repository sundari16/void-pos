"""Marketing campaigns: write, preview, test, send once, and read the history (admin token),
plus the public unsubscribe the link in every message points to."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..clock import utcnow
from ..config import Settings, get_settings
from ..crm import get_customer
from ..errors import InvalidRequest, NotFound
from ..marketing import Channel, make_sender
from ..marketing.campaigns import (
    business_name,
    campaign_deliveries,
    check_content,
    get_campaign,
    list_campaigns,
    preview,
    run_campaign,
    save_draft,
    send_test,
    sender_info,
    sender_mode,
)
from ..marketing.unsubscribe import read_token
from ..models import Customer, Location
from .auth import AdminDep
from .deps import get_session
from .marketing_schemas import (
    CampaignDetailOut,
    CampaignOut,
    DeliveryOut,
    MessageIn,
    OptInIn,
    PreviewIn,
    PreviewOut,
    SenderOut,
    SendIn,
    TestSendIn,
    TestSendOut,
    UnsubscribeOut,
)

router = APIRouter(prefix="/marketing", tags=["marketing"])
public_router = APIRouter(prefix="/online/unsubscribe", tags=["marketing"])

SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


def _detail(session: Session, campaign_id: str) -> CampaignDetailOut:
    campaign = get_campaign(session, campaign_id)
    return CampaignDetailOut(
        **CampaignOut.of(campaign).model_dump(),
        deliveries=[DeliveryOut.of(d, n) for d, n in campaign_deliveries(session, campaign_id)],
    )


@router.post("/preview", response_model=PreviewOut)
def preview_route(
    body: PreviewIn, session: SessionDep, settings: SettingsDep, _: AdminDep
) -> PreviewOut:
    """How many people the message would reach, and one rendered message."""
    return PreviewOut.of(
        preview(
            session, settings, location_id=body.location_id, channel=body.channel,
            subject=body.subject, body=body.body, kind=body.audience_kind,
            value=body.audience_value,
        )
    )


@router.post("/test", response_model=TestSendOut)
def test_route(
    body: TestSendIn, session: SessionDep, settings: SettingsDep, _: AdminDep
) -> TestSendOut:
    """Send the message, marked TEST, to one number or address."""
    sender = make_sender(settings, body.channel)
    result = send_test(
        settings, session, location_id=body.location_id, channel=body.channel,
        subject=body.subject, body=body.body, to=body.to, sender=sender,
    )
    return TestSendOut(
        status=result.status, detail=result.detail,
        sender=SenderOut.of(sender_info(settings, body.channel)),
    )


@router.get("/campaigns", response_model=list[CampaignOut])
def campaigns_route(location_id: str, session: SessionDep, _: AdminDep) -> list[CampaignOut]:
    return [CampaignOut.of(c) for c in list_campaigns(session, location_id)]


@router.post("/campaigns", response_model=CampaignOut, status_code=201)
def create_campaign_route(body: MessageIn, session: SessionDep, _: AdminDep) -> CampaignOut:
    """Save a draft."""
    campaign = save_draft(
        session, campaign=None, location_id=body.location_id, channel=body.channel,
        subject=body.subject, body=body.body, kind=body.audience_kind,
        value=body.audience_value, created_by="Back office",
    )
    session.commit()
    return CampaignOut.of(campaign)


@router.put("/campaigns/{campaign_id}", response_model=CampaignOut)
def update_campaign_route(
    campaign_id: str, body: MessageIn, session: SessionDep, _: AdminDep
) -> CampaignOut:
    """Change a draft. A sent campaign can't be changed."""
    campaign = get_campaign(session, campaign_id)
    if campaign.location_id != body.location_id:
        raise InvalidRequest("that campaign belongs to another location", code="wrong_location")
    save_draft(
        session, campaign=campaign, location_id=body.location_id, channel=body.channel,
        subject=body.subject, body=body.body, kind=body.audience_kind,
        value=body.audience_value, created_by=campaign.created_by,
    )
    session.commit()
    return CampaignOut.of(campaign)


@router.get("/campaigns/{campaign_id}", response_model=CampaignDetailOut)
def campaign_route(campaign_id: str, session: SessionDep, _: AdminDep) -> CampaignDetailOut:
    return _detail(session, campaign_id)


@router.post("/campaigns/{campaign_id}/send", response_model=CampaignDetailOut)
def send_route(
    campaign_id: str, body: SendIn, session: SessionDep, settings: SettingsDep, _: AdminDep
) -> CampaignDetailOut:
    """Send a draft, once. Each phone or email is contacted once."""
    campaign = get_campaign(session, campaign_id)
    channel: Channel = "sms" if campaign.channel == "sms" else "email"
    check_content(channel, campaign.subject, campaign.body)
    sender = make_sender(settings, channel)
    run_campaign(
        session, settings, campaign_id, sender=sender,
        sender_name=sender_mode(settings, channel),
        expected_recipients=body.expected_recipients, sent_by=body.sent_by,
    )
    return _detail(session, campaign_id)


@router.put("/customers/{customer_id}/opt-in", response_model=OptInIn)
def customer_opt_in_route(
    customer_id: str, body: OptInIn, session: SessionDep, _: AdminDep
) -> OptInIn:
    """The owner records that a customer does (or no longer does) want offers."""
    customer = get_customer(session, customer_id)
    _set_opt_in(customer, body.opt_in)
    session.commit()
    return OptInIn(opt_in=customer.marketing_opt_in)


def _set_opt_in(customer: Customer, opt_in: bool) -> None:
    customer.marketing_opt_in = opt_in
    customer.marketing_opted_out_at = None if opt_in else utcnow()


# --- the public unsubscribe -------------------------------------------------------


def _who(session: Session, settings: Settings, token: str) -> tuple[Customer, Location]:
    ids = read_token(settings, token)
    if ids is None:
        raise NotFound("this link isn't valid", code="invalid_unsubscribe_link")
    customer = session.get(Customer, ids[0])
    location = session.get(Location, ids[1])
    if customer is None or location is None:
        raise NotFound("this link isn't valid", code="invalid_unsubscribe_link")
    return customer, location


@public_router.get("/{token}", response_model=UnsubscribeOut)
def unsubscribe_status_route(
    token: str, session: SessionDep, settings: SettingsDep
) -> UnsubscribeOut:
    customer, location = _who(session, settings, token)
    return UnsubscribeOut(
        business_name=business_name(location), subscribed=customer.marketing_opt_in
    )


@public_router.post("/{token}", response_model=UnsubscribeOut)
def unsubscribe_route(token: str, session: SessionDep, settings: SettingsDep) -> UnsubscribeOut:
    """Stop offers to this customer. Repeating it changes nothing."""
    customer, location = _who(session, settings, token)
    if customer.marketing_opt_in:
        _set_opt_in(customer, False)
        session.commit()
    return UnsubscribeOut(business_name=business_name(location), subscribed=False)


@public_router.post("/{token}/undo", response_model=UnsubscribeOut)
def resubscribe_route(token: str, session: SessionDep, settings: SettingsDep) -> UnsubscribeOut:
    """Undo an unsubscribe: the customer wants offers again."""
    customer, location = _who(session, settings, token)
    if not customer.marketing_opt_in:
        _set_opt_in(customer, True)
        session.commit()
    return UnsubscribeOut(business_name=business_name(location), subscribed=True)
