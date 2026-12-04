from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy.orm import Session

from support import make_engine, seed_venue
from void_pos.crm import customer_orders, normalize_phone, upsert_customer
from void_pos.errors import InvalidRequest
from void_pos.ids import new_ulid
from void_pos.models import Order


def test_phone_normalisation() -> None:
    assert normalize_phone("+61 400 000 000") == "+61400000000"
    assert normalize_phone("(07) 3000-1234") == "0730001234"
    assert normalize_phone("") is None
    assert normalize_phone(None) is None


def test_a_returning_customer_is_matched_by_phone() -> None:
    engine = make_engine()
    with Session(engine) as s:
        venue = seed_venue(s)
        first = upsert_customer(
            s, org_id=venue.org_id, location_id=venue.location_id,
            name="Ada", phone="+61 400 000 000", email=None, marketing_opt_in=True,
        )
        again = upsert_customer(
            s, org_id=venue.org_id, location_id=venue.location_id,
            name="Ada L.", phone="+61-400-000-000", email="ada@x.io",
            marketing_opt_in=False,
        )
        assert again.id == first.id  # same record, matched on the normalised phone
        assert again.name == "Ada L." and again.email == "ada@x.io"
        assert again.marketing_opt_in is False  # latest consent wins


def test_match_by_email_when_no_phone() -> None:
    engine = make_engine()
    with Session(engine) as s:
        venue = seed_venue(s)
        a = upsert_customer(
            s, org_id=venue.org_id, location_id=venue.location_id,
            name="Bo", phone=None, email="BO@Example.com", marketing_opt_in=False,
        )
        b = upsert_customer(
            s, org_id=venue.org_id, location_id=venue.location_id,
            name="Bo", phone=None, email="bo@example.com", marketing_opt_in=False,
        )
        assert a.id == b.id  # email is matched case-insensitively


def test_a_contact_detail_is_required() -> None:
    engine = make_engine()
    with Session(engine) as s:
        venue = seed_venue(s)
        with pytest.raises(InvalidRequest):
            upsert_customer(
                s, org_id=venue.org_id, location_id=venue.location_id,
                name="No Contact", phone=None, email=None, marketing_opt_in=False,
            )


def test_history_is_newest_first() -> None:
    engine = make_engine()
    with Session(engine) as s:
        venue = seed_venue(s)
        customer = upsert_customer(
            s, org_id=venue.org_id, location_id=venue.location_id,
            name="Ada", phone="+61400000000", email=None, marketing_opt_in=False,
        )
        ids = [new_ulid(), new_ulid(), new_ulid()]  # ULIDs sort in mint order
        for i, oid in enumerate(ids):
            s.add(
                Order(
                    id=oid, location_id=venue.location_id, device_id=venue.device_id,
                    customer_id=customer.id, order_number=5000 + i, business_date=date(2026, 11, 19),
                    channel="web", fulfillment="pickup", state="open",
                )
            )
        s.commit()
        history = customer_orders(s, customer.id)
        assert [o.id for o in history] == list(reversed(ids))


# --- the back office's customer list -------------------------------------------------


def _web_order(client, venue, *, name: str, phone: str):  # type: ignore[no-untyped-def]
    return client.post(
        f"/online/locations/{venue.location_id}/orders",
        json={
            "order_id": new_ulid(),
            "customer": {"name": name, "phone": phone},
            "fulfillment": "pickup",
            "lines": [{
                "id": new_ulid(), "menu_item_id": venue.item_id, "quantity": 1,
                "name_snapshot": "Masala Dosa", "unit_price_cents": 1850,
                "category_snapshot": "Mains",
            }],
        },
    )


def test_the_back_office_lists_customers_with_their_orders() -> None:
    from support import ADMIN_TOKEN, TILL_TOKEN, api, auth

    engine = make_engine()
    with Session(engine) as s:
        venue = seed_venue(s)
        with api(engine) as client:
            for _ in range(2):
                assert _web_order(client, venue, name="Ada", phone="+61 400 000 001").status_code == 200
            assert _web_order(client, venue, name="Bo Chen", phone="0400 000 002").status_code == 200
            admin = auth(ADMIN_TOKEN)
            url = f"/admin/locations/{venue.location_id}/customers"

            listed = client.get(url, headers=admin).json()
            assert {(c["name"], c["orders"]) for c in listed} == {("Ada", 2), ("Bo Chen", 1)}
            assert all(c["last_order_date"] and c["loyalty_balance"] == 0 for c in listed)

            by_name = client.get(url, params={"search": "chen"}, headers=admin).json()
            assert [c["name"] for c in by_name] == ["Bo Chen"]
            by_phone = client.get(url, params={"search": "0400 000 001"}, headers=admin).json()
            assert [c["name"] for c in by_phone] == ["Ada"]
            assert client.get(url, params={"search": "nobody"}, headers=admin).json() == []

            ada = by_phone[0]
            history = client.get(f"/admin/customers/{ada['id']}/orders", headers=admin).json()
            assert len(history) == 2 and all(o["total_cents"] == 1850 for o in history)

            # Customers are the owner's to see, not a till's and not the public's.
            assert client.get(url, headers=auth(TILL_TOKEN)).status_code in (401, 403)
            assert client.get(url).status_code == 401


def test_a_venues_customer_list_is_its_own_within_the_org() -> None:
    from support import ADMIN_TOKEN, api, auth
    from void_pos.models import Location, MenuItem

    engine = make_engine()
    with Session(engine) as s:
        venue = seed_venue(s)
        other = Location(org_id=venue.org_id, name="Test kitchen")  # same org, another venue
        s.add(other)
        s.flush()
        other_item = MenuItem(location_id=other.id, name="Masala Dosa", base_price_cents=1850)
        s.add(other_item)
        s.commit()
        elsewhere = type(venue)(venue.org_id, other.id, venue.device_id, other_item.id, venue.token)
        with api(engine) as client:
            assert _web_order(client, venue, name="Ada", phone="0400 000 001").status_code == 200
            assert _web_order(client, elsewhere, name="Ada", phone="0400 000 001").status_code == 200
            assert _web_order(client, elsewhere, name="Tess", phone="0400 000 009").status_code == 200
            admin = auth(ADMIN_TOKEN)

            here = client.get(f"/admin/locations/{venue.location_id}/customers", headers=admin).json()
            assert [(c["name"], c["orders"]) for c in here] == [("Ada", 1)]  # not Tess, not 2
            there = client.get(f"/admin/locations/{other.id}/customers", headers=admin).json()
            assert {(c["name"], c["orders"]) for c in there} == {("Ada", 1), ("Tess", 1)}

            ada = here[0]["id"]
            everywhere = client.get(f"/admin/customers/{ada}/orders", headers=admin).json()
            only_here = client.get(
                f"/admin/customers/{ada}/orders",
                params={"location_id": venue.location_id},
                headers=admin,
            ).json()
            assert (len(everywhere), len(only_here)) == (2, 1)
