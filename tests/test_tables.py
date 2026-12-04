"""Dine-in tables: the back-office layout, the till's floor view, and QR ordering at the
table."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from support import (
    ADMIN_TOKEN,
    TILL_TOKEN,
    CapturePrinter,
    DownPrinter,
    Venue,
    api,
    auth,
    cmd,
    make_engine,
    order_body,
    seed_venue,
)
from void_pos.ids import new_ulid
from void_pos.models import Order

Ctx = tuple[TestClient, Venue, Session, Engine]

ADMIN = auth(ADMIN_TOKEN)
TILL = auth(TILL_TOKEN)


@pytest.fixture
def ctx() -> Iterator[Ctx]:
    engine = make_engine()
    with Session(engine) as s:
        venue = seed_venue(s)
        with api(engine) as client:
            yield client, venue, s, engine


def add_table(client: TestClient, venue: Venue, label: str, **extra: Any) -> Any:
    return client.post(
        f"/admin/locations/{venue.location_id}/tables",
        json={"label": label, **extra},
        headers=ADMIN,
    )


def line(venue: Venue) -> dict[str, Any]:
    return {
        "id": new_ulid(), "menu_item_id": venue.item_id, "quantity": 1,
        "name_snapshot": "Masala Dosa", "unit_price_cents": 1850, "category_snapshot": "Mains",
    }


def order_from_table(client: TestClient, venue: Venue, table_id: str | None, **over: Any) -> Any:
    body = {
        "order_id": new_ulid(),
        "customer": {"name": "Ada", "phone": "+61400000001"},
        "fulfillment": "dine_in",
        "lines": [line(venue)],
        **over,
    }
    if table_id is not None:
        body["table_id"] = table_id
    return client.post(f"/online/locations/{venue.location_id}/orders", json=body)


# --- the layout ---------------------------------------------------------------------


def test_tables_are_listed_area_by_area_in_number_order(ctx: Ctx) -> None:
    client, venue, _, _ = ctx
    for label, area in [("10", "Inside"), ("2", "Inside"), ("Bar 1", None), ("P1", "Patio")]:
        assert add_table(client, venue, label, area=area, seats=4).status_code == 201
    listed = client.get(f"/admin/locations/{venue.location_id}/tables", headers=ADMIN).json()
    assert [(t["area"], t["label"]) for t in listed] == [
        ("Inside", "2"), ("Inside", "10"), ("Patio", "P1"), (None, "Bar 1"),
    ]
    assert listed[0]["seats"] == 4 and len(listed[0]["id"]) == 26


def test_a_label_is_used_once_per_venue_whatever_the_case(ctx: Ctx) -> None:
    client, venue, _, _ = ctx
    assert add_table(client, venue, "Patio 3").status_code == 201
    clash = add_table(client, venue, " patio  3 ")
    assert (clash.status_code, clash.json()["code"]) == (409, "table_exists")
    assert add_table(client, venue, "   ").status_code == 422


def test_a_table_can_be_changed_and_removed(ctx: Ctx) -> None:
    client, venue, _, _ = ctx
    one = add_table(client, venue, "1", area="Inside", seats=2).json()
    add_table(client, venue, "2")
    moved = client.patch(f"/admin/tables/{one['id']}", json={"area": "", "seats": 6}, headers=ADMIN)
    assert moved.status_code == 200, moved.text
    assert (moved.json()["label"], moved.json()["area"], moved.json()["seats"]) == ("1", None, 6)
    clash = client.patch(f"/admin/tables/{one['id']}", json={"label": "2"}, headers=ADMIN)
    assert clash.status_code == 409
    assert client.delete(f"/admin/tables/{one['id']}", headers=ADMIN).status_code == 204
    assert client.delete(f"/admin/tables/{one['id']}", headers=ADMIN).status_code == 404
    left = client.get(f"/admin/locations/{venue.location_id}/tables", headers=ADMIN).json()
    assert [t["label"] for t in left] == ["2"]


def test_the_layout_is_admin_only(ctx: Ctx) -> None:
    client, venue, _, _ = ctx
    assert add_table(client, venue, "1").status_code == 201
    as_till = client.post(
        f"/admin/locations/{venue.location_id}/tables", json={"label": "9"}, headers=TILL
    )
    assert as_till.status_code in (401, 403)
    assert client.get(f"/locations/{venue.location_id}/tables").status_code == 401


# --- the till's floor view ----------------------------------------------------------


def test_the_floor_shows_what_is_open_at_each_table(ctx: Ctx) -> None:
    client, venue, _, _ = ctx
    add_table(client, venue, "1")
    add_table(client, venue, "Patio 3")
    placed = client.post(
        "/orders",
        json=order_body(venue, seq=1, fulfillment="dine_in", table_label="patio 3"),
        headers=TILL,
    )
    assert placed.status_code == 200, placed.text
    floor = client.get(f"/locations/{venue.location_id}/tables", headers=TILL).json()
    by_label = {t["label"]: t for t in floor}
    assert by_label["1"]["orders"] == []
    (seated,) = by_label["Patio 3"]["orders"]
    assert seated["id"] == placed.json()["id"] and seated["balance_cents"] > 0

    paid = client.post(
        f"/orders/{seated['id']}/pay",
        json={**cmd(2), "payment_id": new_ulid(), "method": "cash"},
        headers=TILL,
    )
    assert paid.status_code == 200, paid.text
    floor = client.get(f"/locations/{venue.location_id}/tables", headers=TILL).json()
    assert all(t["orders"] == [] for t in floor)  # paid: the table is free again


# --- QR ordering at the table -------------------------------------------------------


def test_a_table_code_opens_the_storefront_at_that_table(ctx: Ctx) -> None:
    client, venue, _, _ = ctx
    table = add_table(client, venue, "7", area="Patio").json()
    plain = client.get(f"/online/locations/{venue.location_id}").json()
    assert plain["table"] is None
    seated = client.get(f"/online/locations/{venue.location_id}", params={"table": table["id"]})
    assert seated.json()["table"] == {"id": table["id"], "label": "7", "area": "Patio"}
    gone = client.get(f"/online/locations/{venue.location_id}", params={"table": new_ulid()})
    assert (gone.status_code, gone.json()["code"]) == (404, "table_not_found")


def test_an_order_from_a_table_goes_straight_to_the_kitchen(ctx: Ctx) -> None:
    client, venue, s, _ = ctx
    table = add_table(client, venue, "7").json()
    r = order_from_table(client, venue, table["id"])
    assert r.status_code == 200, r.text
    order = r.json()["order"]
    stored = s.get(Order, order["id"])
    assert stored is not None
    assert (stored.channel, stored.fulfillment, stored.table_label) == ("qr", "dine_in", "7")
    assert order["state"] == "sent" and order["balance_cents"] == 1850

    (ticket,) = client.get(f"/locations/{venue.location_id}/kitchen", headers=TILL).json()
    assert (ticket["order_id"], ticket["table_label"], ticket["channel"]) == (order["id"], "7", "qr")
    (seated,) = client.get(f"/locations/{venue.location_id}/tables", headers=TILL).json()
    assert [o["id"] for o in seated["orders"]] == [order["id"]]
    # The customer's page can read it back, and a resend places nothing new.
    assert client.get(f"/online/orders/{order['id']}").status_code == 200
    again = order_from_table(client, venue, table["id"], order_id=order["id"])
    assert again.json()["order"]["replayed"] is True
    assert len(client.get(f"/locations/{venue.location_id}/kitchen", headers=TILL).json()) == 1


def test_the_table_and_dine_in_go_together(ctx: Ctx) -> None:
    client, venue, _, _ = ctx
    table = add_table(client, venue, "7").json()
    no_table = order_from_table(client, venue, None)
    assert (no_table.status_code, no_table.json()["code"]) == (422, "table_required")
    pickup = order_from_table(client, venue, table["id"], fulfillment="pickup")
    assert (pickup.status_code, pickup.json()["code"]) == (422, "table_required")
    removed = add_table(client, venue, "8").json()
    client.delete(f"/admin/tables/{removed['id']}", headers=ADMIN)
    gone = order_from_table(client, venue, removed["id"])
    assert (gone.status_code, gone.json()["code"]) == (404, "table_not_found")


def test_another_venues_table_code_is_refused(ctx: Ctx) -> None:
    client, venue, s, _ = ctx
    other = seed_venue(s, location_name="Elsewhere", token="other-till-token-for-tests")
    theirs = add_table(client, other, "1").json()
    r = order_from_table(client, venue, theirs["id"])
    assert (r.status_code, r.json()["code"]) == (404, "table_not_found")


def test_a_table_order_prints_on_the_kitchen_printer() -> None:
    engine = make_engine()
    printer = CapturePrinter()
    with Session(engine) as s:
        venue = seed_venue(s)
        with api(engine, printer=printer) as client:
            table = add_table(client, venue, "7").json()
            r = order_from_table(client, venue, table["id"])
            assert r.status_code == 200, r.text
            assert r.json()["order"]["state"] == "sent" and printer.jobs == 1


def test_a_table_order_is_kept_when_the_printer_is_down() -> None:
    engine = make_engine()
    with Session(engine) as s:
        venue = seed_venue(s)
        with api(engine, printer=DownPrinter()) as client:
            table = add_table(client, venue, "7").json()
            r = order_from_table(client, venue, table["id"])
            assert r.status_code == 200, r.text
            # Placed but not sent: the till lists it with lines waiting for the kitchen.
            assert r.json()["order"]["state"] == "open"
            (waiting,) = client.get(
                f"/locations/{venue.location_id}/orders", headers=TILL
            ).json()
            assert waiting["id"] == r.json()["order"]["id"] and waiting["unsent_lines"] > 0


def test_tables_are_in_the_export(ctx: Ctx) -> None:
    client, venue, _, _ = ctx
    table = add_table(client, venue, "7", area="Patio", seats=4).json()
    bundle = client.get(f"/export/{venue.location_id}", headers=ADMIN).json()
    assert bundle["tables"] == [{"id": table["id"], "label": "7", "area": "Patio", "seats": 4}]
