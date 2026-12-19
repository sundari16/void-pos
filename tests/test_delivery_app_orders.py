"""The tablet fallback: a delivery-app order keyed into the till, settled as paid by the
platform."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from support import ADMIN_TOKEN, api, auth, cmd, make_engine, order_body, seed_venue
from void_pos.ids import new_ulid


def _place(c: Any, venue: Any, seq: int, number: int, code: str = "UE-7Q2K") -> dict[str, Any]:
    body = order_body(
        venue,
        seq=seq,
        order_number=number,
        channel="aggregator",
        fulfillment="delivery",
        table_label=code,
        customer_note="Sam",
    )
    r = c.post("/orders", json=body, headers=auth(venue.token))
    assert r.status_code == 200, r.text
    return r.json()


def _pay(c: Any, venue: Any, order_id: str, seq: int, code: str, platform: str = "uber_eats") -> Any:
    return c.post(
        f"/orders/{order_id}/pay",
        json={
            **cmd(seq),
            "payment_id": new_ulid(),
            "method": "delivery_app",
            "platform": platform,
            "external_ref": code,
        },
        headers=auth(venue.token),
    )


def _venue() -> tuple[Any, Any]:
    engine = make_engine()
    with Session(engine) as s:
        return engine, seed_venue(s)


def test_order_is_paid_by_the_platform_and_shows_it() -> None:
    engine, venue = _venue()
    with api(engine) as c:
        order = _place(c, venue, 1, 1000)
        r = _pay(c, venue, order["id"], 2, "UE-7Q2K")
        assert r.status_code == 200, r.text
        assert r.json()["provider"] == "uber_eats" and r.json()["order_state"] == "paid"
        assert c.post(
            f"/orders/{order['id']}/send-to-kitchen", json=cmd(3), headers=auth(venue.token)
        ).status_code == 200

        got = c.get(f"/orders/{order['id']}", headers=auth(ADMIN_TOKEN)).json()
        assert got["delivery_app"] == {
            "platform": "uber_eats",
            "label": "Uber Eats",
            "code": "UE-7Q2K",
        }
        kitchen = c.get(f"/locations/{venue.location_id}/kitchen", headers=auth(venue.token)).json()
        assert kitchen[0]["delivery_app"]["label"] == "Uber Eats"
        assert kitchen[0]["customer_note"] == "Sam"

        station = c.post(
            f"/admin/locations/{venue.location_id}/kitchen-stations",
            json={"name": "Curries"},
            headers=auth(ADMIN_TOKEN),
        ).json()
        one_station = c.get(
            f"/locations/{venue.location_id}/kitchen/stations/{station['id']}",
            headers=auth(venue.token),
        ).json()
        assert one_station[0]["delivery_app"]["label"] == "Uber Eats"

        report = c.get(f"/reports/{venue.location_id}/closeout", headers=auth(venue.token)).json()
        assert report["payments_by_provider"] == {"uber_eats": got["total_cents"]}
        assert report["paid_sales_cents"] == got["total_cents"]


def test_same_code_twice_on_a_day_is_refused_but_another_platform_is_fine() -> None:
    engine, venue = _venue()
    with api(engine) as c:
        first = _place(c, venue, 1, 1000)
        assert _pay(c, venue, first["id"], 2, "ABC 12").status_code == 200
        check = c.get(
            f"/locations/{venue.location_id}/delivery-app-orders/check",
            params={"platform": "uber_eats", "code": "abc  12"},
            headers=auth(venue.token),
        )
        assert check.status_code == 409 and check.json()["code"] == "delivery_code_used"
        second = _place(c, venue, 3, 1001)
        dup = _pay(c, venue, second["id"], 4, "abc 12")
        assert dup.status_code == 409 and "already" in dup.json()["detail"]
        assert _pay(c, venue, second["id"], 5, "ABC 12", platform="menulog").status_code == 200
        ok = c.get(
            f"/locations/{venue.location_id}/delivery-app-orders/check",
            params={"platform": "doordash", "code": "ABC 12"},
            headers=auth(venue.token),
        )
        assert ok.status_code == 200


def test_replaying_the_payment_is_not_a_duplicate() -> None:
    engine, venue = _venue()
    with api(engine) as c:
        order = _place(c, venue, 1, 1000)
        body = {
            **cmd(2),
            "payment_id": new_ulid(),
            "method": "delivery_app",
            "platform": "doordash",
            "external_ref": "DD-1",
        }
        assert c.post(f"/orders/{order['id']}/pay", json=body, headers=auth(venue.token)).status_code == 200
        again = c.post(f"/orders/{order['id']}/pay", json=body, headers=auth(venue.token))
        assert again.status_code == 200 and again.json()["replayed"] is True


def test_delivery_app_payment_needs_platform_and_code() -> None:
    engine, venue = _venue()
    with api(engine) as c:
        order = _place(c, venue, 1, 1000)
        r = c.post(
            f"/orders/{order['id']}/pay",
            json={**cmd(2), "payment_id": new_ulid(), "method": "delivery_app"},
            headers=auth(venue.token),
        )
        assert r.status_code == 422
