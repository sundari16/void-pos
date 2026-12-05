"""Nested modifiers: a modifier that opens groups of its own.

Thali -> "Choose curry" -> Butter Chicken -> "Spice level" -> Medium. The curry is a
modifier line under the thali; the spice level is a line under the curry's line. The last
test pins a one-level order (no nesting anywhere) to exactly what it produced before.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from support import (
    ADMIN_TOKEN,
    CapturePrinter,
    Venue,
    api,
    auth,
    make_engine,
    seed_venue,
)
from void_pos.clock import local_time, utcnow
from void_pos.errors import Conflict, InvalidRequest
from void_pos.events.payloads import OrderLineIn, OrderPlaced, check_line_tree
from void_pos.ids import new_ulid
from void_pos.linetree import subtree_ids, walk
from void_pos.menu import (
    attach_modifier_group,
    create_item,
    create_modifier,
    create_modifier_group,
    list_changes,
    revert_change,
    till_menu,
    update_modifier_group,
)
from void_pos.menu.service import attach_group_to_modifier, detach_group_from_modifier
from void_pos.models import Device, Event, Order, OrderLine
from void_pos.models.catalog import ModifierModifierGroup
from void_pos.orders import order_view
from void_pos.receipts import build_receipt, encode_receipt
from void_pos.sync import push_events
from void_pos.totals import extended_quantities, gst_cents, total_cents

ADMIN = auth(ADMIN_TOKEN)


def fid(n: int) -> str:
    """A fixed line id: lines read back in id order, so the tests pick the order."""
    return f"01JG{n:022d}"


@dataclass(frozen=True)
class Menu:
    venue: Venue
    thali: str
    curry: str  # "Choose curry" on the thali: exactly one
    butter_chicken: str  # opens "Spice level" and "Add-ons"
    dal: str  # opens nothing
    spice: str  # "Spice level": exactly one
    mild: str
    medium: str
    addons: str  # "Add-ons": up to two
    ghee: str  # $1.50


def _menu(s: Session) -> Menu:
    venue = seed_venue(s)
    loc = venue.location_id
    thali = create_item(
        s, location_id=loc, name="Thali", base_price_cents=2200, category="Mains", tax_rate=0.1
    )
    curry = create_modifier_group(s, location_id=loc, name="Choose curry", min_select=1, max_select=1)
    spice = create_modifier_group(s, location_id=loc, name="Spice level", min_select=1, max_select=1)
    addons = create_modifier_group(s, location_id=loc, name="Add-ons", max_select=2)
    butter_chicken = create_modifier(
        s, group_id=curry.id, name="Butter Chicken", kitchen_name="BUTTER CKN"
    )
    dal = create_modifier(s, group_id=curry.id, name="Dal")
    mild = create_modifier(s, group_id=spice.id, name="Mild")
    medium = create_modifier(s, group_id=spice.id, name="Medium", kitchen_name="MED")
    ghee = create_modifier(s, group_id=addons.id, name="Extra ghee", price_delta_cents=150)
    attach_modifier_group(s, menu_item_id=thali.id, modifier_group_id=curry.id)
    attach_group_to_modifier(s, modifier_id=butter_chicken.id, modifier_group_id=spice.id)
    attach_group_to_modifier(s, modifier_id=butter_chicken.id, modifier_group_id=addons.id)
    s.commit()
    return Menu(
        venue, thali.id, curry.id, butter_chicken.id, dal.id, spice.id, mild.id, medium.id,
        addons.id, ghee.id,
    )


Ctx = tuple[TestClient, Menu, Session, CapturePrinter]


@pytest.fixture
def ctx() -> Iterator[Ctx]:
    engine = make_engine()
    printer = CapturePrinter()
    with Session(engine) as s:
        menu = _menu(s)
        with api(engine, printer=printer) as client:
            yield client, menu, s, printer


def _thali(
    m: Menu,
    base: int = 10,
    *,
    quantity: int = 2,
    spice: tuple[str, ...] = ("medium",),
    ghee: int = 2,
) -> list[dict[str, Any]]:
    """A thali with Butter Chicken, the spice levels named and ``ghee`` extra ghee. Line
    ids are ``fid(base)`` for the thali, ``base + 1`` the curry, then its choices."""
    lines: list[dict[str, Any]] = [
        {"id": fid(base), "menu_item_id": m.thali, "quantity": quantity, "name_snapshot": "Thali",
         "unit_price_cents": 2200, "tax_rate_snapshot": 0.1, "category_snapshot": "Mains"},
        {"id": fid(base + 1), "parent_line_id": fid(base), "modifier_id": m.butter_chicken,
         "name_snapshot": "Butter Chicken", "kitchen_name_snapshot": "BUTTER CKN",
         "unit_price_cents": 0, "tax_rate_snapshot": 0.1},
    ]
    for n, name in enumerate(spice):
        lines.append(
            {"id": fid(base + 2 + n), "parent_line_id": fid(base + 1),
             "modifier_id": getattr(m, name), "name_snapshot": name.title(),
             "kitchen_name_snapshot": "MED" if name == "medium" else None,
             "unit_price_cents": 0, "tax_rate_snapshot": 0.1}
        )
    if ghee:
        lines.append(
            {"id": fid(base + 8), "parent_line_id": fid(base + 1), "modifier_id": m.ghee,
             "quantity": ghee, "name_snapshot": "Extra ghee", "unit_price_cents": 150,
             "tax_rate_snapshot": 0.1}
        )
    return lines


def _body(m: Menu, lines: list[dict[str, Any]], *, seq: int = 1, **extra: Any) -> dict[str, Any]:
    return {
        "event_id": new_ulid(), "seq": seq, "order_id": new_ulid(), "order_number": 999 + seq,
        "channel": "pos", "fulfillment": "dine_in", "lines": lines, **extra,
    }


def _place(c: TestClient, m: Menu, lines: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    r = c.post("/orders", json=_body(m, lines, **extra), headers=auth(m.venue.token))
    assert r.status_code == 200, r.text
    return dict(r.json())


def _refused(c: TestClient, m: Menu, lines: list[dict[str, Any]]) -> tuple[int, dict[str, Any]]:
    r = c.post("/orders", json=_body(m, lines), headers=auth(m.venue.token))
    return r.status_code, r.json()


def _cmd(seq: int) -> dict[str, Any]:
    return {"event_id": new_ulid(), "seq": seq}


def _take(printer: CapturePrinter) -> str:
    text = bytes(printer.sent).decode("latin-1")
    printer.sent.clear()
    return text


# --- the catalog -----------------------------------------------------------------------


def test_the_menu_lists_the_groups_each_modifier_opens(ctx: Ctx) -> None:
    c, m, s, _ = ctx
    menu = c.get(f"/locations/{m.venue.location_id}/menu", headers=auth(m.venue.token)).json()
    opened = {
        mod["name"]: mod["modifier_group_ids"]
        for group in menu["modifier_groups"]
        for mod in group["modifiers"]
    }
    # In the groups' name order: "Add-ons" before "Spice level".
    assert opened == {
        "Butter Chicken": [m.addons, m.spice], "Dal": [], "Mild": [], "Medium": [],
        "Extra ghee": [],
    }
    # A nested group isn't on the item itself: the till offers it once the curry is chosen.
    thali = next(i for i in menu["items"] if i["name"] == "Thali")
    assert thali["modifier_group_ids"] == [m.curry]
    assert till_menu(s, m.venue.location_id).opened_groups == {m.butter_chicken: [m.addons, m.spice]}


def test_attaching_and_detaching_over_http(ctx: Ctx) -> None:
    c, m, s, _ = ctx
    url = f"/menu/modifiers/{m.dal}/modifier-groups/{m.spice}"
    till = c.post(url, headers=auth(m.venue.token))
    assert (till.status_code, till.json()["code"]) == (403, "admin_only")
    assert c.post(url, headers=ADMIN).status_code == 204
    assert c.post(url, headers=ADMIN).status_code == 204  # twice changes nothing
    # The same group now sits under two modifiers.
    assert till_menu(s, m.venue.location_id).opened_groups[m.dal] == [m.spice]
    history = c.get(f"/locations/{m.venue.location_id}/menu/changes", headers=ADMIN).json()
    assert [(h["entity"], h["action"], h["entity_id"]) for h in history[:2]] == [
        ("modifier", "attach", m.dal),
        ("modifier", "attach", m.butter_chicken),
    ]
    assert history[0]["after"] == {"modifier_group_id": m.spice}

    assert c.delete(url, headers=auth(m.venue.token)).status_code == 403
    assert c.delete(url, headers=ADMIN).status_code == 204
    gone = c.delete(url, headers=ADMIN)
    assert (gone.status_code, gone.json()["code"]) == (404, "not_found")
    s.expire_all()
    assert m.dal not in till_menu(s, m.venue.location_id).opened_groups

    missing = c.post(f"/menu/modifiers/{new_ulid()}/modifier-groups/{m.spice}", headers=ADMIN)
    assert missing.status_code == 404
    missing = c.post(f"/menu/modifiers/{m.dal}/modifier-groups/{new_ulid()}", headers=ADMIN)
    assert missing.status_code == 404


def test_nesting_stays_one_level_deep_and_never_loops(ctx: Ctx) -> None:
    c, m, s, _ = ctx

    def attach(modifier_id: str, group_id: str) -> tuple[int, str]:
        r = c.post(f"/menu/modifiers/{modifier_id}/modifier-groups/{group_id}", headers=ADMIN)
        return r.status_code, (r.json()["code"] if r.content else "")

    # A modifier can't open the group it is in.
    assert attach(m.butter_chicken, m.curry) == (422, "invalid_nesting")
    # Medium sits under Butter Chicken already: it can't open the curry group (a loop), or
    # any group (a third level of choices).
    assert attach(m.medium, m.curry) == (422, "invalid_nesting")
    assert attach(m.medium, m.addons) == (422, "invalid_nesting")
    # "Choose curry" has a modifier that opens groups, so it can't go under another one.
    sides = create_modifier_group(s, location_id=m.venue.location_id, name="Sides")
    raita = create_modifier(s, group_id=sides.id, name="Raita")
    s.commit()
    assert attach(raita.id, m.curry) == (422, "invalid_nesting")
    # Nothing above was recorded.
    assert s.scalars(select(ModifierModifierGroup.modifier_id)).all().count(raita.id) == 0

    other = seed_venue(s, location_name="Gold Coast", token="gold-coast-till-token-nest")
    elsewhere = create_modifier_group(s, location_id=other.location_id, name="Spice level")
    s.commit()
    assert attach(m.dal, elsewhere.id) == (422, "location_mismatch")


def test_a_group_is_reusable_on_items_and_under_modifiers(ctx: Ctx) -> None:
    c, m, s, _ = ctx
    # "Spice level" straight on the dosa as well as under Butter Chicken and under Dal.
    attach_modifier_group(s, menu_item_id=m.venue.item_id, modifier_group_id=m.spice)
    attach_group_to_modifier(s, modifier_id=m.dal, modifier_group_id=m.spice)
    s.commit()
    dosa = [
        {"id": fid(1), "menu_item_id": m.venue.item_id, "name_snapshot": "Masala Dosa",
         "unit_price_cents": 1850},
        {"id": fid(2), "parent_line_id": fid(1), "modifier_id": m.mild, "name_snapshot": "Mild",
         "unit_price_cents": 0},
    ]
    thali = [
        {"id": fid(3), "menu_item_id": m.thali, "name_snapshot": "Thali", "unit_price_cents": 2200},
        {"id": fid(4), "parent_line_id": fid(3), "modifier_id": m.dal, "name_snapshot": "Dal",
         "unit_price_cents": 0},
        {"id": fid(5), "parent_line_id": fid(4), "modifier_id": m.medium,
         "name_snapshot": "Medium", "unit_price_cents": 0},
    ]
    assert _place(c, m, dosa + thali)["total_cents"] == 4050


def test_attach_and_detach_are_in_the_history_and_undo(ctx: Ctx) -> None:
    _, m, s, _ = ctx
    loc = m.venue.location_id
    detach_group_from_modifier(s, modifier_id=m.butter_chicken, modifier_group_id=m.addons)
    change = list_changes(s, loc)[0]
    assert (change.entity, change.action, change.before) == (
        "modifier", "detach", {"modifier_group_id": m.addons},
    )
    assert till_menu(s, loc).opened_groups == {m.butter_chicken: [m.spice]}

    undo = revert_change(s, change.id)  # back under Butter Chicken
    assert (undo.action, undo.reverts_id) == ("attach", change.id)
    assert till_menu(s, loc).opened_groups == {m.butter_chicken: [m.addons, m.spice]}
    revert_change(s, undo.id)  # and off again
    assert till_menu(s, loc).opened_groups == {m.butter_chicken: [m.spice]}


def test_a_group_offered_under_a_modifier_cannot_be_undone_away(ctx: Ctx) -> None:
    _, m, s, _ = ctx
    loc = m.venue.location_id
    rice = create_modifier_group(s, location_id=loc, name="Rice")
    created = list_changes(s, loc)[0]
    attach_group_to_modifier(s, modifier_id=m.dal, modifier_group_id=rice.id)
    with pytest.raises(Conflict) as exc:
        revert_change(s, created.id)
    assert exc.value.code == "in_use"

    revert_change(s, list_changes(s, loc)[0].id)  # take it off Dal again
    revert_change(s, created.id)
    assert rice.id not in {g.group.id for g in till_menu(s, loc).groups}


# --- order rules -----------------------------------------------------------------------


def test_a_nested_selection_places_and_totals(ctx: Ctx) -> None:
    c, m, s, _ = ctx
    order = _place(c, m, _thali(m))
    # 2 thali at $22, each with one Butter Chicken carrying 2 extra ghee at $1.50.
    assert (order["total_cents"], order["subtotal_cents"]) == (5000, 5000)
    assert order["gst_cents"] == 455  # 5000 / 11, to the nearest cent
    assert [(x["name"], x["parent_line_id"], x["quantity"]) for x in order["lines"]] == [
        ("Thali", None, 2),
        ("Butter Chicken", fid(10), 1),
        ("Medium", fid(11), 1),
        ("Extra ghee", fid(11), 2),
    ]
    stored = s.scalars(select(OrderLine).where(OrderLine.order_id == order["id"])).all()
    assert extended_quantities(stored) == {fid(10): 2, fid(11): 2, fid(12): 2, fid(18): 4}
    assert (total_cents(stored), gst_cents(stored)) == (5000, 455)
    # The event carries the lines exactly as the till sent them.
    event = s.scalars(select(Event).where(Event.type == "order.placed")).one()
    assert [(x["id"], x["parent_line_id"]) for x in event.payload["lines"]] == [
        (fid(10), None), (fid(11), fid(10)), (fid(12), fid(11)), (fid(18), fid(11)),
    ]


def test_a_sub_modifiers_quantity_is_per_unit_of_its_modifier(ctx: Ctx) -> None:
    c, m, s, _ = ctx
    update_modifier_group(s, m.curry, {"max_select": 3})
    update_modifier_group(s, m.spice, {"max_select": 3})
    s.commit()
    lines = _thali(m, quantity=3, ghee=2)
    lines[1]["quantity"] = 2  # two Butter Chicken per thali
    lines[2]["quantity"] = 2  # ...each with its two spice choices counted per curry
    # 3 thali x 2 curry x 2 ghee = 12 ghee.
    assert _place(c, m, lines)["total_cents"] == 3 * 2200 + 12 * 150


def test_nested_groups_keep_their_minimum_and_maximum(ctx: Ctx) -> None:
    c, m, s, _ = ctx
    status, body = _refused(c, m, _thali(m, spice=()))
    assert (status, body["code"]) == (422, "modifier_selection")
    assert (body["modifier_group_id"], body["line_id"]) == (m.spice, fid(11))
    assert (body["min_select"], body["max_select"]) == (1, 1)
    assert "Butter Chicken needs at least 1 from Spice level" in body["detail"]

    status, body = _refused(c, m, _thali(m, spice=("mild", "medium")))
    assert (status, body["code"], body["modifier_group_id"]) == (422, "modifier_selection", m.spice)
    assert "at most 1 from Spice level" in body["detail"]

    status, body = _refused(c, m, _thali(m, ghee=3))
    assert (status, body["code"], body["modifier_group_id"]) == (422, "modifier_selection", m.addons)

    # Nothing was recorded, so the till reuses its seq once the order is fixed.
    device = s.get(Device, m.venue.device_id)
    assert device is not None and device.last_seq == 0
    assert _place(c, m, _thali(m, ghee=0))["total_cents"] == 4400


def test_the_items_own_group_is_still_required(ctx: Ctx) -> None:
    c, m, _, _ = ctx
    bare = [{"id": fid(1), "menu_item_id": m.thali, "name_snapshot": "Thali", "unit_price_cents": 2200}]
    status, body = _refused(c, m, bare)
    assert (status, body["code"], body["modifier_group_id"]) == (422, "modifier_selection", m.curry)
    # Dal opens nothing, so a thali with dal needs nothing more.
    dal = [*bare, {"id": fid(2), "parent_line_id": fid(1), "modifier_id": m.dal,
                   "name_snapshot": "Dal", "unit_price_cents": 0}]
    assert _place(c, m, dal)["total_cents"] == 2200


def test_a_choice_the_modifier_does_not_open_is_refused(ctx: Ctx) -> None:
    c, m, _, _ = ctx
    dal = [
        {"id": fid(1), "menu_item_id": m.thali, "name_snapshot": "Thali", "unit_price_cents": 2200},
        {"id": fid(2), "parent_line_id": fid(1), "modifier_id": m.dal, "name_snapshot": "Dal",
         "unit_price_cents": 0},
        {"id": fid(3), "parent_line_id": fid(2), "modifier_id": m.medium,
         "name_snapshot": "Medium", "unit_price_cents": 0},
    ]
    status, body = _refused(c, m, dal)
    assert (status, body["code"], body["modifier_id"]) == (422, "modifier_not_allowed", m.medium)
    assert body["detail"] == "Medium isn't a choice for Dal"

    # A nested group's choice straight under the item is refused too.
    flat = _thali(m)
    flat[2]["parent_line_id"] = fid(10)
    status, body = _refused(c, m, flat)
    assert (status, body["code"], body["modifier_id"]) == (422, "modifier_not_allowed", m.medium)

    # A free-text note under a modifier rides along, like one under an item.
    noted = [*_thali(m), {"id": fid(30), "parent_line_id": fid(11), "name_snapshot": "On the side",
                          "unit_price_cents": 0}]
    assert _place(c, m, noted)["total_cents"] == 5000


def test_a_nested_group_outside_its_window_has_no_minimum_and_no_choices(ctx: Ctx) -> None:
    c, m, s, _ = ctx
    later = local_time("Australia/Brisbane", utcnow() + timedelta(hours=2))
    end = local_time("Australia/Brisbane", utcnow() + timedelta(hours=3))
    update_modifier_group(s, m.spice, {"available_from": later, "available_to": end})
    s.commit()
    status, body = _refused(c, m, _thali(m))
    assert (status, body["code"], body["modifier_id"]) == (409, "modifier_unavailable", m.medium)
    assert _place(c, m, _thali(m, spice=()))["total_cents"] == 5000


def test_three_levels_is_the_limit(ctx: Ctx) -> None:
    c, m, s, _ = ctx
    lines = [*_thali(m), {"id": fid(40), "parent_line_id": fid(12), "name_snapshot": "Very",
                          "unit_price_cents": 0}]
    status, body = _refused(c, m, lines)
    assert (status, body["code"]) == (422, "invalid_request")
    assert "nested too deep" in body["detail"]
    assert s.scalars(select(Event)).all() == []

    with pytest.raises(ValueError, match="nested too deep"):
        check_line_tree([OrderLineIn.model_validate(x) for x in lines])
    # A sub-modifier can't carry a seat or course of its own, like any modifier.
    seated = _thali(m)
    seated[2]["seat_number"] = 2
    with pytest.raises(ValueError, match="seat or course"):
        OrderPlaced.model_validate(_body(m, seated))
    # A priced-down sub-modifier can't take the order below zero.
    cheap = _thali(m)
    cheap[3]["unit_price_cents"] = -5000
    with pytest.raises(ValueError, match="negative"):
        OrderPlaced.model_validate(_body(m, cheap))


def test_the_same_rules_hold_for_synced_events(ctx: Ctx) -> None:
    _, m, s, _ = ctx
    device = s.get(Device, m.venue.device_id)
    assert device is not None

    def event(seq: int, lines: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "event_id": new_ulid(), "device_id": device.id, "seq": seq,
            "location_id": m.venue.location_id, "business_date": "2026-11-19",
            "occurred_at": datetime(2026, 11, 19, 2, 0, seq, tzinfo=UTC), "type": "order.placed",
            "payload": {"order_id": new_ulid(), "order_number": 1000 + seq, "channel": "pos",
                        "fulfillment": "pickup", "lines": lines},
        }

    good = event(1, _thali(m))
    deep = event(2, [*_thali(m, base=50), {"id": fid(70), "parent_line_id": fid(52),
                                           "name_snapshot": "Very", "unit_price_cents": 0}])
    results = push_events(s, [good, deep], device=device)
    s.commit()
    assert [(r.status, r.code) for r in results] == [("applied", None), ("rejected", "invalid_payload")]
    stored = s.scalars(
        select(OrderLine).where(OrderLine.order_id == good["payload"]["order_id"])
    ).all()
    assert {x.id: x.parent_line_id for x in stored} == {
        fid(10): None, fid(11): fid(10), fid(12): fid(11), fid(18): fid(11),
    }
    # However the till listed them, parents are stored before their children.
    shuffled = event(3, list(reversed(_thali(m, base=80))))
    assert push_events(s, [shuffled], device=device)[0].status == "applied"
    s.commit()


def test_adding_items_with_nested_choices(ctx: Ctx) -> None:
    c, m, s, _ = ctx
    order = _place(c, m, _thali(m))
    url = f"/orders/{order['id']}/lines"
    bad = c.post(url, json={**_cmd(2), "lines": _thali(m, base=20, spice=())}, headers=auth(m.venue.token))
    assert (bad.status_code, bad.json()["code"]) == (422, "modifier_selection")
    assert bad.json()["line_id"] == fid(21)

    added = c.post(
        url, json={**_cmd(2), "lines": _thali(m, base=20, quantity=1, spice=("mild",), ghee=1)},
        headers=auth(m.venue.token),
    )
    assert added.status_code == 200, added.text
    assert added.json()["total_cents"] == 5000 + 2200 + 150
    assert len(added.json()["lines"]) == 8
    event = s.scalars(select(Event).where(Event.type == "order.lines_added")).one()
    assert [x["parent_line_id"] for x in event.payload["lines"]] == [None, fid(20), fid(21), fid(21)]


def test_taking_an_item_off_takes_everything_under_it(ctx: Ctx) -> None:
    c, m, s, printer = ctx
    dosa = {"id": fid(1), "menu_item_id": m.venue.item_id, "name_snapshot": "Masala Dosa",
            "unit_price_cents": 1850}
    order = _place(c, m, [dosa, *_thali(m)])
    assert order["total_cents"] == 6850
    h = auth(m.venue.token)
    assert c.post(f"/orders/{order['id']}/send-to-kitchen", json=_cmd(2), headers=h).status_code == 200
    _take(printer)

    # A modifier or a sub-modifier on its own isn't something a till takes off.
    for line_id in (fid(11), fid(12)):
        alone = c.post(
            f"/orders/{order['id']}/remove-lines",
            json={**_cmd(3), "line_ids": [line_id], "reason": "Changed mind"}, headers=h,
        )
        assert (alone.status_code, alone.json()["code"]) == (422, "unknown_line")

    removed = c.post(
        f"/orders/{order['id']}/remove-lines",
        json={**_cmd(3), "line_ids": [fid(10)], "reason": "Changed mind"}, headers=h,
    )
    assert removed.status_code == 200, removed.text
    body = removed.json()
    assert body["total_cents"] == 1850
    assert {x["id"]: x["removed"] for x in body["lines"]} == {
        fid(1): False, fid(10): True, fid(11): True, fid(12): True, fid(18): True,
    }
    # The kitchen's CANCEL ticket shows the item with all that was under it.
    cancel = _take(printer)
    assert "CANCEL #1000" in cancel
    assert "2x Thali\n  + BUTTER CKN\n    + MED\n    + 2x Extra ghee\n" in cancel
    assert "Dosa" not in cancel
    # The event names the item only; the projection does the rest.
    event = s.scalars(select(Event).where(Event.type == "order.lines_removed")).one()
    assert event.payload["line_ids"] == [fid(10)]
    receipt = c.get(f"/orders/{order['id']}/receipt", headers=h).json()
    assert [x["name"] for x in receipt["lines"]] == ["Masala Dosa"]
    assert receipt["total_cents"] == 1850


def test_a_discount_and_a_refund_see_the_nested_total(ctx: Ctx) -> None:
    c, m, _, _ = ctx
    h = auth(m.venue.token)
    order = _place(c, m, _thali(m))
    adjusted = c.post(
        f"/orders/{order['id']}/adjustments",
        json={**_cmd(2), "id": new_ulid(), "kind": "discount", "basis": "percent", "value": 1000},
        headers=h,
    )
    assert adjusted.status_code == 200, adjusted.text
    assert (adjusted.json()["subtotal_cents"], adjusted.json()["total_cents"]) == (5000, 4500)
    payment_id = new_ulid()
    paid = c.post(f"/orders/{order['id']}/pay", json={**_cmd(3), "payment_id": payment_id}, headers=h)
    assert paid.status_code == 200, paid.text
    assert (paid.json()["order_state"], paid.json()["amount_cents"]) == ("paid", 4500)
    assert paid.json()["balance_cents"] == 0
    # No more can be refunded than the nested order came to.
    over = c.post(
        f"/orders/{order['id']}/refunds",
        json={**_cmd(4), "refund_id": new_ulid(), "payment_id": payment_id, "amount_cents": 4501,
              "reason": "Cold"},
        headers=h,
    )
    assert over.json()["code"] == "refund_exceeds_payment", over.text
    back = c.post(
        f"/orders/{order['id']}/refunds",
        json={**_cmd(4), "refund_id": new_ulid(), "payment_id": payment_id, "amount_cents": 4500,
              "reason": "Cold"},
        headers=h,
    )
    assert back.status_code == 200, back.text
    assert (back.json()["state"], back.json()["refunded_cents"]) == ("refunded", 4500)


# --- everywhere lines are shown --------------------------------------------------------


def test_the_kitchen_ticket_indents_a_modifiers_own_choices(ctx: Ctx) -> None:
    c, m, _, printer = ctx
    dosa = {"id": fid(1), "menu_item_id": m.venue.item_id, "name_snapshot": "Masala Dosa",
            "kitchen_name_snapshot": "DOSA", "unit_price_cents": 1850}
    plain = {"id": fid(2), "parent_line_id": fid(1), "name_snapshot": "No onion",
             "unit_price_cents": 0}
    order = _place(c, m, [dosa, plain, *_thali(m)], table_label="7")
    h = auth(m.venue.token)
    sent = c.post(f"/orders/{order['id']}/send-to-kitchen", json=_cmd(2), headers=h)
    assert sent.status_code == 200 and sent.json()["printed"] is True
    ticket = _take(printer)
    assert (
        "1x DOSA\n  + No onion\n2x Thali\n  + BUTTER CKN\n    + MED\n    + 2x Extra ghee\n"
    ) in ticket

    # Items added later print on their own ADDED ticket, nested choices and all.
    more = c.post(
        f"/orders/{order['id']}/lines",
        json={**_cmd(3), "lines": _thali(m, base=20, quantity=1, spice=("mild",), ghee=0)},
        headers=h,
    )
    assert more.status_code == 200, more.text
    c.post(f"/orders/{order['id']}/send-to-kitchen", json=_cmd(4), headers=h)
    added = _take(printer)
    assert "ADDED #1000" in added
    assert "1x Thali\n  + BUTTER CKN\n    + Mild\n" in added
    assert "DOSA" not in added and "Extra ghee" not in added


def test_the_kitchen_screen_lists_sub_modifiers_after_their_modifier(ctx: Ctx) -> None:
    c, m, _, _ = ctx
    h = auth(m.venue.token)
    order = _place(c, m, _thali(m))
    c.post(f"/orders/{order['id']}/send-to-kitchen", json=_cmd(2), headers=h)
    (ticket,) = c.get(f"/locations/{m.venue.location_id}/kitchen", headers=h).json()
    (line,) = ticket["lines"]
    assert (line["id"], line["name"], line["quantity"]) == (fid(10), "Thali", 2)
    # A plain modifier reads as it always has; its own choices follow it with depth 2.
    assert line["modifiers"] == [
        {"name": "BUTTER CKN", "quantity": 1},
        {"name": "MED", "quantity": 1, "depth": 2},
        {"name": "Extra ghee", "quantity": 2, "depth": 2},
    ]
    done = c.post(f"/orders/{order['id']}/ready", json=_cmd(3), headers=h)
    assert done.status_code == 200, done.text
    assert c.get(f"/locations/{m.venue.location_id}/kitchen", headers=h).json() == []


def test_the_receipt_shows_and_prices_every_level(ctx: Ctx) -> None:
    c, m, s, _ = ctx
    order = _place(c, m, _thali(m), table_label="7")
    receipt = c.get(f"/orders/{order['id']}/receipt", headers=auth(m.venue.token)).json()
    assert receipt["lines"] == [
        {"quantity": 2, "name": "Thali", "amount_cents": 4400, "is_modifier": False},
        {"quantity": 1, "name": "Butter Chicken", "amount_cents": 0, "is_modifier": True},
        {"quantity": 1, "name": "Medium", "amount_cents": 0, "is_modifier": True, "depth": 2},
        {"quantity": 2, "name": "Extra ghee", "amount_cents": 600, "is_modifier": True, "depth": 2},
    ]
    assert (receipt["total_cents"], receipt["gst_cents"]) == (5000, 455)

    stored = s.get(Order, order["id"])
    assert stored is not None
    built = dataclasses.replace(
        build_receipt(s, order_view(s, stored)), printed_at="PRINTED", ordered_at="ORDERED"
    )
    assert [(x.name, x.depth) for x in built.lines] == [
        ("Thali", 0), ("Butter Chicken", 1), ("Medium", 2), ("Extra ghee", 2),
    ]
    printed = encode_receipt(built).decode("latin-1")
    assert (
        "2x Thali                            $44.00\n"
        "  + Butter Chicken                        \n"
        "    + Medium                              \n"
        "    + 2x Extra ghee                  $6.00\n"
    ) in printed
    assert "TOTAL                               $50.00\n" in printed


def test_a_storefront_order_with_nested_choices(ctx: Ctx) -> None:
    c, m, s, _ = ctx
    front = c.get(f"/online/locations/{m.venue.location_id}")
    assert front.status_code == 200, front.text
    curry = next(g for g in front.json()["menu"]["modifier_groups"] if g["id"] == m.curry)
    assert {x["name"]: x["modifier_group_ids"] for x in curry["modifiers"]} == {
        "Butter Chicken": [m.addons, m.spice], "Dal": [],
    }

    def place(lines: list[dict[str, Any]]) -> Any:
        return c.post(
            f"/online/locations/{m.venue.location_id}/orders",
            json={"order_id": new_ulid(), "customer": {"name": "Ada", "phone": "+61400000001"},
                  "fulfillment": "pickup", "lines": lines},
        )

    missing = place(_thali(m, spice=()))
    assert (missing.status_code, missing.json()["code"]) == (422, "modifier_selection")
    assert missing.json()["modifier_group_id"] == m.spice

    placed = place(_thali(m))
    assert placed.status_code == 200, placed.text
    order = placed.json()["order"]
    assert (order["total_cents"], order["balance_cents"]) == (5000, 5000)
    stored = s.get(Order, order["id"])
    assert stored is not None and stored.channel == "web"
    assert [x["parent_line_id"] for x in order["lines"]] == [None, fid(10), fid(11), fid(11)]


def test_the_export_carries_every_level_and_the_menu_links(ctx: Ctx) -> None:
    c, m, _, _ = ctx
    order = _place(c, m, _thali(m))
    bundle = c.get(f"/export/{m.venue.location_id}", headers=ADMIN).json()
    (exported,) = (o for o in bundle["orders"] if o["id"] == order["id"])
    assert [(x["id"], x["parent_line_id"], x["modifier_id"]) for x in exported["lines"]] == [
        (fid(10), None, None),
        (fid(11), fid(10), m.butter_chicken),
        (fid(12), fid(11), m.medium),
        (fid(18), fid(11), m.ghee),
    ]
    assert sorted(
        (x["modifier_id"], x["modifier_group_id"]) for x in bundle["menu"]["modifier_modifier_groups"]
    ) == sorted([(m.butter_chicken, m.spice), (m.butter_chicken, m.addons)])
    rows = c.get(f"/export/{m.venue.location_id}/csv/order_lines", headers=ADMIN).text.splitlines()
    assert rows[0].split(",")[:3] == ["order_id", "id", "parent_line_id"]
    assert f"{order['id']},{fid(18)},{fid(11)}," in rows[4]


def test_the_closeout_counts_sub_modifiers_per_unit(ctx: Ctx) -> None:
    c, m, _, _ = ctx
    h = auth(m.venue.token)
    lines = _thali(m)
    lines[3]["category_snapshot"] = "Extras"  # the ghee reports in its own class
    order = _place(c, m, lines, business_date="2026-11-19")
    paid = c.post(f"/orders/{order['id']}/pay", json={**_cmd(2), "payment_id": new_ulid()}, headers=h)
    assert paid.status_code == 200, paid.text
    closeout = c.get(
        f"/reports/{m.venue.location_id}/closeout", params={"business_date": "2026-11-19"}, headers=h
    ).json()
    # 2 thali x 1 curry x 2 ghee x $1.50; the free curry and spice sit in the thali's class.
    assert closeout["revenue_by_class_cents"] == {"Mains": 4400, "Extras": 600}
    assert (closeout["gross_sales_cents"], closeout["gst_cents"]) == (5000, 455)


# --- the tree helpers ------------------------------------------------------------------


@dataclass(frozen=True)
class _L:
    id: str
    parent_line_id: str | None = None
    quantity: int = 1
    unit_price_cents: int = 0


def test_walking_and_cutting_the_line_tree() -> None:
    lines = [_L("a"), _L("b"), _L("a1", "a"), _L("b1", "b"), _L("a2", "a"), _L("a1x", "a1"),
             _L("lost", "nowhere")]
    assert [(x.id, depth) for x, depth in walk(lines)] == [
        ("a", 0), ("a1", 1), ("a1x", 2), ("a2", 1), ("b", 0), ("b1", 1),
    ]
    assert [(x.id, d) for x, d in walk(lines, orphans_as_roots=True)][-1] == ("lost", 0)
    assert subtree_ids(lines, ["a"]) == {"a", "a1", "a1x", "a2"}
    assert subtree_ids(lines, ["a1", "b"]) == {"a1", "a1x", "b", "b1"}
    # A line whose parent isn't among the lines counts as its own quantity.
    priced = [_L("i", None, 3), _L("m", "i", 2, 100), _L("s", "m", 4, 25), _L("o", "gone", 5, 10)]
    assert extended_quantities(priced) == {"i": 3, "m": 6, "s": 24, "o": 5}
    assert total_cents(priced) == 6 * 100 + 24 * 25 + 5 * 10


# --- an order without nesting is exactly what it was -----------------------------------

# Captured from the code before nested modifiers existed, for the scenario below.
ESC_HEAD = "\x1b@\x1ba\x01\x1bE\x01\x1d!\x11{heading} #1000\n\x1d!\x11Table 7\n\x1d!\x00\x1bE\x00\x1ba\x00"
TICKET = ESC_HEAD + "pos / dine_in\n2026-11-19\n--------------------------------\n{body}\n\n\n\x1dV\x00"
ONE_LEVEL_RECEIPT = (
    "\x1b@\x1ba\x01\x1bE\x01Brisbane CBD\n\x1bE\x00\n\x1bE\x01RECEIPT\n\x1bE\x00\x1ba\x00"
    "Order #1000  Table 7\nORDERED\n------------------------------------------\n"
    "2x Masala Dosa                      $37.00\n"
    "  + Hot                                   \n"
    "  + 2x Butter                        $4.00\n"
    "  + No onion                              \n"
    "3x Lassi                            $18.00\n"
    "  + 2x No ice                        $3.00\n"
    "------------------------------------------\n"
    "\x1bE\x01TOTAL                               $62.00\n"
    "\x1bE\x00Includes GST                         $3.73\n"
    "\x1bE\x01Still owing                         $62.00\n"
    "\x1bE\x00\n\x1ba\x01Printed PRINTED\n\n\n\n\x1dV\x00"
)


def _line_payload(line_id: str, name: str, price: int, **over: Any) -> dict[str, Any]:
    return {
        "category_snapshot": None, "course_number": None, "id": line_id,
        "kitchen_name_snapshot": None, "menu_item_id": None, "modifier_id": None,
        "name_snapshot": name, "parent_line_id": None, "quantity": 1, "seat_number": None,
        "tax_rate_snapshot": 0.0, "unit_price_cents": price, **over,
    }


def test_a_one_level_order_is_exactly_what_it_was() -> None:
    engine = make_engine()
    printer = CapturePrinter()
    with Session(engine) as s:
        venue = seed_venue(s)
        loc = venue.location_id
        spice = create_modifier_group(s, location_id=loc, name="Spice level", min_select=1, max_select=1)
        extras = create_modifier_group(s, location_id=loc, name="Extras", max_select=2)
        create_modifier(s, group_id=spice.id, name="Mild")
        hot = create_modifier(s, group_id=spice.id, name="Hot", kitchen_name="HOT!")
        butter = create_modifier(s, group_id=extras.id, name="Butter", price_delta_cents=100)
        attach_modifier_group(s, menu_item_id=venue.item_id, modifier_group_id=spice.id)
        attach_modifier_group(s, menu_item_id=venue.item_id, modifier_group_id=extras.id)
        s.commit()
        order_id = fid(2)
        with api(engine, printer=printer) as c:
            h = auth(venue.token)
            placed = c.post("/orders", headers=h, json={
                "event_id": fid(1), "seq": 1, "order_id": order_id, "order_number": 1000,
                "channel": "pos", "fulfillment": "dine_in", "table_label": "7",
                "business_date": "2026-11-19",
                "lines": [
                    {"id": fid(10), "menu_item_id": venue.item_id, "quantity": 2,
                     "name_snapshot": "Masala Dosa", "kitchen_name_snapshot": "DOSA",
                     "unit_price_cents": 1850, "tax_rate_snapshot": 0.1, "category_snapshot": "Mains"},
                    {"id": fid(11), "parent_line_id": fid(10), "modifier_id": hot.id,
                     "name_snapshot": "Hot", "kitchen_name_snapshot": "HOT!", "unit_price_cents": 0,
                     "tax_rate_snapshot": 0.1, "category_snapshot": "Mains"},
                    {"id": fid(12), "parent_line_id": fid(10), "modifier_id": butter.id,
                     "quantity": 2, "name_snapshot": "Butter", "unit_price_cents": 100,
                     "tax_rate_snapshot": 0.1},
                    {"id": fid(13), "parent_line_id": fid(10), "name_snapshot": "No onion",
                     "unit_price_cents": 0},
                ],
            })
            assert placed.status_code == 200, placed.text
            body = placed.json()
            assert (body["total_cents"], body["subtotal_cents"], body["gst_cents"]) == (4100, 4100, 373)
            assert (body["balance_cents"], body["unsent_lines"], body["state"]) == (4100, 4, "open")
            assert body["lines"][2] == {
                "category": None, "course_number": None, "id": fid(12), "kitchen_name": None,
                "menu_item_id": None, "modifier_id": butter.id, "name": "Butter",
                "parent_line_id": fid(10), "quantity": 2, "removed": False, "seat_number": None,
                "sent": False, "tax_rate": 0.1, "unit_price_cents": 100,
            }

            def post(path: str, seq: int, event: int, **more: Any) -> Any:
                r = c.post(f"/orders/{order_id}/{path}", headers=h,
                           json={"event_id": fid(event), "seq": seq, **more})
                assert r.status_code == 200, r.text
                return r.json()

            post("lines", 2, 3, lines=[
                {"id": fid(20), "name_snapshot": "Chai", "unit_price_cents": 400,
                 "category_snapshot": "Drinks"},
                {"id": fid(21), "parent_line_id": fid(20), "name_snapshot": "Less sugar",
                 "unit_price_cents": 0},
            ])
            post("send-to-kitchen", 3, 4)
            first = _take(printer)
            post("lines", 4, 5, lines=[
                {"id": fid(30), "name_snapshot": "Lassi", "quantity": 3, "unit_price_cents": 600},
                {"id": fid(31), "parent_line_id": fid(30), "name_snapshot": "No ice",
                 "quantity": 2, "unit_price_cents": 50},
            ])
            post("send-to-kitchen", 5, 6)
            added = _take(printer)
            (screen,) = c.get(f"/locations/{loc}/kitchen", headers=h).json()
            post("remove-lines", 6, 7, line_ids=[fid(20)], reason="Changed mind")
            cancel = _take(printer)
            post("send-to-kitchen", 7, 8)
            reprint = _take(printer)
            receipt = c.get(f"/orders/{order_id}/receipt", headers=h).json()
            with Session(engine) as s2:
                stored = s2.get(Order, order_id)
                assert stored is not None
                built = dataclasses.replace(
                    build_receipt(s2, order_view(s2, stored)),
                    printed_at="PRINTED",
                    ordered_at="ORDERED",
                )
                receipt_bytes = encode_receipt(built).decode("latin-1")
            paid = post("pay", 8, 9, payment_id=fid(40))
            closeout = c.get(
                f"/reports/{loc}/closeout", params={"business_date": "2026-11-19"}, headers=h
            ).json()

        # Tickets, byte for byte.
        assert first == TICKET.format(
            heading="ORDER",
            body="2x DOSA\n  + HOT!\n  + 2x Butter\n  + No onion\n1x Chai\n  + Less sugar\n",
        )
        assert added == TICKET.format(heading="ADDED", body="3x Lassi\n  + 2x No ice\n")
        assert cancel == TICKET.format(heading="CANCEL", body="1x Chai\n  + Less sugar\n")
        assert reprint == TICKET.format(
            heading="REPRINT",
            body="2x DOSA\n  + HOT!\n  + 2x Butter\n  + No onion\n3x Lassi\n  + 2x No ice\n",
        )

        # The kitchen screen: the same keys and nothing more.
        assert screen["lines"] == [
            {"course_number": None, "id": fid(10), "name": "DOSA", "quantity": 2,
             "seat_number": None,
             "modifiers": [{"name": "HOT!", "quantity": 1}, {"name": "Butter", "quantity": 2},
                           {"name": "No onion", "quantity": 1}]},
            {"course_number": None, "id": fid(20), "name": "Chai", "quantity": 1,
             "seat_number": None, "modifiers": [{"name": "Less sugar", "quantity": 1}]},
            {"course_number": None, "id": fid(30), "name": "Lassi", "quantity": 3,
             "seat_number": None, "modifiers": [{"name": "No ice", "quantity": 2}]},
        ]

        # The receipt: the same JSON and the same bytes.
        assert receipt["lines"] == [
            {"amount_cents": 3700, "is_modifier": False, "name": "Masala Dosa", "quantity": 2},
            {"amount_cents": 0, "is_modifier": True, "name": "Hot", "quantity": 1},
            {"amount_cents": 400, "is_modifier": True, "name": "Butter", "quantity": 2},
            {"amount_cents": 0, "is_modifier": True, "name": "No onion", "quantity": 1},
            {"amount_cents": 1800, "is_modifier": False, "name": "Lassi", "quantity": 3},
            {"amount_cents": 300, "is_modifier": True, "name": "No ice", "quantity": 2},
        ]
        assert (receipt["total_cents"], receipt["gst_cents"], receipt["balance_cents"]) == (
            6200, 373, 6200,
        )
        assert receipt_bytes == ONE_LEVEL_RECEIPT

        # Totals and the day's report.
        assert paid == {
            "amount_cents": 6200, "balance_cents": 0, "currency": "AUD", "order_id": order_id,
            "order_state": "paid", "payment_id": fid(40), "provider": "cash", "replayed": False,
            "status": "captured", "tip_cents": 0,
        }
        assert closeout["revenue_by_class_cents"] == {"Mains": 4100, "uncategorized": 2100}
        assert (closeout["gross_sales_cents"], closeout["gst_cents"]) == (6200, 373)

        # The events: the same types and the same payloads, key for key.
        events = [(e.type, e.seq, e.payload) for e in s.scalars(select(Event).order_by(Event.seq))]
        assert events == [
            ("order.placed", 1, {
                "channel": "pos", "customer_id": None, "customer_note": None,
                "delivery_address": None, "fulfillment": "dine_in", "order_id": order_id,
                "order_number": 1000, "table_label": "7",
                "lines": [
                    _line_payload(fid(10), "Masala Dosa", 1850, category_snapshot="Mains",
                                  kitchen_name_snapshot="DOSA", menu_item_id=venue.item_id,
                                  quantity=2, tax_rate_snapshot=0.1),
                    _line_payload(fid(11), "Hot", 0, category_snapshot="Mains",
                                  kitchen_name_snapshot="HOT!", modifier_id=hot.id,
                                  parent_line_id=fid(10), tax_rate_snapshot=0.1),
                    _line_payload(fid(12), "Butter", 100, modifier_id=butter.id,
                                  parent_line_id=fid(10), quantity=2, tax_rate_snapshot=0.1),
                    _line_payload(fid(13), "No onion", 0, parent_line_id=fid(10)),
                ],
            }),
            ("order.lines_added", 2, {"order_id": order_id, "lines": [
                _line_payload(fid(20), "Chai", 400, category_snapshot="Drinks"),
                _line_payload(fid(21), "Less sugar", 0, parent_line_id=fid(20)),
            ]}),
            ("order.sent", 3, {"order_id": order_id, "line_ids": [
                fid(10), fid(11), fid(12), fid(13), fid(20), fid(21),
            ]}),
            ("order.lines_added", 4, {"order_id": order_id, "lines": [
                _line_payload(fid(30), "Lassi", 600, quantity=3),
                _line_payload(fid(31), "No ice", 50, parent_line_id=fid(30), quantity=2),
            ]}),
            ("order.sent", 5, {"order_id": order_id, "line_ids": [fid(30), fid(31)]}),
            ("order.lines_removed", 6, {"order_id": order_id, "line_ids": [fid(20)],
                                        "reason": "Changed mind"}),
            ("order.sent", 7, {"order_id": order_id, "line_ids": []}),
            ("order.paid", 8, {"order_id": order_id, "payment": {
                "amount_cents": 6200, "currency": "AUD", "external_ref": None, "id": fid(40),
                "provider": "cash", "status": "captured", "tip_cents": 0,
            }}),
        ]
        assert till_menu(s, loc).opened_groups == {}


def test_invalid_nesting_is_a_plain_error_from_the_service(ctx: Ctx) -> None:
    _, m, s, _ = ctx
    with pytest.raises(InvalidRequest) as exc:
        attach_group_to_modifier(s, modifier_id=m.medium, modifier_group_id=m.curry)
    assert exc.value.code == "invalid_nesting"
    assert "two levels deep" in str(exc.value)
