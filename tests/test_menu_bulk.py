from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from support import ADMIN_TOKEN, Venue, api, auth, make_engine, seed_venue
from void_pos.menu import create_item, list_changes, list_items

ADMIN = auth(ADMIN_TOKEN)
Ctx = tuple[TestClient, Venue, Session]


@pytest.fixture
def ctx() -> Iterator[Ctx]:
    engine = make_engine()
    with Session(engine) as s:
        venue = seed_venue(s)
        with api(engine) as client:
            yield client, venue, s


def _post(c: TestClient, venue: Venue, ops: list[dict[str, Any]], **extra: Any) -> Any:
    return c.post(
        f"/locations/{venue.location_id}/menu/bulk",
        json={"operations": ops, **extra},
        headers=ADMIN,
    )


def _two_more(s: Session, venue: Venue) -> tuple[str, str]:
    naan = create_item(s, location_id=venue.location_id, name="Garlic Naan", base_price_cents=450)
    lassi = create_item(
        s, location_id=venue.location_id, name="Mango Lassi", base_price_cents=895,
        category="Drinks", tax_rate=0.1,
    )
    s.commit()
    return naan.id, lassi.id


def _by_name(s: Session, venue: Venue) -> dict[str, Any]:
    s.expire_all()
    return {i.name: i for i in list_items(s, venue.location_id)}


def test_a_batch_applies_every_step_in_order(ctx: Ctx) -> None:
    c, venue, s = ctx
    naan, lassi = _two_more(s, venue)
    ids = [venue.item_id, naan, lassi]
    r = _post(
        c,
        venue,
        [
            {"op": "move", "item_ids": [naan], "category": "Breads"},
            {"op": "price_percent", "item_ids": ids, "percent": 10},
            {"op": "price_amount", "item_ids": [lassi], "cents": -5},
            {"op": "set_tax_rate", "item_ids": ids, "tax_rate": 0.1},
            {"op": "set_available", "item_ids": [naan], "is_available": False},
            {"op": "set_hours", "item_ids": [lassi], "available_from": "11:00", "available_to": "15:00"},
        ],
    )
    assert r.status_code == 200, r.text
    assert (r.json()["updated"], r.json()["deleted"]) == (3, 0)
    items = _by_name(s, venue)
    assert items["Masala Dosa"].base_price_cents == 2035  # 1850 + 10%
    assert items["Garlic Naan"].base_price_cents == 495
    assert items["Garlic Naan"].category == "Breads" and not items["Garlic Naan"].is_available
    assert items["Mango Lassi"].base_price_cents == 980  # 895 * 1.1 = 984.5 -> 985, less 5
    assert str(items["Mango Lassi"].available_from) == "11:00:00"
    assert float(items["Masala Dosa"].tax_rate) == 0.1


def test_a_preview_shows_before_and_after_and_saves_nothing(ctx: Ctx) -> None:
    c, venue, s = ctx
    r = _post(
        c, venue, [{"op": "price_percent", "item_ids": [venue.item_id], "percent": -10}],
        preview=True,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["preview"] is True
    assert body["items"] == [
        {
            "id": venue.item_id,
            "name": "Masala Dosa",
            "action": "update",
            "before": {"base_price_cents": 1850},
            "after": {"base_price_cents": 1665},
        }
    ]
    assert _by_name(s, venue)["Masala Dosa"].base_price_cents == 1850
    assert list_changes(s, venue.location_id) == []


def test_one_bad_step_changes_nothing(ctx: Ctx) -> None:
    c, venue, s = ctx
    naan, _ = _two_more(s, venue)
    r = _post(
        c,
        venue,
        [
            {"op": "price_amount", "item_ids": [venue.item_id], "cents": 100},
            {"op": "price_amount", "item_ids": [naan], "cents": -1000},
        ],
    )
    assert r.status_code == 422 and r.json()["code"] == "invalid_price"
    assert "Garlic Naan" in r.json()["detail"]
    assert _by_name(s, venue)["Masala Dosa"].base_price_cents == 1850


def test_an_item_from_elsewhere_is_refused(ctx: Ctx) -> None:
    c, venue, s = ctx
    r = _post(c, venue, [{"op": "delete", "item_ids": ["01J0000000000000000000XXXX"]}])
    assert r.status_code == 404
    assert len(_by_name(s, venue)) == 1


def test_rename_and_delete(ctx: Ctx) -> None:
    c, venue, s = ctx
    naan, lassi = _two_more(s, venue)
    r = _post(
        c,
        venue,
        [
            {"op": "rename", "item_ids": [venue.item_id], "name": "Ghee Roast"},
            {"op": "rename", "item_ids": [naan, lassi], "find": "a", "replace": "A"},
            {"op": "delete", "item_ids": [lassi]},
        ],
    )
    assert r.status_code == 200, r.text
    items = _by_name(s, venue)
    assert sorted(items) == ["GArlic NAAn", "Ghee Roast"]
    assert r.json()["deleted"] == 1


def test_rename_one_name_to_many_is_refused(ctx: Ctx) -> None:
    c, venue, s = ctx
    naan, _ = _two_more(s, venue)
    r = _post(c, venue, [{"op": "rename", "item_ids": [naan, venue.item_id], "name": "X"}])
    assert r.status_code == 422 and r.json()["code"] == "rename_many"


def test_each_item_lands_in_the_history_and_can_be_undone(ctx: Ctx) -> None:
    c, venue, s = ctx
    naan, lassi = _two_more(s, venue)
    r = _post(
        c,
        venue,
        [
            {"op": "price_amount", "item_ids": [venue.item_id, naan], "cents": 200},
            {"op": "delete", "item_ids": [lassi]},
        ],
    )
    assert r.status_code == 200, r.text
    s.expire_all()
    recent = list_changes(s, venue.location_id)[:3]
    assert sorted((ch.action, ch.entity_id) for ch in recent) == sorted(
        [("update", venue.item_id), ("update", naan), ("delete", lassi)]
    )
    for ch in recent:
        assert c.post(f"/menu/changes/{ch.id}/revert", headers=ADMIN).status_code == 200
    items = _by_name(s, venue)
    assert items["Masala Dosa"].base_price_cents == 1850
    assert items["Garlic Naan"].base_price_cents == 450
    assert "Mango Lassi" in items


def test_clearing_hours_and_a_blank_category(ctx: Ctx) -> None:
    c, venue, s = ctx
    naan, _ = _two_more(s, venue)
    assert _post(c, venue, [{"op": "set_hours", "item_ids": [naan], "available_from": "17:00"}]).status_code == 200
    r = _post(
        c,
        venue,
        [
            {"op": "set_hours", "item_ids": [naan]},
            {"op": "move", "item_ids": [venue.item_id], "category": "  "},
        ],
    )
    assert r.status_code == 200, r.text
    items = _by_name(s, venue)
    assert items["Garlic Naan"].available_from is None
    assert items["Masala Dosa"].category is None


def test_admin_only_and_validation(ctx: Ctx) -> None:
    c, venue, _ = ctx
    ops = [{"op": "delete", "item_ids": [venue.item_id]}]
    assert c.post(f"/locations/{venue.location_id}/menu/bulk", json={"operations": ops}).status_code in (401, 403)
    assert _post(c, venue, [{"op": "price_percent", "item_ids": [venue.item_id]}]).status_code == 422
    assert _post(c, venue, [{"op": "set_hours", "item_ids": [venue.item_id], "available_from": "09:00", "available_to": "09:00"}]).status_code == 422
