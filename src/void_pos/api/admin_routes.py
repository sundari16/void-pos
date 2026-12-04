"""Venue setup, admin only: locations, tills and their pairing codes, staff, tables,
customers."""

from __future__ import annotations

from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from ..config import Settings, get_settings
from ..crm import customer_orders, list_customers
from ..devices import (
    create_location,
    get_device,
    issue_pairing_code,
    list_devices,
    list_locations,
    register_device,
    revoke_device,
)
from ..dining import create_table, delete_table, list_tables, update_table
from ..marketing import make_sender, send_campaign
from ..orders import order_views
from ..receipts import update_venue
from ..staff import create_staff, deactivate_staff, list_staff, set_pin
from .auth import AdminDep
from .deps import get_session
from .schemas import (
    CampaignIn,
    CampaignResultOut,
    CustomerOut,
    DeviceCreated,
    DeviceIn,
    DeviceOut,
    LocationIn,
    LocationOut,
    OrderSummary,
    PairingCodeOut,
    PinIn,
    SendResultOut,
    StaffIn,
    StaffOut,
    TableIn,
    TableOut,
    TablePatch,
    VenueDetailsIn,
)

router = APIRouter(prefix="/admin", tags=["admin"])

SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


def _ttl(settings: Settings) -> timedelta:
    return timedelta(minutes=settings.pairing_code_ttl_minutes)


@router.post("/locations", response_model=LocationOut, status_code=status.HTTP_201_CREATED)
def add_location(body: LocationIn, session: SessionDep, _: AdminDep) -> LocationOut:
    location = create_location(
        session, org_name=body.org_name, name=body.name, timezone=body.timezone
    )
    session.commit()
    return LocationOut.model_validate(location)


@router.patch("/locations/{location_id}", response_model=LocationOut)
def set_venue_details(
    location_id: str, body: VenueDetailsIn, session: SessionDep, _: AdminDep
) -> LocationOut:
    """The name, ABN, address, phone and footer customer receipts show."""
    location = update_venue(session, location_id, body.model_dump(exclude_unset=True))
    session.commit()
    return LocationOut.model_validate(location)


@router.get("/locations", response_model=list[LocationOut])
def read_locations(session: SessionDep, _: AdminDep) -> list[LocationOut]:
    return [LocationOut.model_validate(loc) for loc in list_locations(session)]


@router.post(
    "/locations/{location_id}/devices",
    response_model=DeviceCreated,
    status_code=status.HTTP_201_CREATED,
)
def add_device(
    location_id: str, body: DeviceIn, session: SessionDep, settings: SettingsDep, _: AdminDep
) -> DeviceCreated:
    device, code = register_device(
        session,
        location_id=location_id,
        name=body.name,
        order_number_start=body.order_number_start,
        order_number_end=body.order_number_end,
        pairing_ttl=_ttl(settings),
    )
    session.commit()
    return DeviceCreated(
        device=DeviceOut.of(device), pairing_code=code.code, expires_at=code.expires_at
    )


@router.get("/locations/{location_id}/devices", response_model=list[DeviceOut])
def read_devices(location_id: str, session: SessionDep, _: AdminDep) -> list[DeviceOut]:
    return [DeviceOut.of(d) for d in list_devices(session, location_id)]


@router.post("/devices/{device_id}/pairing-code", response_model=PairingCodeOut)
def new_pairing_code(
    device_id: str, session: SessionDep, settings: SettingsDep, _: AdminDep
) -> PairingCodeOut:
    code = issue_pairing_code(session, get_device(session, device_id), ttl=_ttl(settings))
    session.commit()
    return PairingCodeOut(pairing_code=code.code, expires_at=code.expires_at)


@router.post("/devices/{device_id}/revoke", response_model=DeviceOut)
def revoke(device_id: str, session: SessionDep, _: AdminDep) -> DeviceOut:
    device = revoke_device(session, device_id)
    session.commit()
    return DeviceOut.of(device)


@router.post(
    "/locations/{location_id}/staff", response_model=StaffOut, status_code=status.HTTP_201_CREATED
)
def add_staff(location_id: str, body: StaffIn, session: SessionDep, _: AdminDep) -> StaffOut:
    person = create_staff(
        session, location_id=location_id, name=body.name, role=body.role, pin=body.pin
    )
    session.commit()
    return StaffOut.model_validate(person)


@router.get("/locations/{location_id}/staff", response_model=list[StaffOut])
def read_staff(
    location_id: str, session: SessionDep, _: AdminDep, include_inactive: bool = False
) -> list[StaffOut]:
    people = list_staff(session, location_id, include_inactive=include_inactive)
    return [StaffOut.model_validate(p) for p in people]


@router.post("/staff/{staff_id}/pin", response_model=StaffOut)
def change_pin(staff_id: str, body: PinIn, session: SessionDep, _: AdminDep) -> StaffOut:
    person = set_pin(session, staff_id, body.pin)
    session.commit()
    return StaffOut.model_validate(person)


@router.post("/staff/{staff_id}/deactivate", response_model=StaffOut)
def deactivate(staff_id: str, session: SessionDep, _: AdminDep) -> StaffOut:
    person = deactivate_staff(session, staff_id)
    session.commit()
    return StaffOut.model_validate(person)


@router.post(
    "/locations/{location_id}/tables", response_model=TableOut, status_code=status.HTTP_201_CREATED
)
def add_table(location_id: str, body: TableIn, session: SessionDep, _: AdminDep) -> TableOut:
    table = create_table(
        session, location_id=location_id, label=body.label, area=body.area, seats=body.seats
    )
    session.commit()
    return TableOut.model_validate(table)


@router.get("/locations/{location_id}/tables", response_model=list[TableOut])
def read_tables(location_id: str, session: SessionDep, _: AdminDep) -> list[TableOut]:
    return [TableOut.model_validate(t) for t in list_tables(session, location_id)]


@router.patch("/tables/{table_id}", response_model=TableOut)
def change_table(table_id: str, body: TablePatch, session: SessionDep, _: AdminDep) -> TableOut:
    fields = body.model_dump(exclude_unset=True)
    if fields.get("label") is None:
        fields.pop("label", None)
    table = update_table(session, table_id, fields)
    session.commit()
    return TableOut.model_validate(table)


@router.delete("/tables/{table_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_table(table_id: str, session: SessionDep, _: AdminDep) -> Response:
    """Remove a table: its QR code stops working. Past orders keep the label."""
    delete_table(session, table_id)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/locations/{location_id}/customers", response_model=list[CustomerOut])
def read_customers(
    location_id: str,
    session: SessionDep,
    _: AdminDep,
    search: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[CustomerOut]:
    """This venue's customers, the most recent to order first; ``search`` matches part of
    a name, phone number or email."""
    return [
        CustomerOut.of(c) for c in list_customers(session, location_id, search=search, limit=limit)
    ]


@router.get("/customers/{customer_id}/orders", response_model=list[OrderSummary])
def read_customer_orders(
    customer_id: str, session: SessionDep, _: AdminDep, location_id: str | None = None
) -> list[OrderSummary]:
    """One customer's orders, newest first; with ``location_id``, only those placed there."""
    orders = customer_orders(session, customer_id, location_id=location_id)
    return [OrderSummary.of(view) for view in order_views(session, orders)]


@router.post("/locations/{location_id}/campaigns", response_model=CampaignResultOut)
def send_campaign_route(
    location_id: str,
    body: CampaignIn,
    session: SessionDep,
    settings: SettingsDep,
    _: AdminDep,
) -> CampaignResultOut:
    """Send an SMS or email campaign to the location's opted-in customers. Uses the no-op
    log sender unless the venue configured a real Twilio/SendGrid adapter."""
    sender = make_sender(settings, body.channel)
    result = send_campaign(
        session,
        location_id=location_id,
        channel=body.channel,
        body=body.body,
        subject=body.subject,
        sender=sender,
        limit=body.limit,
        dry_run=body.dry_run,
    )
    return CampaignResultOut(
        channel=result.channel,
        total=result.total,
        sent=result.sent,
        failed=result.failed,
        skipped=result.skipped,
        results=[
            SendResultOut(
                to=r.to,
                status=r.status,
                detail=r.detail,
                external_ref=r.external_ref,
                customer_id=r.customer_id,
            )
            for r in result.results
        ],
    )
