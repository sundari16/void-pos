"""Kitchen stations: setup API, routing of tickets by category, the per-station screen."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from support import ADMIN_TOKEN, Venue, api, auth, make_engine, seed_venue
from void_pos.models import MenuItem

Ctx = tuple[TestClient, Venue, Session]


@pytest.fixture
def ctx() -> Iterator[Ctx]:
    engine = make_engine()
    with Session(engine) as s:
        venue = seed_venue(s)
        with api(engine) as client:
            yield client, venue, s


def _admin() -> dict[str, str]:
    return auth(ADMIN_TOKEN)


def _add(c: TestClient, venue: Venue, name: str, **extra: Any) -> dict[str, Any]:
    r = c.post(
        f"/locations/{venue.location_id}/kitchen-stations",
        json={"name": name, **extra},
        headers=_admin(),
    )
    assert r.status_code == 201, r.text
    return dict(r.json())


def test_first_station_is_default_and_names_are_unique(ctx: Ctx) -> None:
    c, venue, _ = ctx
    grill = _add(c, venue, "Grill", printer_host="10.0.0.5")
    bar = _add(c, venue, "Bar")
    assert grill["is_default"] and not bar["is_default"]
    assert grill["has_printer"] and not bar["has_printer"]
    r = c.post(
        f"/locations/{venue.location_id}/kitchen-stations",
        json={"name": " grill "},
        headers=_admin(),
    )
    assert r.status_code == 409 and r.json()["code"] == "station_exists"


def test_printer_address_is_cleaned_and_default_moves(ctx: Ctx) -> None:
    c, venue, _ = ctx
    _add(c, venue, "Grill")
    bar = _add(c, venue, "Bar")
    r = c.patch(
        f"/kitchen-stations/{bar['id']}",
        json={"printer_host": "10.0.0.6:9200", "is_default": True},
        headers=_admin(),
    )
    assert r.status_code == 200, r.text
    assert r.json()["printer_host"] == "10.0.0.6" and r.json()["printer_port"] == 9200
    listed = c.get(f"/locations/{venue.location_id}/kitchen-stations", headers=_admin()).json()
    assert [s["name"] for s in listed["stations"]] == ["Bar", "Grill"]
    bad = c.patch(
        f"/kitchen-stations/{bar['id']}", json={"printer_host": "not a host!"}, headers=_admin()
    )
    assert bad.status_code == 422


def test_categories_assigned_and_station_removed(ctx: Ctx) -> None:
    c, venue, s = ctx
    s.add(MenuItem(location_id=venue.location_id, name="Lassi", category="Drinks", base_price_cents=500))
    s.commit()
    _add(c, venue, "Grill")
    bar = _add(c, venue, "Bar")
    r = c.put(
        f"/locations/{venue.location_id}/kitchen-station-categories",
        json={"category": "Drinks", "station_id": bar["id"]},
        headers=_admin(),
    )
    assert r.status_code == 200, r.text
    cats = {x["category"]: x["station_id"] for x in r.json()["categories"]}
    assert cats == {"Drinks": bar["id"], "Mains": None}
    gone = c.delete(f"/kitchen-stations/{bar['id']}", headers=_admin())
    assert gone.status_code == 204
    after = c.get(f"/locations/{venue.location_id}/kitchen-stations", headers=_admin()).json()
    assert all(x["station_id"] is None for x in after["categories"])


def test_setup_needs_admin_and_default_cannot_go_while_others_exist(ctx: Ctx) -> None:
    c, venue, _ = ctx
    grill = _add(c, venue, "Grill")
    _add(c, venue, "Bar")
    assert c.get(
        f"/locations/{venue.location_id}/kitchen-stations", headers=auth(venue.token)
    ).status_code in (401, 403)
    r = c.delete(f"/kitchen-stations/{grill['id']}", headers=_admin())
    assert r.status_code == 409 and r.json()["code"] == "default_station_required"
