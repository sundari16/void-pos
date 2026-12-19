"""The web till's offline totals equal the server's, to the cent.

``web/src/lib/offline/offlineFixture.json`` holds an order rung up on a web till that could
not reach the server, with modifiers inside modifiers: the events the till saved to send
later, and the order as the till showed it (``expected``). The web test that writes the file
(``offlineFixture.test.ts``) pins both to what the till really produces.

This test is the other half. It replays those events on the real server the way the till
does once the connection is back (kitchen sends through their own route so the ticket
prints, everything else through ``/sync/push``), does it all a second time, and checks the
server comes to the same order: every total, every line, every payment, and one ticket per
kitchen send.
"""

from __future__ import annotations

import json
from itertools import groupby
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from support import CapturePrinter, Venue, api, auth, make_engine, seed_venue
from void_pos.menu import (
    attach_modifier_group,
    create_item,
    create_modifier,
    create_modifier_group,
)
from void_pos.menu.service import attach_group_to_modifier

FIXTURE = Path(__file__).parent.parent / "web" / "src" / "lib" / "offline" / "offlineFixture.json"


def _menu(s: Session, venue: Venue) -> dict[str, str]:
    """The menu the fixture's order was rung up from: a thali whose curry opens its own
    choices, and two plain items. Returns the id behind each of the fixture's names."""
    loc = venue.location_id
    thali = create_item(
        s, location_id=loc, name="Thali", base_price_cents=2200, category="Mains", tax_rate=0.1
    )
    naan = create_item(
        s, location_id=loc, name="Garlic Naan", base_price_cents=450, category="Mains", tax_rate=0.1
    )
    curry = create_modifier_group(s, location_id=loc, name="Choose curry", min_select=1, max_select=1)
    spice = create_modifier_group(s, location_id=loc, name="Spice level", min_select=1, max_select=1)
    addons = create_modifier_group(s, location_id=loc, name="Add-ons", max_select=2)
    butter_chicken = create_modifier(s, group_id=curry.id, name="Butter Chicken")
    dal = create_modifier(s, group_id=curry.id, name="Dal")
    mild = create_modifier(s, group_id=spice.id, name="Mild")
    medium = create_modifier(s, group_id=spice.id, name="Medium")
    ghee = create_modifier(s, group_id=addons.id, name="Extra ghee", price_delta_cents=150)
    attach_modifier_group(s, menu_item_id=thali.id, modifier_group_id=curry.id)
    attach_group_to_modifier(s, modifier_id=butter_chicken.id, modifier_group_id=spice.id)
    attach_group_to_modifier(s, modifier_id=butter_chicken.id, modifier_group_id=addons.id)
    s.commit()
    return {
        "thali": thali.id,
        "butter_chicken": butter_chicken.id,
        "dal": dal.id,
        "mild": mild.id,
        "medium": medium.id,
        "ghee": ghee.id,
        "dosa": venue.item_id,
        "naan": naan.id,
    }


def _fixture(venue: Venue, menu: dict[str, str]) -> dict[str, Any]:
    """The fixture with this venue's ids in place of the till's stand-ins."""
    text = FIXTURE.read_text(encoding="utf-8")
    real = {"device_id": venue.device_id, "location_id": venue.location_id, **menu}
    stand_ins: dict[str, str] = json.loads(text)["placeholders"]
    assert set(stand_ins) == set(real), "the fixture names an id this test doesn't supply"
    for name, stand_in in stand_ins.items():
        assert f'"{stand_in}"' in text, f"the fixture never uses its {name} id"
        text = text.replace(f'"{stand_in}"', f'"{real[name]}"')
    return dict(json.loads(text))


def _money(order: dict[str, Any]) -> dict[str, Any]:
    """What the till and the server must agree on (offlineFixture.test.ts picks the same)."""

    def pick(row: dict[str, Any], *keys: str) -> dict[str, Any]:
        return {key: row[key] for key in keys}

    return {
        **pick(
            order, "state", "order_number", "table_label", "subtotal_cents", "total_cents",
            "gst_cents", "balance_cents", "tips_cents", "unsent_lines",
        ),
        "lines": [
            pick(
                line, "id", "parent_line_id", "name", "quantity", "unit_price_cents", "sent",
                "removed",
            )
            for line in order["lines"]
        ],
        "adjustments": [pick(a, "id", "kind", "amount_cents") for a in order["adjustments"]],
        "payments": [
            pick(p, "payment_id", "provider", "amount_cents", "tip_cents")
            for p in order["payments"]
        ],
    }


def test_the_web_tills_offline_order_replays_to_the_same_totals() -> None:
    engine = make_engine()
    printer = CapturePrinter()
    with Session(engine) as s:
        venue = seed_venue(s)
        fixture = _fixture(venue, _menu(s, venue))
    saved: list[dict[str, Any]] = fixture["events"]
    order_id = saved[0]["event"]["payload"]["order_id"]
    till = auth(venue.token)

    with api(engine, printer=printer) as client:

        def replay() -> tuple[list[str], list[dict[str, Any]]]:
            """Send everything the till saved, in order, as the till does: each run of
            ordinary events in one push, each kitchen send through its own route."""
            acks: list[str] = []
            kitchen: list[dict[str, Any]] = []
            for kind, run in groupby(saved, key=lambda entry: entry["kind"]):
                events = [entry["event"] for entry in run]
                if kind == "kitchen":
                    for event in events:
                        body = {key: event[key] for key in ("event_id", "seq", "occurred_at")}
                        sent = client.post(
                            f"/orders/{order_id}/send-to-kitchen", json=body, headers=till
                        )
                        assert sent.status_code == 200, sent.text
                        kitchen.append(sent.json())
                else:
                    pushed = client.post("/sync/push", json={"events": events}, headers=till)
                    assert pushed.status_code == 200, pushed.text
                    acks += [ack["status"] for ack in pushed.json()["acks"]]
            return acks, kitchen

        acks, kitchen = replay()
        assert acks == ["applied"] * 6
        assert [(k["replayed"], k["lines_sent"], k["printed"]) for k in kitchen] == [
            (False, 5, True),
            (False, 5, True),
        ]
        assert printer.jobs == 2

        first = client.get(f"/orders/{order_id}", headers=till)
        assert first.status_code == 200, first.text
        assert _money(first.json()) == fixture["expected"]

        # The same again, as if the till had never heard the answers: nothing changes, and
        # nothing prints.
        acks, kitchen = replay()
        assert acks == ["duplicate"] * 6
        assert [k["replayed"] for k in kitchen] == [True, True]
        assert printer.jobs == 2
        again = client.get(f"/orders/{order_id}", headers=till)
        assert _money(again.json()) == fixture["expected"]
        assert again.json()["payments"] == first.json()["payments"]


def test_the_fixture_is_the_order_the_guide_describes() -> None:
    """Guards the fixture itself: a nested order, paid in full, with money worked out."""
    expected = json.loads(FIXTURE.read_text(encoding="utf-8"))["expected"]
    by_id = {line["id"]: line for line in expected["lines"]}
    depth_three = [
        line
        for line in expected["lines"]
        if line["parent_line_id"] and by_id[line["parent_line_id"]]["parent_line_id"]
    ]
    assert depth_three, "the fixture has no modifier inside a modifier"
    assert expected["state"] == "paid"
    assert (expected["subtotal_cents"], expected["total_cents"], expected["gst_cents"]) == (
        9650,
        11098,
        1009,
    )
