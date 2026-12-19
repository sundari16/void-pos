"""Hub mode, upstream side (what a venue's hub box calls) and the hub's own status.

``/hub/bootstrap``, ``/hub/events`` and ``/hub/replicate`` take a hub key (``vhub_...``),
not a till token or the admin token; the key decides the venue, never the request. Key
management is admin only."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from ..errors import Unauthorized
from ..hub import (
    authenticate_hub_key,
    build_bootstrap,
    events_after,
    hub_status,
    issue_hub_key,
    list_hub_keys,
    replicate,
    revoke_hub_key,
)
from ..models import HubKey
from .auth import AdminDep
from .deps import get_session
from .hub_schemas import (
    HubEventsOut,
    HubKeyCreated,
    HubKeyIn,
    HubKeyOut,
    ReplicateRequest,
    ReplicateResponse,
)
from .schemas import Ack

router = APIRouter(tags=["hub"])
SessionDep = Annotated[Session, Depends(get_session)]
_bearer = HTTPBearer(auto_error=False, description="A hub key (vhub_...)")


def get_hub_key(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    session: SessionDep,
) -> HubKey:
    token = credentials.credentials if credentials is not None else ""
    row = authenticate_hub_key(session, token) if token else None
    if row is None:
        raise Unauthorized("that hub key isn't valid or has been revoked", code="invalid_hub_key")
    session.commit()  # record when it was last used
    return row


HubKeyDep = Annotated[HubKey, Depends(get_hub_key)]


@router.post("/admin/locations/{location_id}/hub-keys", response_model=HubKeyCreated, status_code=201)
def create_hub_key(location_id: str, body: HubKeyIn, session: SessionDep, _: AdminDep) -> HubKeyCreated:
    row, key = issue_hub_key(session, location_id=location_id, name=body.name)
    session.commit()
    return HubKeyCreated(**HubKeyOut.of(row).model_dump(), key=key)


@router.get("/admin/locations/{location_id}/hub-keys", response_model=list[HubKeyOut])
def get_hub_keys(location_id: str, session: SessionDep, _: AdminDep) -> list[HubKeyOut]:
    return [HubKeyOut.of(r) for r in list_hub_keys(session, location_id)]


@router.delete("/admin/hub-keys/{key_id}", response_model=HubKeyOut)
def delete_hub_key(key_id: str, session: SessionDep, _: AdminDep) -> HubKeyOut:
    row = revoke_hub_key(session, key_id)
    session.commit()
    return HubKeyOut.of(row)


@router.get("/hub/bootstrap")
def hub_bootstrap(session: SessionDep, key: HubKeyDep, cursor: str | None = None) -> dict[str, Any]:
    return build_bootstrap(session, key.location_id, cursor=cursor)


@router.get("/hub/events", response_model=HubEventsOut)
def hub_events(
    session: SessionDep,
    key: HubKeyDep,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
    since: date | None = None,
) -> HubEventsOut:
    page = events_after(session, location_id=key.location_id, cursor=cursor, limit=limit, since=since)
    session.commit()  # keep the sync positions handed out
    return HubEventsOut(**page)


@router.post("/hub/replicate", response_model=ReplicateResponse)
def hub_replicate(body: ReplicateRequest, session: SessionDep, key: HubKeyDep) -> ReplicateResponse:
    results = replicate(session, [e.model_dump() for e in body.events], key=key)
    session.commit()
    return ReplicateResponse(
        acks=[Ack(event_id=r.event_id, status=r.status, detail=r.detail, code=r.code) for r in results]
    )


@router.get("/hub/status")
def hub_status_route(session: SessionDep, _: AdminDep) -> dict[str, Any]:
    """On a hub box: last pull and push, and how many events are waiting to go upstream."""
    return hub_status(session)
