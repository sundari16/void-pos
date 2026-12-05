from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, time, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from support import ADMIN_TOKEN, TILL_TOKEN, Venue, api, auth, make_engine, seed_venue
from void_pos.errors import Conflict
from void_pos.events.payloads import OrderLineIn
from void_pos.ids import new_ulid
from void_pos.menu import create_item, till_menu, update_item
from void_pos.menu.schedule import set_schedule
from void_pos.models import Location
from void_pos.orders.rules import check_order_lines

ADMIN = auth(ADMIN_TOKEN)
Ctx = tuple[TestClient, Venue, Session]


def brisbane(day: int, hour: int, minute: int = 0) -> datetime:
    """December 2026 in Brisbane (UTC+10, no daylight saving): the 2nd is a Wednesday."""
    return datetime(2026, 12, day, hour, minute, tzinfo=UTC) - timedelta(hours=10)


WED, FRI, SAT, SUN = 2, 4, 5, 6
WEEKDAYS = [0, 1, 2, 3, 4]


@pytest.fixture
def ctx() -> Iterator[Ctx]:
    engine = make_engine()
    with Session(engine) as s:
        venue = seed_venue(s)
        with api(engine) as client:
            yield client, venue, s


def _line(venue: Venue, name: str = "Masala Dosa", item_id: str | None = None) -> OrderLineIn:
    return OrderLineIn.model_validate(
        {
            "id": new_ulid(),
            "menu_item_id": item_id or venue.item_id,
            "quantity": 1,
            "name_snapshot": name,
            "unit_price_cents": 1850,
        }
    )


def _can_order(s: Session, venue: Venue, at: datetime, item_id: str | None = None) -> bool:
    location = s.get(Location, venue.location_id)
    assert location is not None
    try:
        check_order_lines(s, location, [_line(venue, item_id=item_id)], at)
    except Conflict as exc:
        assert exc.code == "item_unavailable"
        return False
    return True


def _on_menu_now(s: Session, venue: Venue, at: datetime, item_id: str | None = None) -> bool:
    menu = till_menu(s, venue.location_id, at)
    return next(e for e in menu.items if e.item.id == (item_id or venue.item_id)).available_now


def test_a_category_sells_only_in_its_hours_on_its_days(ctx: Ctx) -> None:
    _, venue, s = ctx
    set_schedule(s, venue.location_id, "Mains", available_from=time(11), available_to=time(15), days=WEEKDAYS)
    s.commit()
    for check in (_on_menu_now, _can_order):
        assert check(s, venue, brisbane(WED, 12))
        assert not check(s, venue, brisbane(WED, 16))
        assert not check(s, venue, brisbane(WED, 10, 59))
        assert not check(s, venue, brisbane(SAT, 12))


def test_the_refusal_says_when_the_category_is_sold(ctx: Ctx) -> None:
    _, venue, s = ctx
    set_schedule(s, venue.location_id, "mains", available_from=time(11), available_to=time(15), days=WEEKDAYS)
    location = s.get(Location, venue.location_id)
    assert location is not None
    with pytest.raises(Conflict) as err:
        check_order_lines(s, location, [_line(venue)], brisbane(SAT, 12))
    assert "11:00 to 15:00, Monday to Friday" in err.value.message


def test_other_categories_and_uncategorised_items_are_untouched(ctx: Ctx) -> None:
    _, venue, s = ctx
    drink = create_item(s, location_id=venue.location_id, name="Lassi", base_price_cents=800, category="Drinks")
    plain = create_item(s, location_id=venue.location_id, name="Water", base_price_cents=0)
    set_schedule(s, venue.location_id, "Mains", available_from=time(11), available_to=time(15), days=WEEKDAYS)
    s.commit()
    at = brisbane(SAT, 20)
    assert not _can_order(s, venue, at)
    assert _can_order(s, venue, at, drink.id) and _can_order(s, venue, at, plain.id)
    assert _on_menu_now(s, venue, at, drink.id) and _on_menu_now(s, venue, at, plain.id)


def test_an_items_own_hours_narrow_the_category(ctx: Ctx) -> None:
    _, venue, s = ctx
    set_schedule(s, venue.location_id, "Mains", available_from=time(11), available_to=time(15), days=WEEKDAYS)
    update_item(s, venue.item_id, {"available_from": time(12), "available_to": time(13)})
    s.commit()
    assert _can_order(s, venue, brisbane(WED, 12, 30))
    assert not _can_order(s, venue, brisbane(WED, 14))  # in the category's hours, not the item's
    assert not _can_order(s, venue, brisbane(WED, 16))
    assert not _on_menu_now(s, venue, brisbane(WED, 14))


def test_a_switched_off_item_stays_off_inside_the_hours(ctx: Ctx) -> None:
    _, venue, s = ctx
    set_schedule(s, venue.location_id, "Mains", available_from=time(11), available_to=time(15), days=WEEKDAYS)
    update_item(s, venue.item_id, {"is_available": False})
    s.commit()
    assert not _on_menu_now(s, venue, brisbane(WED, 12))


def test_a_window_past_midnight_belongs_to_the_day_it_started(ctx: Ctx) -> None:
    _, venue, s = ctx
    set_schedule(s, venue.location_id, "Mains", available_from=time(22), available_to=time(2), days=[4, 5])
    s.commit()
    assert _can_order(s, venue, brisbane(FRI, 23))
    assert _can_order(s, venue, brisbane(SAT, 1))  # Friday night's window
    assert _can_order(s, venue, brisbane(SUN, 1))  # Saturday night's window
    assert not _can_order(s, venue, brisbane(FRI, 1))  # Thursday night: not a selling day
    assert not _can_order(s, venue, brisbane(SUN, 23))


def test_days_only_and_clearing(ctx: Ctx) -> None:
    _, venue, s = ctx
    set_schedule(s, venue.location_id, "Mains", available_from=None, available_to=None, days=WEEKDAYS)
    s.commit()
    assert _can_order(s, venue, brisbane(WED, 3)) and not _can_order(s, venue, brisbane(SAT, 12))
    set_schedule(s, venue.location_id, "Mains", available_from=None, available_to=None, days=list(range(7)))
    s.commit()
    assert _can_order(s, venue, brisbane(SAT, 12))


def test_an_order_over_http_is_refused_outside_the_hours(ctx: Ctx) -> None:
    c, venue, s = ctx
    # Closed on every day but one that isn't today, whatever day the suite runs on.
    today = (datetime.now(UTC) + timedelta(hours=10)).weekday()
    set_schedule(s, venue.location_id, "Mains", available_from=None, available_to=None, days=[(today + 3) % 7])
    s.commit()
    from support import order_body

    r = c.post("/orders", json=order_body(venue, seq=1, with_modifier=False), headers=auth(TILL_TOKEN))
    assert r.status_code == 409 and r.json()["code"] == "item_unavailable", r.text


def _put(c: TestClient, venue: Venue, **body: Any) -> Any:
    return c.put(f"/locations/{venue.location_id}/menu/category-hours", json=body, headers=ADMIN)


def test_the_hours_can_be_set_read_and_removed_over_http(ctx: Ctx) -> None:
    c, venue, _ = ctx
    r = _put(c, venue, category="Lunch specials", available_from="11:00", available_to="15:00", days=WEEKDAYS)
    assert r.status_code == 200, r.text
    assert r.json() == [
        {
            "category": "Lunch specials",
            "available_from": "11:00:00",
            "available_to": "15:00:00",
            "days": WEEKDAYS,
            "summary": "11:00 to 15:00, Monday to Friday",
        }
    ]
    assert c.get(f"/locations/{venue.location_id}/menu/category-hours", headers=ADMIN).json() == r.json()
    r = _put(c, venue, category="lunch specials", available_from="12:00", available_to="14:00")
    assert [(h["category"], h["summary"]) for h in r.json()] == [("lunch specials", "12:00 to 14:00, every day")]
    r = c.delete(
        f"/locations/{venue.location_id}/menu/category-hours",
        params={"category": "Lunch specials"},
        headers=ADMIN,
    )
    assert r.status_code == 204
    assert c.get(f"/locations/{venue.location_id}/menu/category-hours", headers=ADMIN).json() == []


def test_bad_hours_and_non_admins_are_refused(ctx: Ctx) -> None:
    c, venue, _ = ctx
    assert _put(c, venue, category="X", available_from="09:00", available_to="09:00").status_code == 422
    assert _put(c, venue, category="X", days=[]).status_code == 422
    assert _put(c, venue, category="X", days=[7]).status_code == 422
    r = c.put(
        f"/locations/{venue.location_id}/menu/category-hours",
        json={"category": "X", "available_from": "09:00"},
        headers=auth(TILL_TOKEN),
    )
    assert r.status_code in (401, 403)


def test_a_modifier_groups_hours_are_edited_over_http_and_show_on_the_till_menu(ctx: Ctx) -> None:
    c, venue, s = ctx
    r = c.post(
        f"/locations/{venue.location_id}/menu/modifier-groups",
        json={"name": "Brunch sides", "available_from": "08:00", "available_to": "11:00"},
        headers=ADMIN,
    )
    assert r.status_code == 201, r.text
    group_id = r.json()["id"]
    r = c.patch(f"/menu/modifier-groups/{group_id}", json={"available_to": "10:00"}, headers=ADMIN)
    assert r.json()["available_to"] == "10:00:00"
    menu = till_menu(s, venue.location_id, brisbane(WED, 9))
    assert next(g for g in menu.groups if g.group.id == group_id).available_now
    menu = till_menu(s, venue.location_id, brisbane(WED, 10, 30))
    assert not next(g for g in menu.groups if g.group.id == group_id).available_now
