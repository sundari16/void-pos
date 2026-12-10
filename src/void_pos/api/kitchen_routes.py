"""Kitchen stations: setting them up (admin), and the per-station kitchen screen (tills).

With no station set up nothing here changes how the kitchen works; the screen routes just
return nothing.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from ..aggregators.manual import delivery_apps_for
from ..commands import Command
from ..printing import Rasterizer
from ..stations import (
    create_station,
    delete_station,
    get_station,
    list_stations,
    print_test_page,
    set_category_station,
    station_categories,
    update_station,
)
from ..stations.screen import mark_station_ready, station_queue
from .auth import AdminDep, DeviceDep, PrincipalDep
from .deps import get_rasterizer, get_session
from .kitchen_schemas import (
    CategoryAssignIn,
    StationCategoryOut,
    StationIn,
    StationOut,
    StationPatch,
    StationsOut,
    TestPageOut,
)
from .schemas import KitchenTicketOut, ReadyRequest, ReadyResponse

router = APIRouter()

SessionDep = Annotated[Session, Depends(get_session)]
RasterizerDep = Annotated[Rasterizer | None, Depends(get_rasterizer)]


def _overview(session: Session, location_id: str) -> StationsOut:
    return StationsOut(
        stations=[StationOut.of(s) for s in list_stations(session, location_id)],
        categories=[StationCategoryOut.of(c) for c in station_categories(session, location_id)],
    )


@router.get("/admin/locations/{location_id}/kitchen-stations", response_model=StationsOut, tags=["kitchen"])
def read_stations(location_id: str, session: SessionDep, _: AdminDep) -> StationsOut:
    return _overview(session, location_id)


@router.post(
    "/admin/locations/{location_id}/kitchen-stations",
    response_model=StationOut,
    status_code=status.HTTP_201_CREATED,
    tags=["kitchen"],
)
def add_station(
    location_id: str, body: StationIn, session: SessionDep, _: AdminDep
) -> StationOut:
    station = create_station(
        session,
        location_id=location_id,
        name=body.name,
        printer_host=body.printer_host,
        printer_port=body.printer_port,
        is_default=body.is_default,
    )
    session.commit()
    return StationOut.of(station)


@router.patch("/admin/kitchen-stations/{station_id}", response_model=StationOut, tags=["kitchen"])
def change_station(
    station_id: str, body: StationPatch, session: SessionDep, _: AdminDep
) -> StationOut:
    station = update_station(session, station_id, body.model_dump(exclude_unset=True))
    session.commit()
    return StationOut.of(station)


@router.delete(
    "/admin/kitchen-stations/{station_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["kitchen"]
)
def remove_station(station_id: str, session: SessionDep, _: AdminDep) -> None:
    delete_station(session, station_id)
    session.commit()


@router.put(
    "/admin/locations/{location_id}/kitchen-station-categories",
    response_model=StationsOut,
    tags=["kitchen"],
)
def assign_category(
    location_id: str, body: CategoryAssignIn, session: SessionDep, _: AdminDep
) -> StationsOut:
    set_category_station(session, location_id, body.category, body.station_id)
    session.commit()
    return _overview(session, location_id)


@router.post(
    "/admin/kitchen-stations/{station_id}/print-test", response_model=TestPageOut, tags=["kitchen"]
)
def print_test(
    station_id: str, session: SessionDep, rasterizer: RasterizerDep, _: AdminDep
) -> TestPageOut:
    station = get_station(session, station_id)
    return TestPageOut(station_id=station.id, ticket_bytes=print_test_page(station, rasterizer))


@router.get(
    "/locations/{location_id}/kitchen/stations", response_model=list[StationOut], tags=["kitchen"]
)
def read_screen_stations(
    location_id: str, session: SessionDep, principal: PrincipalDep
) -> list[StationOut]:
    """The stations a kitchen screen can pick from; empty when the venue has none."""
    principal.require_location(location_id)
    return [StationOut.of(s) for s in list_stations(session, location_id)]


@router.get(
    "/locations/{location_id}/kitchen/stations/{station_id}",
    response_model=list[KitchenTicketOut],
    tags=["kitchen"],
)
def read_station_kitchen(
    location_id: str, station_id: str, session: SessionDep, principal: PrincipalDep
) -> list[KitchenTicketOut]:
    """The kitchen screen for one station: only its lines."""
    principal.require_location(location_id)
    tickets = station_queue(session, location_id, station_id)
    apps = delivery_apps_for(session, [t.order.id for t in tickets])
    return [KitchenTicketOut.of(t, apps.get(t.order.id)) for t in tickets]


@router.post(
    "/orders/{order_id}/stations/{station_id}/ready", response_model=ReadyResponse, tags=["kitchen"]
)
def station_ready(
    order_id: str, station_id: str, body: ReadyRequest, session: SessionDep, device: DeviceDep
) -> ReadyResponse:
    """A station finished its part of this order; the other stations keep theirs."""
    outcome = mark_station_ready(
        session,
        device,
        order_id,
        station_id,
        Command(event_id=body.event_id, seq=body.seq, occurred_at=body.occurred_at),
    )
    session.commit()
    return ReadyResponse(
        order_id=order_id, lines_ready=outcome.lines_ready, replayed=outcome.replayed
    )
