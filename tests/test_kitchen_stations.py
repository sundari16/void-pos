"""Kitchen stations: setup API, routing of tickets by category, the per-station screen."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from support import (
    ADMIN_TOKEN,
    TAMIL_DOSA,
    Venue,
    api,
    auth,
    cmd,
    make_engine,
    order_body,
    seed_venue,
)
from void_pos.ids import new_ulid
from void_pos.models import MenuItem
from void_pos.printing import PrinterUnavailable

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
        f"/admin/locations/{venue.location_id}/kitchen-stations",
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
        f"/admin/locations/{venue.location_id}/kitchen-stations",
        json={"name": " grill "},
        headers=_admin(),
    )
    assert r.status_code == 409 and r.json()["code"] == "station_exists"


def test_printer_address_is_cleaned_and_default_moves(ctx: Ctx) -> None:
    c, venue, _ = ctx
    _add(c, venue, "Grill")
    bar = _add(c, venue, "Bar")
    r = c.patch(
        f"/admin/kitchen-stations/{bar['id']}",
        json={"printer_host": "10.0.0.6:9200", "is_default": True},
        headers=_admin(),
    )
    assert r.status_code == 200, r.text
    assert r.json()["printer_host"] == "10.0.0.6" and r.json()["printer_port"] == 9200
    listed = c.get(f"/admin/locations/{venue.location_id}/kitchen-stations", headers=_admin()).json()
    assert [s["name"] for s in listed["stations"]] == ["Bar", "Grill"]
    bad = c.patch(
        f"/admin/kitchen-stations/{bar['id']}", json={"printer_host": "not a host!"}, headers=_admin()
    )
    assert bad.status_code == 422


def test_categories_assigned_and_station_removed(ctx: Ctx) -> None:
    c, venue, s = ctx
    s.add(MenuItem(location_id=venue.location_id, name="Lassi", category="Drinks", base_price_cents=500))
    s.commit()
    _add(c, venue, "Grill")
    bar = _add(c, venue, "Bar")
    r = c.put(
        f"/admin/locations/{venue.location_id}/kitchen-station-categories",
        json={"category": "Drinks", "station_id": bar["id"]},
        headers=_admin(),
    )
    assert r.status_code == 200, r.text
    cats = {x["category"]: x["station_id"] for x in r.json()["categories"]}
    assert cats == {"Drinks": bar["id"], "Mains": None}
    gone = c.delete(f"/admin/kitchen-stations/{bar['id']}", headers=_admin())
    assert gone.status_code == 204
    after = c.get(f"/admin/locations/{venue.location_id}/kitchen-stations", headers=_admin()).json()
    assert all(x["station_id"] is None for x in after["categories"])


def test_setup_needs_admin_and_default_cannot_go_while_others_exist(ctx: Ctx) -> None:
    c, venue, _ = ctx
    grill = _add(c, venue, "Grill")
    _add(c, venue, "Bar")
    assert c.get(
        f"/admin/locations/{venue.location_id}/kitchen-stations", headers=auth(venue.token)
    ).status_code in (401, 403)
    r = c.delete(f"/admin/kitchen-stations/{grill['id']}", headers=_admin())
    assert r.status_code == 409 and r.json()["code"] == "default_station_required"


# --- routing -----------------------------------------------------------------------------


class Fake:
    def __init__(self, down: bool = False) -> None:
        self.sent = bytearray()
        self.down = down

    def send(self, data: bytes) -> None:
        if self.down:
            raise PrinterUnavailable("down")
        self.sent += data


@pytest.fixture
def printers(monkeypatch: pytest.MonkeyPatch) -> dict[str, Fake]:
    made: dict[str, Fake] = {}

    def connect(station: Any) -> Fake | None:
        if not station.printer_host:
            return None
        return made.setdefault(station.printer_host, Fake())

    monkeypatch.setattr("void_pos.stations.tickets.connect", connect)
    return made


def _two_item_order(venue: Venue, seq: int, number: int = 1000) -> dict[str, Any]:
    body = order_body(venue, seq=seq, order_number=number)
    lassi = new_ulid()
    body["lines"] += [
        {
            "id": lassi,
            "menu_item_id": venue.item_id,
            "quantity": 1,
            "name_snapshot": "Mango Lassi",
            "unit_price_cents": 600,
            "category_snapshot": "Drinks",
        },
        {"id": new_ulid(), "parent_line_id": lassi, "name_snapshot": "No ice", "unit_price_cents": 0},
    ]
    return body


def _setup(c: TestClient, venue: Venue) -> tuple[dict[str, Any], dict[str, Any]]:
    grill = _add(c, venue, "Grill", printer_host="grill.local")
    bar = _add(c, venue, "Bar", printer_host="bar.local")
    c.put(
        f"/admin/locations/{venue.location_id}/kitchen-station-categories",
        json={"category": "drinks", "station_id": bar["id"]},
        headers=_admin(),
    )
    return grill, bar


def _place_send(c: TestClient, venue: Venue, seq: int = 1) -> tuple[str, Any]:
    body = _two_item_order(venue, seq)
    assert c.post("/orders", json=body, headers=auth(venue.token)).status_code == 200
    r = c.post(f"/orders/{body['order_id']}/send-to-kitchen", json=cmd(seq + 1), headers=auth(venue.token))
    return str(body["order_id"]), r


def test_send_prints_one_ticket_per_station_with_modifiers_following(
    ctx: Ctx, printers: dict[str, Fake]
) -> None:
    c, venue, _ = ctx
    _setup(c, venue)
    _, r = _place_send(c, venue)
    assert r.status_code == 200, r.text
    assert "unprinted_stations" not in r.json()
    grill, bar = bytes(printers["grill.local"].sent), bytes(printers["bar.local"].sent)
    assert b"GRILL" in grill and b"Extra hot" in grill and b"Lassi" not in grill
    assert b"BAR" in bar and b"Mango Lassi" in bar and b"No ice" in bar and b"Extra hot" not in bar


def test_a_down_printer_does_not_block_the_others_or_lose_the_order(
    ctx: Ctx, printers: dict[str, Fake]
) -> None:
    c, venue, _ = ctx
    _setup(c, venue)
    printers["bar.local"] = Fake(down=True)
    order_id, r = _place_send(c, venue)
    assert r.status_code == 200, r.text
    assert r.json()["unprinted_stations"] == ["Bar"] and r.json()["printed"] is True
    assert b"GRILL" in bytes(printers["grill.local"].sent)
    state = c.get(f"/orders/{order_id}", headers=auth(venue.token)).json()
    assert state["state"] == "sent"


def test_every_printer_down_fails_like_one_printer_does(
    ctx: Ctx, printers: dict[str, Fake]
) -> None:
    c, venue, _ = ctx
    _setup(c, venue)
    printers["bar.local"] = Fake(down=True)
    printers["grill.local"] = Fake(down=True)
    order_id, r = _place_send(c, venue)
    assert r.status_code == 503
    assert r.json()["code"] == "station_printer_unavailable"
    assert c.get(f"/orders/{order_id}", headers=auth(venue.token)).json()["state"] == "open"


def test_a_station_without_a_printer_is_screen_only(ctx: Ctx, printers: dict[str, Fake]) -> None:
    c, venue, _ = ctx
    _add(c, venue, "Grill", printer_host="grill.local")
    _add(c, venue, "Bar")  # no printer
    bar = c.get(f"/admin/locations/{venue.location_id}/kitchen-stations", headers=_admin()).json()
    bar_id = next(s["id"] for s in bar["stations"] if s["name"] == "Bar")
    c.put(
        f"/admin/locations/{venue.location_id}/kitchen-station-categories",
        json={"category": "Drinks", "station_id": bar_id},
        headers=_admin(),
    )
    _, r = _place_send(c, venue)
    assert r.status_code == 200 and "unprinted_stations" not in r.json()
    assert list(printers) == ["grill.local"]


def test_void_and_removed_items_route_by_station(ctx: Ctx, printers: dict[str, Fake]) -> None:
    c, venue, _ = ctx
    _setup(c, venue)
    order_id, _ = _place_send(c, venue)
    for p in printers.values():
        p.sent.clear()
    v = c.post(
        f"/orders/{order_id}/void", json={**cmd(3), "reason": "Left"}, headers=auth(venue.token)
    )
    assert v.status_code == 200, v.text
    assert b"VOID" in bytes(printers["grill.local"].sent) and b"GRILL" in bytes(printers["grill.local"].sent)
    assert b"VOID" in bytes(printers["bar.local"].sent)


def test_station_screen_shows_only_its_lines_and_done_is_per_station(
    ctx: Ctx, printers: dict[str, Fake]
) -> None:
    c, venue, _ = ctx
    grill, bar = _setup(c, venue)
    order_id, _ = _place_send(c, venue)
    h = auth(venue.token)
    g = c.get(f"/locations/{venue.location_id}/kitchen/stations/{grill['id']}", headers=h).json()
    b = c.get(f"/locations/{venue.location_id}/kitchen/stations/{bar['id']}", headers=h).json()
    assert [x["name"] for x in g[0]["lines"]] == [TAMIL_DOSA]
    assert [x["name"] for x in b[0]["lines"]] == ["Mango Lassi"]
    assert len(c.get(f"/locations/{venue.location_id}/kitchen", headers=h).json()[0]["lines"]) == 2
    done = c.post(f"/orders/{order_id}/stations/{bar['id']}/ready", json=cmd(4), headers=h)
    assert done.status_code == 200 and done.json()["lines_ready"] == 2
    assert c.get(f"/locations/{venue.location_id}/kitchen/stations/{bar['id']}", headers=h).json() == []
    assert len(c.get(f"/locations/{venue.location_id}/kitchen/stations/{grill['id']}", headers=h).json()) == 1
    stations = c.get(f"/locations/{venue.location_id}/kitchen/stations", headers=h).json()
    assert [s["name"] for s in stations] == ["Grill", "Bar"]


def test_print_test_page(ctx: Ctx, printers: dict[str, Fake]) -> None:
    c, venue, _ = ctx
    grill, _ = _setup(c, venue)[0], None
    r = c.post(f"/admin/kitchen-stations/{grill['id']}/print-test", headers=_admin())
    assert r.status_code == 200 and b"GRILL" in bytes(printers["grill.local"].sent)
    none = _add(c, venue, "Pass")
    r2 = c.post(f"/admin/kitchen-stations/{none['id']}/print-test", headers=_admin())
    assert r2.status_code == 503 and r2.json()["code"] == "no_printer"


def test_root_line_walks_any_depth() -> None:
    from void_pos.models import OrderLine
    from void_pos.stations import root_line

    a, b, d = (OrderLine(id=x) for x in "abd")
    b.parent_line_id, d.parent_line_id = "a", "b"
    assert root_line(d, {"a": a, "b": b, "d": d}) is a


def test_cli_print_test_for_a_station(
    ctx: Ctx, printers: dict[str, Fake], capsys: pytest.CaptureFixture[str]
) -> None:
    import argparse

    from void_pos.cli import print_station_test

    c, venue, s = ctx
    _add(c, venue, "Grill", printer_host="grill.local")
    args = argparse.Namespace(station="grill", location=None, font=None)
    s.expire_all()
    assert "Sent" in print_station_test(s, args)
    assert b"GRILL" in bytes(printers["grill.local"].sent)
    with pytest.raises(Exception, match="no station called Oven"):
        print_station_test(s, argparse.Namespace(station="Oven", location=venue.location_id, font=None))


def test_a_qr_table_order_prints_per_station(printers: dict[str, Fake]) -> None:
    engine = make_engine()
    with Session(engine) as s:
        venue = seed_venue(s)
    with api(engine) as c:
        _setup(c, venue)
        table = c.post(
            f"/admin/locations/{venue.location_id}/tables", json={"label": "5"}, headers=_admin()
        ).json()
        lines = [
            {
                "id": new_ulid(), "menu_item_id": venue.item_id, "quantity": 1,
                "name_snapshot": name, "unit_price_cents": 900, "category_snapshot": category,
            }
            for name, category in (("Masala Dosa", "Mains"), ("Mango Lassi", "Drinks"))
        ]
        r = c.post(
            f"/online/locations/{venue.location_id}/orders",
            json={
                "order_id": new_ulid(),
                "customer": {"name": "Ada", "phone": "+61400000001"},
                "fulfillment": "dine_in",
                "table_id": table["id"],
                "lines": lines,
            },
        )
        assert r.status_code == 200, r.text
    grill, bar = bytes(printers["grill.local"].sent), bytes(printers["bar.local"].sent)
    assert b"Masala Dosa" in grill and b"Lassi" not in grill and b"Table 5" in grill
    assert b"Mango Lassi" in bar and b"Masala Dosa" not in bar


def test_an_aggregator_order_prints_per_station(printers: dict[str, Fake]) -> None:
    secret = "aggregator-webhook-secret-for-the-test-suite"
    engine = make_engine()
    with Session(engine) as s:
        venue = seed_venue(s)
    with api(engine, aggregator_secret=secret) as c:
        _setup(c, venue)
        payload = {
            "id": "MOCK-2001",
            "display_id": "MCK-1",
            "fulfillment": "delivery",
            "payment_ref": "pi_mock",
            "items": [
                {"name": "Masala Dosa", "quantity": 1, "unit_price_cents": 1850, "category": "Mains",
                 "modifiers": [{"name": "Extra hot", "unit_price_cents": 0}]},
                {"name": "Mango Lassi", "quantity": 2, "unit_price_cents": 600, "category": "Drinks"},
            ],
        }
        r = c.post(
            f"/aggregators/mock/locations/{venue.location_id}/orders",
            json=payload,
            headers={"X-Void-Aggregator-Secret": secret},
        )
        assert r.status_code == 200, r.text
    grill, bar = bytes(printers["grill.local"].sent), bytes(printers["bar.local"].sent)
    assert b"ONLINE" in grill and b"GRILL" in grill and b"Extra hot" in grill
    assert b"Lassi" not in grill
    assert b"ONLINE" in bar and b"BAR" in bar and b"Mango Lassi" in bar and b"Dosa" not in bar
