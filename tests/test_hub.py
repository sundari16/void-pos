"""Hub mode, always-on-box form: an upstream server and a hub (a replica of one venue), each
with its own database, wired together through the test client as a fake HTTP transport."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from support import (
    ADMIN_TOKEN,
    CapturePrinter,
    Venue,
    add_till,
    api,
    auth,
    cmd,
    make_engine,
    order_body,
    seed_venue,
)
from void_pos.api import hub_router, install_error_handlers
from void_pos.api.deps import get_session
from void_pos.cli import main
from void_pos.clock import as_aware
from void_pos.config import Settings, get_settings
from void_pos.devices import issue_pairing_code, pair_device, revoke_device
from void_pos.errors import Conflict
from void_pos.hub import (
    HubClient,
    UpstreamRefused,
    UpstreamUnreachable,
    hub_loop,
    hub_pull,
    hub_push,
    hub_status,
    issue_hub_key,
    revoke_hub_key,
)
from void_pos.hub.upstream import TABLE_ORDER
from void_pos.ids import new_ulid
from void_pos.menu.history import remove_item_row
from void_pos.models import (
    Base,
    Customer,
    Device,
    DiningTable,
    Event,
    HubDeviceCounter,
    HubKey,
    HubState,
    KitchenStation,
    KitchenStationCategory,
    MenuCategorySchedule,
    MenuItem,
    Modifier,
    ModifierGroup,
    Order,
    OrderLine,
    Payment,
    Staff,
)
from void_pos.models.catalog import ModifierModifierGroup
from void_pos.staff import create_staff

TILL2_TOKEN = "till-2-token-for-the-test-suite"
MANAGER_PIN = "4821"
DOSAS_CENTS = 2 * 1850  # what order_body rings up


def _upstream_app(engine: Engine) -> FastAPI:
    """The upstream's hub routes on an app of their own, so the main app can serve the hub
    side of the same test at the same time."""
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(hub_router)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)

    def _session() -> Iterator[Session]:
        with sessions() as s:
            yield s

    settings = Settings(_env_file=None, admin_token=ADMIN_TOKEN)  # type: ignore[call-arg]
    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_settings] = lambda: settings
    return app


@dataclass
class World:
    up_engine: Engine
    hub_engine: Engine
    venue: Venue
    key: str
    key_id: str
    up: TestClient
    client: HubClient
    till2_id: str


def _client(up: TestClient, key: str) -> HubClient:
    return HubClient("http://upstream", key, http=_Rewrite(up))


class _Rewrite(httpx.Client):
    """Sends requests meant for ``http://upstream`` into the in-process upstream app."""

    def __init__(self, target: TestClient) -> None:
        super().__init__()
        self._target = target

    def request(self, method: str, url: Any, **kwargs: Any) -> httpx.Response:  # type: ignore[override]
        path = str(url).replace("http://upstream", "")
        return self._target.request(method, path, **kwargs)


class _Spy(HubClient):
    """The working client, remembering each batch it replicated."""

    def __init__(self, up: TestClient, key: str) -> None:
        super().__init__("http://upstream", key, http=_Rewrite(up))
        self.batches: list[list[str]] = []

    def replicate(self, events: list[dict[str, Any]]) -> dict[str, Any]:
        self.batches.append([e["type"] for e in events])
        return super().replicate(events)


class _Flaky(_Spy):
    """Fails one replicate call: before the batch leaves (``after_sending=False``), or after
    the upstream has taken it but before its answer gets back."""

    def __init__(self, up: TestClient, key: str, *, fail_on: int, after_sending: bool) -> None:
        super().__init__(up, key)
        self.fail_on = fail_on
        self.after_sending = after_sending
        self.calls = 0

    def replicate(self, events: list[dict[str, Any]]) -> dict[str, Any]:
        self.calls += 1
        if self.calls == self.fail_on:
            if self.after_sending:
                super().replicate(events)
            raise UpstreamUnreachable("the line dropped")
        return super().replicate(events)


@pytest.fixture
def world() -> Iterator[World]:
    up_engine = make_engine()
    hub_engine = make_engine()
    with Session(up_engine) as s:
        venue = seed_venue(s)
        till2 = add_till(
            s, venue.location_id, name="Till 2", token=TILL2_TOKEN, order_range=(2000, 2999)
        )
        create_staff(s, location_id=venue.location_id, name="Asha", role="manager", pin=MANAGER_PIN)
        s.add(DiningTable(location_id=venue.location_id, label="7", area="Patio", seats=4))
        s.add(MenuCategorySchedule(location_id=venue.location_id, category="Mains"))
        group = ModifierGroup(location_id=venue.location_id, name="Spice")
        s.add(group)
        s.flush()
        hot = Modifier(group_id=group.id, name="Hot", price_delta_cents=0)
        s.add(hot)
        s.flush()
        sub = ModifierGroup(location_id=venue.location_id, name="Heat level")
        s.add(sub)
        s.flush()
        s.add(ModifierModifierGroup(modifier_id=hot.id, modifier_group_id=sub.id))
        row, key = issue_hub_key(s, location_id=venue.location_id, name="Kitchen box")
        s.commit()
        key_id, till2_id = row.id, till2.id
    up = TestClient(_upstream_app(up_engine))
    yield World(up_engine, hub_engine, venue, key, key_id, up, _client(up, key), till2_id)


def _pull(world: World) -> Any:
    with Session(world.hub_engine) as s:
        return hub_pull(s, world.client)


def _push(world: World, client: HubClient | None = None, **kwargs: Any) -> Any:
    with Session(world.hub_engine) as s:
        return hub_push(s, client or world.client, **kwargs)


def _status(world: World) -> dict[str, Any]:
    with Session(world.hub_engine) as s:
        return hub_status(s)


def _count(engine: Engine, model: Any) -> int:
    with Session(engine) as s:
        return int(s.scalar(select(func.count()).select_from(model)) or 0)


def _wire(engine: Engine) -> list[dict[str, Any]]:
    """Every event in a database, as it travels, in the order it arrived."""
    with Session(engine) as s:
        return [
            {
                "event_id": e.event_id,
                "device_id": e.device_id,
                "seq": e.seq,
                "location_id": e.location_id,
                "business_date": e.business_date.isoformat(),
                "occurred_at": as_aware(e.occurred_at).isoformat(),
                "type": e.type,
                "payload": e.payload,
            }
            for e in s.scalars(select(Event).order_by(Event.received_at, Event.event_id))
        ]


@contextmanager
def _till_on_hub(world: World) -> Iterator[tuple[TestClient, CapturePrinter]]:
    printer = CapturePrinter()
    with api(world.hub_engine, printer=printer) as client:
        yield client, printer


# --- keys -------------------------------------------------------------------------


def test_only_a_hash_of_the_key_is_stored_and_it_can_be_revoked() -> None:
    engine = make_engine()
    with Session(engine) as s:
        venue = seed_venue(s)
        s.commit()
    with api(engine) as c:
        admin = auth(ADMIN_TOKEN)
        made = c.post(
            f"/admin/locations/{venue.location_id}/hub-keys", json={"name": "Box"}, headers=admin
        )
        assert made.status_code == 201, made.text
        key = made.json()["key"]
        assert key.startswith("vhub_")
        listed = c.get(f"/admin/locations/{venue.location_id}/hub-keys", headers=admin).json()
        assert [k["name"] for k in listed] == ["Box"]
        assert "key" not in listed[0] and "key_hash" not in listed[0]
        with Session(engine) as s:
            row = s.scalars(select(HubKey)).one()
            assert key not in (row.key_hash, row.id) and len(row.key_hash) == 64
        # A till's token can't manage hub keys, and a hub key is not a till token.
        till = auth(venue.token)
        assert c.get(f"/admin/locations/{venue.location_id}/hub-keys", headers=till).status_code == 403
        assert c.get("/sync/pull", headers=auth(key)).status_code == 401
        # And the admin token is not a hub key.
        assert c.get("/hub/bootstrap", headers=admin).status_code == 401

        gone = c.delete(f"/admin/hub-keys/{made.json()['id']}", headers=admin)
        assert gone.status_code == 200 and gone.json()["revoked_at"] is not None
        # Revoked: refused on every call, whichever one.
        assert c.get("/hub/bootstrap", headers=auth(key)).status_code == 401
        assert c.get("/hub/events", headers=auth(key)).status_code == 401
        event = _placed(venue, seq=1)
        refused = c.post("/hub/replicate", json={"events": [event]}, headers=auth(key))
        assert (refused.status_code, refused.json()["code"]) == (401, "invalid_hub_key")
        assert c.delete(f"/admin/hub-keys/{made.json()['id']}", headers=admin).status_code == 200
        assert c.delete("/admin/hub-keys/nope", headers=admin).status_code == 404
        assert (
            c.post(
                "/admin/locations/nope/hub-keys", json={"name": "x"}, headers=admin
            ).status_code
            == 404
        )


# --- upstream: bootstrap and replicate ----------------------------------------------


def test_bootstrap_needs_a_valid_key_and_refreshes_cheaply(world: World) -> None:
    assert world.up.get("/hub/bootstrap").status_code == 401
    assert world.up.get("/hub/bootstrap", headers=auth("vhub_wrong")).status_code == 401
    assert world.up.get("/hub/bootstrap", headers=auth(world.venue.token)).status_code == 401

    first = world.up.get("/hub/bootstrap", headers=auth(world.key)).json()
    assert first["unchanged"] is False
    assert {s["name"] for s in first["tables"]["staff"]} == {"Asha"}
    assert first["tables"]["staff"][0]["pin_hash"]  # the hub checks manager PINs offline
    assert all(d["token_hash"] for d in first["tables"]["device"])
    assert len(first["tables"]["modifier_modifier_group"]) == 1
    assert len(first["tables"]["menu_category_schedule"]) == 1

    again = world.up.get(
        "/hub/bootstrap", params={"cursor": first["digest"]}, headers=auth(world.key)
    ).json()
    assert again == {
        "location_id": world.venue.location_id,
        "digest": first["digest"],
        "generated_at": again["generated_at"],
        "counters": first["counters"],
        "unchanged": True,
    }
    with Session(world.up_engine) as s:
        s.get(MenuItem, world.venue.item_id).base_price_cents = 1900  # type: ignore[union-attr]
        s.commit()
    changed = world.up.get(
        "/hub/bootstrap", params={"cursor": first["digest"]}, headers=auth(world.key)
    ).json()
    assert changed["unchanged"] is False and changed["digest"] != first["digest"]


def test_bootstrap_holds_hashes_only_no_pairing_codes_and_one_venue(world: World) -> None:
    with Session(world.up_engine) as s:
        other = seed_venue(s, location_name="Elsewhere", token="other-till-token-for-the-suite")
        create_staff(s, location_id=other.location_id, name="Ravi", role="manager", pin="9135")
        s.add(DiningTable(location_id=other.location_id, label="99"))
        s.add(KitchenStation(location_id=other.location_id, name="Their grill"))
        s.add(MenuCategorySchedule(location_id=other.location_id, category="Their lunch"))
        s.add(Customer(org_id=other.org_id, location_id=other.location_id, name="Their regular"))
        s.add(Customer(org_id=world.venue.org_id, location_id=world.venue.location_id, name="Ours"))
        # A pairing code waiting to be used upstream: it is no business of the hub's.
        issue_pairing_code(s, s.get(Device, world.till2_id), ttl=timedelta(minutes=15))  # type: ignore[arg-type]
        s.commit()
    boot = world.up.get("/hub/bootstrap", headers=auth(world.key)).json()
    tables = boot["tables"]
    assert set(tables) == set(TABLE_ORDER)

    # One venue only, whatever the request says: the key decides, never a parameter.
    asked = world.up.get(
        "/hub/bootstrap", params={"location_id": other.location_id}, headers=auth(world.key)
    ).json()
    assert asked["location_id"] == world.venue.location_id and asked["digest"] == boot["digest"]
    for name, rows in tables.items():
        for row in rows:
            if "location_id" in row and name != "customer":
                assert row["location_id"] == world.venue.location_id, name
    assert [o["id"] for o in tables["org"]] == [world.venue.org_id]
    assert [c["name"] for c in tables["customer"]] == ["Ours"]
    text = json.dumps(boot)
    for theirs in (other.location_id, other.device_id, other.item_id, "Ravi", "Their"):
        assert theirs not in text

    # Hashes, never the secret itself; and no pairing codes at all.
    for secret in (world.venue.token, TILL2_TOKEN, world.key):
        assert secret not in text
    assert all(s["pin_hash"].startswith("scrypt$") for s in tables["staff"])
    assert all(len(d["token_hash"]) == 64 for d in tables["device"])
    for device in tables["device"]:
        assert not {"pairing_code_hash", "pairing_expires_at", "last_seq"} & set(device)
    assert "pairing" not in text
    assert {c["device_id"] for c in boot["counters"]} == {d["id"] for d in tables["device"]}


def test_a_key_opens_one_venue_only(world: World) -> None:
    with Session(world.up_engine) as s:
        other = seed_venue(s, location_name="Elsewhere", token="other-till-token-for-the-suite")
        _, other_key = issue_hub_key(s, location_id=other.location_id, name="Other box")
        s.commit()
    mine = world.up.get("/hub/bootstrap", headers=auth(world.key)).json()
    theirs = world.up.get("/hub/bootstrap", headers=auth(other_key)).json()
    assert mine["location_id"] == world.venue.location_id
    assert theirs["location_id"] == other.location_id
    mine_ids = {d["id"] for d in mine["tables"]["device"]}
    assert other.device_id not in mine_ids
    assert {i["location_id"] for i in mine["tables"]["menu_item"]} == {world.venue.location_id}

    # Their hub can't push events claiming my venue, nor events of my till dressed as theirs:
    # either refuses the whole batch, as /sync/push refuses a till's foreign events.
    event = _placed(world.venue, seq=1)
    refused = world.up.post("/hub/replicate", json={"events": [event]}, headers=auth(other_key))
    assert (refused.status_code, refused.json()["code"]) == (403, "foreign_event")
    disguised = {**event, "location_id": other.location_id}
    refused = world.up.post(
        "/hub/replicate", json={"events": [disguised]}, headers=auth(other_key)
    )
    assert (refused.status_code, refused.json()["code"]) == (403, "foreign_event")
    # One foreign event refuses its whole batch, the good event beside it included.
    theirs_ok = _placed(other, seq=1)
    refused = world.up.post(
        "/hub/replicate", json={"events": [theirs_ok, event]}, headers=auth(other_key)
    )
    assert refused.status_code == 403
    assert _count(world.up_engine, Event) == 0
    # And their hub can't read my events.
    world.up.post("/hub/replicate", json={"events": [event]}, headers=auth(world.key))
    assert _count(world.up_engine, Event) == 1
    page = world.up.get("/hub/events", headers=auth(other_key)).json()
    assert page["events"] == []


def _placed(
    venue: Venue, *, seq: int, device_id: str | None = None, order_number: int | None = None
) -> dict[str, Any]:
    return {
        "event_id": new_ulid(),
        "device_id": device_id or venue.device_id,
        "seq": seq,
        "location_id": venue.location_id,
        "business_date": "2026-11-15",
        "occurred_at": f"2026-11-15T10:00:0{seq}+00:00",
        "type": "order.placed",
        "payload": {
            "order_id": new_ulid(),
            "order_number": order_number or 1000 + seq,
            "channel": "pos",
            "fulfillment": "pickup",
            "lines": [
                {
                    "id": new_ulid(),
                    "menu_item_id": venue.item_id,
                    "quantity": 1,
                    "name_snapshot": "Masala Dosa",
                    "unit_price_cents": 1850,
                }
            ],
        },
    }


def _paid(placed: dict[str, Any], *, seq: int, device_id: str, at: str) -> dict[str, Any]:
    return {
        "event_id": new_ulid(),
        "device_id": device_id,
        "seq": seq,
        "location_id": placed["location_id"],
        "business_date": placed["business_date"],
        "occurred_at": at,
        "type": "order.paid",
        "payload": {
            "order_id": placed["payload"]["order_id"],
            "payment": {"id": new_ulid(), "provider": "cash", "amount_cents": 1850},
        },
    }


def test_replicate_is_idempotent_and_a_revoked_key_is_refused(world: World) -> None:
    events = [_placed(world.venue, seq=1), _placed(world.venue, seq=2)]
    first = world.up.post("/hub/replicate", json={"events": events}, headers=auth(world.key))
    assert [a["status"] for a in first.json()["acks"]] == ["applied", "applied"]
    again = world.up.post("/hub/replicate", json={"events": events}, headers=auth(world.key))
    assert [a["status"] for a in again.json()["acks"]] == ["duplicate", "duplicate"]
    assert _count(world.up_engine, Event) == 2 and _count(world.up_engine, Order) == 2

    # The same seq with a different event id is a clash, rejected, not applied twice.
    clash = {**_placed(world.venue, seq=1)}
    acks = world.up.post("/hub/replicate", json={"events": [clash]}, headers=auth(world.key))
    assert acks.json()["acks"][0]["code"] == "seq_conflict"

    with Session(world.up_engine) as s:
        revoke_hub_key(s, world.key_id)
        s.commit()
    refused = world.up.post("/hub/replicate", json={"events": events}, headers=auth(world.key))
    assert (refused.status_code, refused.json()["code"]) == (401, "invalid_hub_key")


def test_replicate_keeps_the_rules_a_tills_own_push_has(world: World) -> None:
    """Canonical order inside a batch, per-till sequence and order-number rules, and one
    bad event rejected without failing the rest."""
    placed = _placed(world.venue, seq=1)
    paid = _paid(placed, seq=1, device_id=world.till2_id, at="2026-11-15T10:00:09+00:00")
    out_of_range = _placed(world.venue, seq=2, order_number=5000)
    stranger = _placed(world.venue, seq=1, device_id=new_ulid())
    # Sent payment first: the upstream sorts the batch, so the order is there to be paid.
    batch = [paid, out_of_range, stranger, placed]
    acks = {
        a["event_id"]: a
        for a in world.up.post(
            "/hub/replicate", json={"events": batch}, headers=auth(world.key)
        ).json()["acks"]
    }
    assert acks[placed["event_id"]]["status"] == "applied"
    assert acks[paid["event_id"]]["status"] == "applied"
    assert acks[out_of_range["event_id"]]["code"] == "order_number_out_of_range"
    assert acks[stranger["event_id"]]["code"] == "unknown_device"
    with Session(world.up_engine) as s:
        assert s.get(Order, placed["payload"]["order_id"]).state == "paid"  # type: ignore[union-attr]
        # Each till's counter moved to its own last event, and only forwards.
        assert s.get(Device, world.venue.device_id).last_seq == 1  # type: ignore[union-attr]
        assert s.get(Device, world.till2_id).last_seq == 1  # type: ignore[union-attr]
    assert _count(world.up_engine, Event) == 2


def test_the_events_cursor_steps_past_history_the_hub_did_not_ask_for(world: World) -> None:
    old = [_placed(world.venue, seq=n) for n in (1, 2, 3)]
    world.up.post("/hub/replicate", json={"events": old}, headers=auth(world.key))
    page = world.up.get(
        "/hub/events", params={"since": "2026-12-01"}, headers=auth(world.key)
    ).json()
    assert page == {"events": [], "next_cursor": "3", "has_more": False}
    everything = world.up.get("/hub/events", params={"limit": 2}, headers=auth(world.key)).json()
    assert [e["seq"] for e in everything["events"]] == [1, 2] and everything["has_more"] is True
    rest = world.up.get(
        "/hub/events", params={"cursor": everything["next_cursor"]}, headers=auth(world.key)
    ).json()
    assert [e["seq"] for e in rest["events"]] == [3] and rest["next_cursor"] == "3"


# --- hub: pull -----------------------------------------------------------------------


def test_first_pull_bootstraps_the_hub_and_a_refresh_follows_upstream_edits(world: World) -> None:
    report = _pull(world)
    assert report.bootstrapped is True
    hub = world.hub_engine
    with Session(hub) as s:
        assert s.get(MenuItem, world.venue.item_id).name == "Masala Dosa"  # type: ignore[union-attr]
        assert s.scalars(select(Staff)).one().name == "Asha"
        assert s.scalars(select(Device).where(Device.id == world.venue.device_id)).one().token_hash
        assert s.scalars(select(DiningTable)).one().label == "7"
        assert _count(hub, ModifierModifierGroup) == 1
        assert _count(hub, MenuCategorySchedule) == 1
    assert _status(world)["last_pull_at"] is not None

    quiet = _pull(world)
    assert quiet.bootstrapped is False and quiet.rows_changed == 0

    # Upstream edits while the hub is serving: rename, remove a table, drop the nested link.
    with Session(world.up_engine) as s:
        s.get(MenuItem, world.venue.item_id).name = "Ghee Roast Dosa"  # type: ignore[union-attr]
        s.delete(s.scalars(select(DiningTable)).one())
        s.delete(s.scalars(select(ModifierModifierGroup)).one())
        s.commit()
    changed = _pull(world)
    assert changed.bootstrapped is True and changed.rows_changed == 3
    with Session(hub) as s:
        assert s.get(MenuItem, world.venue.item_id).name == "Ghee Roast Dosa"  # type: ignore[union-attr]
    assert _count(hub, DiningTable) == 0 and _count(hub, ModifierModifierGroup) == 0


def test_the_till_reads_the_same_menu_from_the_hub_as_from_the_upstream(world: World) -> None:
    """Items, modifier groups with the groups nested under a modifier, and category hours."""
    _pull(world)
    path = f"/locations/{world.venue.location_id}/menu"

    def menus() -> tuple[dict[str, Any], dict[str, Any]]:
        with api(world.up_engine) as c:
            upstream = c.get(path, headers=auth(world.venue.token))
            assert upstream.status_code == 200, upstream.text
        with _till_on_hub(world) as (c, _):
            on_hub = c.get(path, headers=auth(world.venue.token))
            assert on_hub.status_code == 200, on_hub.text
        # Everything but the clock reading each answer is stamped with.
        return (
            {k: v for k, v in on_hub.json().items() if k != "local_time"},
            {k: v for k, v in upstream.json().items() if k != "local_time"},
        )

    on_hub, upstream = menus()
    assert on_hub == upstream
    assert {g["name"] for g in on_hub["modifier_groups"]} == {"Spice", "Heat level"}
    assert "Heat level" in json.dumps(on_hub["modifier_groups"])
    assert [i["available_now"] for i in on_hub["items"]] == [True]

    # The category's selling hours change upstream (no day at all): the hub stops selling it.
    with Session(world.up_engine) as s:
        s.scalars(select(MenuCategorySchedule)).one().weekdays = 0
        s.commit()
    _pull(world)
    on_hub, upstream = menus()
    assert on_hub == upstream
    assert [i["available_now"] for i in on_hub["items"]] == [False]

    with _till_on_hub(world) as (c, _):
        tables = c.get(
            f"/admin/locations/{world.venue.location_id}/tables", headers=auth(ADMIN_TOKEN)
        ).json()
    assert [t["label"] for t in tables] == ["7"]


def test_kitchen_stations_follow_the_upstream(world: World) -> None:
    with Session(world.up_engine) as s:
        grill = KitchenStation(
            location_id=world.venue.location_id, name="Grill", printer_host="10.0.0.9", is_default=True
        )
        s.add(grill)
        s.flush()
        s.add(
            KitchenStationCategory(
                location_id=world.venue.location_id, station_id=grill.id, category="Mains"
            )
        )
        s.commit()
    _pull(world)
    with Session(world.hub_engine) as s:
        assert s.scalars(select(KitchenStation)).one().printer_host == "10.0.0.9"
        assert s.scalars(select(KitchenStationCategory)).one().category == "Mains"
    # The same category moves to another row upstream (new id): no clash on the hub.
    with Session(world.up_engine) as s:
        old = s.scalars(select(KitchenStationCategory)).one()
        station_id = old.station_id
        s.delete(old)
        s.flush()
        s.add(
            KitchenStationCategory(
                location_id=world.venue.location_id, station_id=station_id, category="Mains"
            )
        )
        s.commit()
        new_id = s.scalars(select(KitchenStationCategory)).one().id
    _pull(world)
    with Session(world.hub_engine) as s:
        assert s.scalars(select(KitchenStationCategory)).one().id == new_id


def test_a_dish_removed_upstream_leaves_the_hub_even_after_it_was_sold_there(world: World) -> None:
    _pull(world)
    sold = _sell_on_hub(world)
    with Session(world.up_engine) as s:
        remove_item_row(s, s.get(MenuItem, world.venue.item_id))  # type: ignore[arg-type]
        s.commit()
    _pull(world)
    with Session(world.hub_engine) as s:
        assert s.get(MenuItem, world.venue.item_id) is None  # no longer on the hub's menu
        lines = s.scalars(select(OrderLine).where(OrderLine.order_id == sold.paid)).all()
        dosa = next(line for line in lines if line.parent_line_id is None)
        assert dosa.menu_item_id is None and dosa.name_snapshot == "Masala Dosa"


def test_a_refresh_never_moves_a_tills_sequence_backwards(world: World) -> None:
    _pull(world)
    with _till_on_hub(world) as (c, _):
        placed = c.post("/orders", json=order_body(world.venue, seq=1), headers=auth(world.venue.token))
        assert placed.status_code == 200, placed.text
    with Session(world.up_engine) as s:
        s.get(MenuItem, world.venue.item_id).name = "Renamed"  # type: ignore[union-attr]
        s.commit()
    _pull(world)
    with Session(world.hub_engine) as s:
        assert s.get(Device, world.venue.device_id).last_seq == 1  # type: ignore[union-attr]


def test_a_till_is_never_handed_numbers_the_upstream_already_has(world: World) -> None:
    """The hub only holds recent orders. A till that sold upstream weeks ago and is then
    paired on the hub (or asks it where it is up to) must still carry on past those numbers,
    or the upstream would reject every sale that reused one."""
    weeks_ago = [_placed(world.venue, seq=n) for n in range(1, 8)]  # numbers 1001-1007
    with api(world.up_engine) as c:
        pushed = c.post("/sync/push", json={"events": weeks_ago}, headers=auth(world.venue.token))
        assert {a["status"] for a in pushed.json()["acks"]} == {"applied"}

    report = _pull(world)
    assert report.events_seen == 0 and _count(world.hub_engine, Order) == 0  # too old to copy
    with _till_on_hub(world) as (c, _):
        me = c.get("/devices/me", headers=auth(world.venue.token)).json()
        assert (me["device"]["last_seq"], me["next_order_number"]) == (7, 1008)
        other = c.get("/devices/me", headers=auth(TILL2_TOKEN)).json()
        assert (other["device"]["last_seq"], other["next_order_number"]) == (0, 2000)

    # More upstream since: a refresh with nothing else changed still brings the numbers.
    with api(world.up_engine) as c:
        c.post("/sync/push", json={"events": [_placed(world.venue, seq=8)]}, headers=auth(world.venue.token))
    assert _pull(world).bootstrapped is False
    with _till_on_hub(world) as (c, _):
        me = c.get("/devices/me", headers=auth(world.venue.token)).json()
        assert (me["device"]["last_seq"], me["next_order_number"]) == (8, 1009)
        # Pairing the till on the hub starts it from the same place.
        code = c.post(
            f"/admin/devices/{world.venue.device_id}/pairing-code", headers=auth(ADMIN_TOKEN)
        ).json()["pairing_code"]
        paired = c.post("/devices/pair", json={"pairing_code": code}).json()
        assert (paired["device"]["last_seq"], paired["next_order_number"]) == (8, 1009)
        # And the sale it then makes is one the upstream takes.
        sale = order_body(world.venue, seq=9, order_number=paired["next_order_number"])
        assert c.post("/orders", json=sale, headers=auth(paired["token"])).status_code == 200
    report = _push(world)
    assert (report.sent, report.applied, report.rejected) == (1, 1, 0)


def test_the_hub_catches_up_with_other_tills_and_does_not_send_those_back(world: World) -> None:
    # Till 2 opened a table upstream and sent it to the kitchen before the line dropped.
    with api(world.up_engine, printer=CapturePrinter()) as c:
        body = order_body(world.venue, seq=1, order_number=2000, table_label="7")
        placed = c.post("/orders", json=body, headers=auth(TILL2_TOKEN))
        assert placed.status_code == 200, placed.text
        upstream_order = placed.json()["id"]
        sent = c.post(f"/orders/{upstream_order}/send-to-kitchen", json=cmd(2), headers=auth(TILL2_TOKEN))
        assert sent.status_code == 200, sent.text
    report = _pull(world)
    assert report.events_applied == 2
    assert _status(world)["events_waiting"] == 0
    assert _push(world).sent == 0

    # On the hub the table is there for any till: on the order list, on the kitchen screen
    # (not printed a second time), and till 1 can take the payment.
    with _till_on_hub(world) as (c, printer):
        till = auth(world.venue.token)
        listed = c.get(f"/locations/{world.venue.location_id}/orders", headers=till).json()
        assert [(o["id"], o["table_label"]) for o in listed] == [(upstream_order, "7")]
        kitchen = c.get(f"/locations/{world.venue.location_id}/kitchen", headers=till).json()
        assert [t["order_id"] for t in kitchen] == [upstream_order]
        assert printer.jobs == 0
        paid = c.post(
            f"/orders/{upstream_order}/pay",
            json={**cmd(1), "payment_id": new_ulid(), "method": "cash"},
            headers=till,
        )
        assert paid.status_code == 200 and paid.json()["order_state"] == "paid"
    # Only the payment goes up; the upstream settles the table it opened.
    report = _push(world)
    assert (report.sent, report.applied) == (1, 1)
    with Session(world.up_engine) as s:
        assert s.get(Order, upstream_order).state == "paid"  # type: ignore[union-attr]


def test_a_box_serves_one_venue_and_refuses_a_second_venues_key(world: World) -> None:
    _pull(world)
    with Session(world.up_engine) as s:
        other = seed_venue(s, location_name="Elsewhere", token="other-till-token-for-the-suite")
        _, other_key = issue_hub_key(s, location_id=other.location_id, name="Other box")
        s.commit()
    with Session(world.hub_engine) as s, pytest.raises(Conflict, match="another venue"):
        hub_pull(s, _client(world.up, other_key))
    with Session(world.hub_engine) as s:
        assert s.get(Device, other.device_id) is None
    status = _status(world)
    assert status["location_id"] == world.venue.location_id
    assert "another venue" in str(status["last_pull_error"])


# --- hub: tills signing in -------------------------------------------------------------


def _pair_on_hub(c: TestClient, device_id: str) -> str:
    """Pair a till on the hub with a code issued on the hub; returns its token."""
    code = c.post(f"/admin/devices/{device_id}/pairing-code", headers=auth(ADMIN_TOKEN))
    assert code.status_code == 200, code.text
    paired = c.post("/devices/pair", json={"pairing_code": code.json()["pairing_code"]})
    assert paired.status_code == 200, paired.text
    return str(paired.json()["token"])


def _signed_in(c: TestClient, token: str) -> bool:
    return c.get("/devices/me", headers=auth(token)).status_code == 200


def test_a_till_paired_on_the_hub_stays_signed_in_until_the_upstream_revokes_it(
    world: World,
) -> None:
    """A till is told the hub's address on its pairing screen, so it pairs on the hub. That
    sign-in must outlive every later refresh of the hub's reference data."""
    _pull(world)
    with _till_on_hub(world) as (c, _):
        assert _signed_in(c, TILL2_TOKEN)  # the token it got upstream works here as it is
        hub_token = _pair_on_hub(c, world.till2_id)
        assert _signed_in(c, hub_token)
        assert not _signed_in(c, TILL2_TOKEN)  # pairing replaces a till's token, as always

    with Session(world.up_engine) as s:  # anything changes upstream: a full refresh
        s.get(MenuItem, world.venue.item_id).name = "Ghee Roast Dosa"  # type: ignore[union-attr]
        s.get(Device, world.till2_id).name = "Bar till"  # type: ignore[union-attr]
        s.commit()
    assert _pull(world).bootstrapped is True
    with _till_on_hub(world) as (c, _):
        assert _signed_in(c, hub_token) and not _signed_in(c, TILL2_TOKEN)
        me = c.get("/devices/me", headers=auth(hub_token)).json()
        assert me["device"]["name"] == "Bar till"  # the rest of the till's record still follows
        sale = order_body(world.venue, seq=1, order_number=2000)
        assert c.post("/orders", json=sale, headers=auth(hub_token)).status_code == 200
    assert _push(world).applied == 1

    with Session(world.up_engine) as s:  # the owner cuts the till off upstream
        revoke_device(s, world.till2_id)
        s.commit()
    _pull(world)
    with _till_on_hub(world) as (c, _):
        assert not _signed_in(c, hub_token)
        assert _signed_in(c, world.venue.token)  # the other till is untouched
        refused = c.post(f"/admin/devices/{world.till2_id}/pairing-code", headers=auth(ADMIN_TOKEN))
        assert (refused.status_code, refused.json()["code"]) == (409, "device_revoked")


def test_a_later_pairing_upstream_replaces_the_one_made_on_the_hub(world: World) -> None:
    _pull(world)
    with _till_on_hub(world) as (c, _):
        hub_token = _pair_on_hub(c, world.till2_id)
    with Session(world.up_engine) as s:
        code = issue_pairing_code(s, s.get(Device, world.till2_id), ttl=timedelta(minutes=15))  # type: ignore[arg-type]
        _, upstream_token = pair_device(s, code.code)
        s.commit()
    _pull(world)
    with _till_on_hub(world) as (c, _):
        assert _signed_in(c, upstream_token) and not _signed_in(c, hub_token)


def test_a_pairing_code_issued_on_the_hub_survives_a_refresh_and_works_once(world: World) -> None:
    _pull(world)
    with _till_on_hub(world) as (c, _):
        code = c.post(
            f"/admin/devices/{world.till2_id}/pairing-code", headers=auth(ADMIN_TOKEN)
        ).json()["pairing_code"]
    with Session(world.up_engine) as s:
        s.get(Device, world.till2_id).name = "Bar till"  # type: ignore[union-attr]
        s.commit()
    assert _pull(world).bootstrapped is True
    with _till_on_hub(world) as (c, _):
        assert c.post("/devices/pair", json={"pairing_code": code}).status_code == 200
        again = c.post("/devices/pair", json={"pairing_code": code})
        assert (again.status_code, again.json()["code"]) == (401, "invalid_pairing_code")
    # A code issued upstream is the upstream's: the hub was never sent it.
    with Session(world.up_engine) as s:
        theirs = issue_pairing_code(s, s.get(Device, world.venue.device_id), ttl=timedelta(minutes=15))  # type: ignore[arg-type]
        s.commit()
    _pull(world)
    with _till_on_hub(world) as (c, _):
        assert c.post("/devices/pair", json={"pairing_code": theirs.code}).status_code == 401


# --- hub: selling offline, then replicating --------------------------------------------


@dataclass
class Sold:
    paid: str
    voided: str
    events: int


def _sell(c: TestClient, printer: CapturePrinter, venue: Venue) -> Sold:
    """One table placed, sent to the kitchen and paid in cash; another voided with the
    manager's PIN. Five events."""
    till = auth(venue.token)
    placed = c.post("/orders", json=order_body(venue, seq=1), headers=till)
    assert placed.status_code == 200, placed.text
    order = placed.json()
    sent = c.post(f"/orders/{order['id']}/send-to-kitchen", json=cmd(2), headers=till)
    assert sent.status_code == 200 and sent.json()["printed"] is True
    assert b"ORDER #1000" in printer.sent
    paid = c.post(
        f"/orders/{order['id']}/pay",
        json={**cmd(3), "payment_id": new_ulid(), "method": "cash"},
        headers=till,
    )
    assert paid.status_code == 200, paid.text
    assert (paid.json()["order_state"], paid.json()["amount_cents"]) == ("paid", DOSAS_CENTS)

    second = c.post("/orders", json=order_body(venue, seq=4, order_number=1001), headers=till)
    assert second.status_code == 200, second.text
    void = {**cmd(5), "reason": "Customer left"}
    path = f"/orders/{second.json()['id']}/void"
    needs = c.post(path, json=void, headers=till)
    assert (needs.status_code, needs.json()["code"]) == (403, "manager_pin_required")
    wrong = c.post(path, json={**void, "manager_pin": "0000"}, headers=till)
    assert (wrong.status_code, wrong.json()["code"]) == (403, "wrong_pin")
    done = c.post(path, json={**void, "manager_pin": MANAGER_PIN}, headers=till)
    assert done.status_code == 200, done.text  # the hub holds the PIN hashes
    assert done.json()["state"] == "voided"
    return Sold(paid=str(order["id"]), voided=str(second.json()["id"]), events=5)


def _sell_on_hub(world: World) -> Sold:
    with _till_on_hub(world) as (c, printer):
        return _sell(c, printer, world.venue)


def _assert_upstream_has(world: World, sold: Sold) -> None:
    with Session(world.up_engine) as s:
        assert s.get(Order, sold.paid).state == "paid"  # type: ignore[union-attr]
        payment = s.scalars(select(Payment).where(Payment.order_id == sold.paid)).one()
        assert (payment.provider, payment.amount_cents, payment.status) == (
            "cash",
            DOSAS_CENTS,
            "captured",
        )
        assert s.get(Order, sold.voided).state == "voided"  # type: ignore[union-attr]
        assert s.get(Device, world.venue.device_id).last_seq == sold.events  # type: ignore[union-attr]
    assert _count(world.up_engine, Event) == sold.events
    assert _count(world.up_engine, Order) == 2 and _count(world.up_engine, Payment) == 1


def test_tills_sell_on_the_hub_offline_and_the_upstream_takes_it_all_once(world: World) -> None:
    _pull(world)
    sold = _sell_on_hub(world)
    assert _status(world)["events_waiting"] == sold.events
    assert _count(world.up_engine, Event) == 0  # the upstream has heard nothing yet

    report = _push(world)
    assert (report.sent, report.applied, report.rejected, report.other) == (sold.events, 5, 0, 0)
    _assert_upstream_has(world, sold)
    status = _status(world)
    assert status["events_waiting"] == 0 and status["last_push_at"] is not None
    assert status["events_sent_total"] == sold.events

    # Pushing again sends nothing; replaying the batch by hand changes nothing upstream.
    assert _push(world).sent == 0
    wire = _wire(world.hub_engine)
    replay = world.up.post("/hub/replicate", json={"events": wire}, headers=auth(world.key))
    assert {a["status"] for a in replay.json()["acks"]} == {"duplicate"}
    _assert_upstream_has(world, sold)

    # The till's own outbox later pushes the same events straight to the upstream: harmless.
    with api(world.up_engine) as c:
        pushed = c.post("/sync/push", json={"events": wire}, headers=auth(world.venue.token))
        assert pushed.status_code == 200, pushed.text
        assert {a["status"] for a in pushed.json()["acks"]} == {"duplicate"}
    _assert_upstream_has(world, sold)

    # And what came back down on the next pull is not sent up again.
    assert _pull(world).events_applied == 0
    assert _status(world)["events_waiting"] == 0 and _push(world).sent == 0


def test_an_upstream_that_took_the_till_events_first_makes_the_hub_push_a_no_op(
    world: World,
) -> None:
    _pull(world)
    sold = _sell_on_hub(world)
    wire = _wire(world.hub_engine)
    with api(world.up_engine) as c:  # the till got through to the upstream by itself first
        c.post("/sync/push", json={"events": wire}, headers=auth(world.venue.token))
    report = _push(world)
    assert report.applied == 0 and report.duplicate == report.sent and report.rejected == 0
    _assert_upstream_has(world, sold)


def test_tills_whose_clocks_disagree_replicate_in_the_order_the_hub_took_them(
    world: World,
) -> None:
    """Till 1's clock runs five minutes fast. It opens a table; till 2 takes the payment a
    moment later, stamped *earlier*. The upstream sorts a batch by those stamps, so sent as
    one batch the payment would arrive before its order and be set aside."""
    _pull(world)
    with _till_on_hub(world) as (c, _):
        opened = {**order_body(world.venue, seq=1), "occurred_at": "2026-12-20T02:05:00+00:00"}
        placed = c.post("/orders", json=opened, headers=auth(world.venue.token))
        assert placed.status_code == 200, placed.text
        order_id = placed.json()["id"]
        pay = {
            **cmd(1),
            "payment_id": new_ulid(),
            "method": "cash",
            "occurred_at": "2026-12-20T02:00:30+00:00",
        }
        paid = c.post(f"/orders/{order_id}/pay", json=pay, headers=auth(TILL2_TOKEN))
        assert paid.status_code == 200 and paid.json()["order_state"] == "paid"

    spy = _Spy(world.up, world.key)
    report = _push(world, spy)
    assert spy.batches == [["order.placed"], ["order.paid"]]
    assert (report.sent, report.applied, report.other) == (2, 2, 0)
    with Session(world.up_engine) as s:
        assert s.get(Order, order_id).state == "paid"  # type: ignore[union-attr]
        assert s.scalars(select(Payment)).one().amount_cents == DOSAS_CENTS


def test_sales_by_a_till_revoked_upstream_meanwhile_still_reach_the_upstream(world: World) -> None:
    """The hub could not know the till had been cut off; what it sold at the counter
    happened, so it is recorded. The till is refused once the hub hears."""
    _pull(world)
    with Session(world.up_engine) as s:
        revoke_device(s, world.venue.device_id)
        s.commit()
    sold = _sell_on_hub(world)
    _pull(world)
    with _till_on_hub(world) as (c, _):
        assert not _signed_in(c, world.venue.token)
    report = _push(world)
    assert (report.applied, report.rejected) == (sold.events, 0)
    _assert_upstream_has(world, sold)


# --- failures, resuming and back-off -------------------------------------------------------


def test_a_revoked_key_stops_the_hub_and_says_so(world: World) -> None:
    _pull(world)
    sold = _sell_on_hub(world)
    with Session(world.up_engine) as s:
        revoke_hub_key(s, world.key_id)
        s.commit()
    with Session(world.hub_engine) as s, pytest.raises(UpstreamRefused):
        hub_pull(s, world.client)
    with Session(world.hub_engine) as s, pytest.raises(UpstreamRefused):
        hub_push(s, world.client)
    status = _status(world)
    assert "refused" in str(status["last_pull_error"]) and "refused" in str(status["last_push_error"])
    assert status["events_waiting"] == sold.events  # nothing lost; it waits for a working key
    assert _count(world.up_engine, Event) == 0

    # A new key for the same venue picks up where the old one stopped.
    with Session(world.up_engine) as s:
        _, fresh = issue_hub_key(s, location_id=world.venue.location_id, name="Kitchen box 2")
        s.commit()
    assert _push(world, _client(world.up, fresh)).applied == sold.events
    _assert_upstream_has(world, sold)


def _dead_client() -> HubClient:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    return HubClient("http://upstream", "vhub_x", http=httpx.Client(transport=httpx.MockTransport(refuse)))


def test_an_unreachable_upstream_is_reported_and_loses_nothing(world: World) -> None:
    _pull(world)
    sold = _sell_on_hub(world)
    dead = _dead_client()
    with Session(world.hub_engine) as s, pytest.raises(UpstreamUnreachable):
        hub_push(s, dead)
    with Session(world.hub_engine) as s, pytest.raises(UpstreamUnreachable):
        hub_pull(s, dead)
    status = _status(world)
    assert status["events_waiting"] == sold.events
    assert "can't reach" in str(status["last_push_error"])
    assert "can't reach" in str(status["last_pull_error"])
    # The line comes back: the same events go through, resuming from the stored cursor.
    assert _push(world).applied == sold.events
    assert _status(world)["last_push_error"] is None
    _assert_upstream_has(world, sold)


def test_a_push_whose_answer_is_lost_goes_again_and_changes_nothing(world: World) -> None:
    """The crash window: the upstream took the batch, but the hub never stored its cursor
    (the answer was lost, or the process died first)."""
    _pull(world)
    sold = _sell_on_hub(world)
    lost = _Flaky(world.up, world.key, fail_on=1, after_sending=True)
    with Session(world.hub_engine) as s, pytest.raises(UpstreamUnreachable):
        hub_push(s, lost)
    _assert_upstream_has(world, sold)  # the upstream has it all
    status = _status(world)  # the hub does not know that
    assert status["events_waiting"] == sold.events and status["events_sent_total"] == 0
    assert "line dropped" in str(status["last_push_error"])

    report = _push(world)
    assert (report.sent, report.applied, report.duplicate) == (sold.events, 0, sold.events)
    _assert_upstream_has(world, sold)  # nothing doubled
    status = _status(world)
    assert status["events_waiting"] == 0 and status["last_push_error"] is None
    assert status["events_sent_total"] == sold.events


def test_a_push_that_fails_part_way_resumes_from_the_stored_cursor(world: World) -> None:
    _pull(world)
    sold = _sell_on_hub(world)
    flaky = _Flaky(world.up, world.key, fail_on=2, after_sending=False)
    with Session(world.hub_engine) as s, pytest.raises(UpstreamUnreachable):
        hub_push(s, flaky, batch_size=2)
    assert _count(world.up_engine, Event) == 2  # the first batch landed and was recorded
    assert _status(world)["events_waiting"] == sold.events - 2

    spy = _Spy(world.up, world.key)
    report = _push(world, spy, batch_size=2)
    assert [len(b) for b in spy.batches] == [2, 1]  # only what was left
    assert (report.sent, report.applied, report.duplicate) == (3, 3, 0)
    _assert_upstream_has(world, sold)
    assert _status(world)["events_waiting"] == 0


def test_an_answer_that_is_not_from_a_void_pos_server_counts_as_unreachable() -> None:
    def portal(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>Sign in to the venue Wi-Fi</html>")

    client = HubClient(
        "http://upstream", "vhub_x", http=httpx.Client(transport=httpx.MockTransport(portal))
    )
    with pytest.raises(UpstreamUnreachable, match="did not come from"):
        client.bootstrap(cursor=None)


def test_the_loop_backs_off_while_offline_and_recovers(world: World) -> None:
    _pull(world)
    waits: list[float] = []
    lines: list[str] = []
    sessions = sessionmaker(bind=world.hub_engine, expire_on_commit=False)
    dead = _dead_client()
    hub_loop(sessions, dead, interval=10, max_backoff=35, history_days=2,
             report=lines.append, sleep=waits.append, rounds=4)
    assert waits == [20, 35, 35]  # doubles, capped
    assert all("upstream not available" in line for line in lines)

    waits.clear()
    lines.clear()
    hub_loop(sessions, world.client, interval=10, max_backoff=35, history_days=2,
             report=lines.append, sleep=waits.append, rounds=2)
    assert waits == [10]
    assert lines[-1].startswith("synced")
    assert _status(world)["last_push_error"] is None


def test_the_loop_outlives_a_refresh_that_breaks_and_still_sends_the_sales(world: World) -> None:
    _pull(world)
    sold = _sell_on_hub(world)

    class _BadRefresh(_Spy):
        def bootstrap(self, *, cursor: str | None) -> dict[str, Any]:
            raise RuntimeError("a row the hub could not take")

    lines: list[str] = []
    waits: list[float] = []
    sessions = sessionmaker(bind=world.hub_engine, expire_on_commit=False)
    hub_loop(sessions, _BadRefresh(world.up, world.key), interval=10, max_backoff=60,
             history_days=2, report=lines.append, sleep=waits.append, rounds=2)
    assert waits == [20] and all(line.startswith("sync failed (RuntimeError") for line in lines)
    _assert_upstream_has(world, sold)  # the push half still ran
    status = _status(world)
    assert status["events_waiting"] == 0 and "RuntimeError" in str(status["last_pull_error"])


# --- CLI ----------------------------------------------------------------------------------


def test_hub_commands_on_the_command_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    url = f"sqlite:///{tmp_path / 'venue.db'}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        venue = seed_venue(s)
    engine.dispose()

    def run(*args: str) -> tuple[int, str, str]:
        code = main(["--database-url", url, *args])
        out, err = capsys.readouterr()
        return code, out, err

    code, out, _ = run("hub-key-issue", "--location", venue.location_id, "--name", "Back office box")
    assert code == 0 and "vhub_" in out
    code, out, _ = run("hub-key-list", "--location", venue.location_id)
    key_id = out.split()[0]
    assert "Back office box" in out and "active" in out
    code, out, _ = run("hub-key-revoke", "--key", key_id)
    assert code == 0
    code, out, _ = run("hub-key-list", "--location", venue.location_id)
    assert "revoked" in out
    code, out, _ = run("hub-status")
    assert code == 0 and "events_waiting: 0" in out
    code, _, err = run("hub-pull")
    assert code == 1 and "not set up as a hub" in err


def test_pull_push_sync_and_status_from_the_command_line(
    world: World,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = f"sqlite:///{tmp_path / 'hub.db'}"
    engine = create_engine(url, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    monkeypatch.setattr("void_pos.cli._hub_client", lambda: world.client)

    def run(*args: str) -> tuple[int, str, str]:
        code = main(["--database-url", url, *args])
        out, err = capsys.readouterr()
        return code, out, err

    try:
        code, out, _ = run("hub-push")
        assert code == 1  # nothing pulled yet
        code, out, _ = run("hub-pull")
        assert code == 0 and "reference data refreshed" in out, out
        code, out, _ = run("hub-pull")
        assert code == 0 and "reference data unchanged" in out
        printer = CapturePrinter()
        with api(engine, printer=printer) as c:
            sold = _sell(c, printer, world.venue)
        code, out, _ = run("hub-status")
        assert code == 0 and f"events_waiting: {sold.events}" in out
        code, out, _ = run("hub-push")
        assert code == 0 and "Pushed 5 event(s): 5 new, 0 already there, 0 rejected" in out, out
        _assert_upstream_has(world, sold)
        code, out, _ = run("hub-sync")
        assert code == 0 and "Pulled" in out and "Pushed 0 event(s)" in out
        code, out, _ = run("hub-status")
        assert "events_waiting: 0" in out and f"location_id: {world.venue.location_id}" in out
    finally:
        engine.dispose()


# --- inert unless set up ---------------------------------------------------------------------


def test_a_server_that_is_not_a_hub_has_nothing_to_report_and_writes_nothing() -> None:
    engine = make_engine()
    with Session(engine) as s:
        venue = seed_venue(s)
    with api(engine) as c:
        status = c.get("/hub/status", headers=auth(ADMIN_TOKEN))
        assert status.status_code == 200
        assert status.json()["location_id"] is None and status.json()["events_waiting"] == 0
        assert c.get("/hub/status", headers=auth(venue.token)).status_code == 403
        # No key was ever issued, so nothing opens the hub routes.
        for token in (ADMIN_TOKEN, venue.token, "vhub_anything"):
            assert c.get("/hub/bootstrap", headers=auth(token)).status_code == 401
            assert c.get("/hub/events", headers=auth(token)).status_code == 401
            sent = c.post("/hub/replicate", json={"events": [_placed(venue, seq=1)]}, headers=auth(token))
            assert sent.status_code == 401
        # And a till is told the same numbers as ever.
        me = c.get("/devices/me", headers=auth(venue.token)).json()
        assert (me["device"]["last_seq"], me["next_order_number"]) == (0, 1000)
    for table in (HubState, HubKey, HubDeviceCounter, Event):
        assert _count(engine, table) == 0
    with Session(engine) as s:
        assert hub_status(s)["location_id"] is None
        with pytest.raises(Exception, match="pulled"):
            hub_push(s, _dead_client())
