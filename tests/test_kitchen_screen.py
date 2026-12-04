"""The kitchen screen: what the kitchen has been sent and hasn't finished, and Done."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import func, select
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
from void_pos.clock import utcnow
from void_pos.config import settings
from void_pos.events import ingest_event
from void_pos.ids import new_ulid
from void_pos.models import Event

ROOT = Path(__file__).resolve().parents[1]
Ctx = tuple[TestClient, Venue, Session]


@pytest.fixture
def ctx() -> Iterator[Ctx]:
    engine = make_engine()
    with Session(engine) as s:
        venue = seed_venue(s)
        with api(engine) as client:
            yield client, venue, s


def _post(c: TestClient, venue: Venue, path: str, body: dict[str, Any]) -> Any:
    return c.post(path, json=body, headers=auth(venue.token))


def _place(c: TestClient, venue: Venue, seq: int, **extra: Any) -> dict[str, Any]:
    r = _post(c, venue, "/orders", order_body(venue, seq=seq, order_number=999 + seq, **extra))
    assert r.status_code == 200, r.text
    return dict(r.json())


def _send(c: TestClient, venue: Venue, order_id: str, seq: int) -> None:
    r = _post(c, venue, f"/orders/{order_id}/send-to-kitchen", cmd(seq))
    assert r.status_code == 200, r.text


def _queue(c: TestClient, venue: Venue) -> list[dict[str, Any]]:
    r = c.get(f"/locations/{venue.location_id}/kitchen", headers=auth(venue.token))
    assert r.status_code == 200, r.text
    return list(r.json())


def test_the_screen_lists_what_was_sent_longest_waiting_first(ctx: Ctx) -> None:
    c, venue, s = ctx
    first = _place(c, venue, 1, table_label="12")
    assert _queue(c, venue) == []  # rung up, not sent: the kitchen hasn't got it

    _send(c, venue, first["id"], 2)
    second = _place(c, venue, 3, fulfillment="pickup", customer_note="No onion")
    _send(c, venue, second["id"], 4)

    tickets = _queue(c, venue)
    assert [t["order_number"] for t in tickets] == [first["order_number"], second["order_number"]]
    top = tickets[0]
    assert (top["table_label"], top["fulfillment"], top["added"]) == ("12", "dine_in", False)
    assert [(line["name"], line["quantity"], line["modifiers"]) for line in top["lines"]] == [
        (TAMIL_DOSA, 2, [{"name": "Extra hot", "quantity": 1}])
    ]
    assert tickets[1]["customer_note"] == "No onion"

    url = f"/locations/{venue.location_id}/kitchen"
    assert len(c.get(url, headers=auth(ADMIN_TOKEN)).json()) == 2
    other = seed_venue(s, location_name="Gold Coast", token="gold-coast-till-token-kitchen")
    assert c.get(url, headers=auth(other.token)).status_code == 403


def test_done_clears_the_ticket_and_a_retry_changes_nothing(ctx: Ctx) -> None:
    c, venue, s = ctx
    order = _place(c, venue, 1)
    _send(c, venue, order["id"], 2)
    paid = _post(c, venue, f"/orders/{order['id']}/pay", {**cmd(3), "payment_id": new_ulid()})
    assert paid.json()["order_state"] == "paid"
    assert len(_queue(c, venue)) == 1  # paid at the counter, still to cook

    body = cmd(4)
    done = _post(c, venue, f"/orders/{order['id']}/ready", body)
    assert done.status_code == 200, done.text
    assert (done.json()["lines_ready"], done.json()["replayed"]) == (2, False)
    assert _queue(c, venue) == []

    retry = _post(c, venue, f"/orders/{order['id']}/ready", body)
    assert (retry.json()["lines_ready"], retry.json()["replayed"]) == (0, True)
    late = _post(c, venue, f"/orders/{order['id']}/ready", cmd(5))  # a second screen
    assert (late.json()["lines_ready"], late.json()["replayed"]) == (0, False)
    assert s.scalar(select(func.count()).select_from(Event).where(Event.type == "order.ready")) == 1
    state = c.get(f"/orders/{order['id']}", headers=auth(venue.token)).json()["state"]
    assert state == "paid"  # ready is about the food, not the bill


def test_items_added_later_come_back_as_an_added_ticket(ctx: Ctx) -> None:
    c, venue, _ = ctx
    order = _place(c, venue, 1, table_label="4")
    _send(c, venue, order["id"], 2)
    _post(c, venue, f"/orders/{order['id']}/ready", cmd(3))

    chai = {
        "id": new_ulid(),
        "menu_item_id": venue.item_id,
        "name_snapshot": "Masala Chai",
        "unit_price_cents": 450,
    }
    added = _post(c, venue, f"/orders/{order['id']}/lines", {**cmd(4), "lines": [chai]})
    assert added.status_code == 200, added.text
    assert _queue(c, venue) == []
    _send(c, venue, order["id"], 5)

    (ticket,) = _queue(c, venue)
    assert (ticket["added"], ticket["table_label"]) == (True, "4")
    assert [line["name"] for line in ticket["lines"]] == ["Masala Chai"]


def test_voided_orders_and_removed_items_leave_the_screen(ctx: Ctx) -> None:
    c, venue, _ = ctx
    gone = _place(c, venue, 1)
    _send(c, venue, gone["id"], 2)
    kept = _place(c, venue, 3)
    _send(c, venue, kept["id"], 4)

    void = _post(c, venue, f"/orders/{gone['id']}/void", {**cmd(5), "reason": "Walked out"})
    assert void.status_code == 200, void.text
    assert [t["order_id"] for t in _queue(c, venue)] == [kept["id"]]

    removed = _post(
        c,
        venue,
        f"/orders/{kept['id']}/remove-lines",
        {**cmd(6), "line_ids": [kept["lines"][0]["id"]], "reason": "Changed mind"},
    )
    assert removed.status_code == 200, removed.text
    assert _queue(c, venue) == []


def test_another_venues_till_cant_mark_an_order_ready(ctx: Ctx) -> None:
    c, venue, s = ctx
    order = _place(c, venue, 1)
    _send(c, venue, order["id"], 2)
    other = seed_venue(s, location_name="Gold Coast", token="gold-coast-till-token-ready")
    refused = c.post(f"/orders/{order['id']}/ready", json=cmd(1), headers=auth(other.token))
    assert refused.status_code == 404
    assert len(_queue(c, venue)) == 1


def test_ready_from_two_screens_applies_once(ctx: Ctx) -> None:
    c, venue, s = ctx
    order = _place(c, venue, 1)
    _send(c, venue, order["id"], 2)

    def ready(seq: int, line_ids: list[str]) -> Any:
        return ingest_event(
            s,
            {
                "event_id": new_ulid(),
                "device_id": venue.device_id,
                "seq": seq,
                "location_id": venue.location_id,
                "business_date": order["business_date"],
                "occurred_at": utcnow(),
                "type": "order.ready",
                "payload": {"order_id": order["id"], "line_ids": line_ids},
            },
        )

    line_ids = [line["id"] for line in order["lines"]]
    assert ready(3, line_ids).status == "applied"
    assert ready(4, line_ids).status == "duplicate"
    empty = ready(5, [])
    assert (empty.status, empty.code) == ("rejected", "invalid_payload")


def test_the_migration_marks_what_the_kitchen_already_had_as_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = f"sqlite:///{tmp_path / 'upgrade.db'}"
    monkeypatch.setattr(settings, "database_url", url)
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    command.upgrade(config, "f2a1b3c4d5e6")

    engine = sa.create_engine(url)
    o, loc, dev, a = "O" * 26, "L" * 26, "D" * 26, "A" * 26
    statements = [
        f"INSERT INTO org (id, name) VALUES ('{o}', 'MCH')",
        (f"INSERT INTO location (id, org_id, name, timezone) VALUES ('{loc}', '{o}', 'CBD', "
         "'Australia/Brisbane')"),
        (f"INSERT INTO device (id, location_id, name, order_number_start, order_number_end, "
         f"last_seq) VALUES ('{dev}', '{loc}', 'Till', 1, 9, 3)"),
        (f"INSERT INTO pos_order (id, location_id, device_id, order_number, business_date, "
         f"channel, fulfillment, state) VALUES ('{a}', '{loc}', '{dev}', 1, '2026-11-18', "
         "'pos', 'pickup', 'sent')"),
        *(
            f"INSERT INTO order_line (id, order_id, quantity, name_snapshot, unit_price_cents, "
            f"tax_rate_snapshot, sent_at) VALUES ('{lid}', '{a}', 1, 'x', 100, 0, {sent})"
            for lid, sent in (("1" * 26, "'2026-11-17 21:05:00'"), ("2" * 26, "NULL"))
        ),
    ]
    with engine.begin() as conn:
        for statement in statements:
            conn.execute(sa.text(statement))
    command.upgrade(config, "head")

    with engine.connect() as conn:
        ready = dict(conn.execute(sa.text("SELECT id, ready_at FROM order_line")).all())
    engine.dispose()
    assert str(ready["1" * 26]).startswith("2026-11-17 21:05")  # the screen starts empty
    assert ready["2" * 26] is None  # not sent yet: it will show once it is
