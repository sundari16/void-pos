"""Hub mode, always-on-box form: an upstream server and a hub (a replica of one venue), each
with its own database, wired together through the test client as a fake HTTP transport."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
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
from void_pos.ids import new_ulid
from void_pos.models import (
    Base,
    Device,
    DiningTable,
    Event,
    HubKey,
    KitchenStation,
    KitchenStationCategory,
    MenuCategorySchedule,
    MenuItem,
    Modifier,
    ModifierGroup,
    Order,
    Staff,
)
from void_pos.models.catalog import ModifierModifierGroup
from void_pos.staff import create_staff

TILL2_TOKEN = "till-2-token-for-the-test-suite"
MANAGER_PIN = "4821"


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


def _push(world: World) -> Any:
    with Session(world.hub_engine) as s:
        return hub_push(s, world.client)


def _status(world: World) -> dict[str, Any]:
    with Session(world.hub_engine) as s:
        return hub_status(s)


def _count(engine: Engine, model: Any) -> int:
    with Session(engine) as s:
        return int(s.scalar(select(func.count()).select_from(model)) or 0)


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
        assert c.get("/hub/bootstrap", headers=auth(key)).status_code == 401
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
        "unchanged": True,
    }
    with Session(world.up_engine) as s:
        s.get(MenuItem, world.venue.item_id).base_price_cents = 1900  # type: ignore[union-attr]
        s.commit()
    changed = world.up.get(
        "/hub/bootstrap", params={"cursor": first["digest"]}, headers=auth(world.key)
    ).json()
    assert changed["unchanged"] is False and changed["digest"] != first["digest"]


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

    # Their hub can't push events claiming my venue, nor events of my till as theirs.
    event = _placed(world.venue, seq=1)
    refused = world.up.post("/hub/replicate", json={"events": [event]}, headers=auth(other_key))
    assert (refused.status_code, refused.json()["code"]) == (403, "foreign_event")
    assert _count(world.up_engine, Event) == 0
    disguised = {**event, "location_id": other.location_id}
    acks = world.up.post(
        "/hub/replicate", json={"events": [disguised]}, headers=auth(other_key)
    ).json()["acks"]
    assert (acks[0]["status"], acks[0]["code"]) == ("rejected", "location_mismatch")
    assert _count(world.up_engine, Event) == 0
    # And their hub can't read my events.
    page = world.up.get("/hub/events", headers=auth(other_key)).json()
    assert page["events"] == []


def _placed(venue: Venue, *, seq: int, device_id: str | None = None) -> dict[str, Any]:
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
            "order_number": 1000 + seq,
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
    _pull(world)
    with Session(hub) as s:
        assert s.get(MenuItem, world.venue.item_id).name == "Ghee Roast Dosa"  # type: ignore[union-attr]
    assert _count(hub, DiningTable) == 0 and _count(hub, ModifierModifierGroup) == 0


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


def test_the_hub_catches_up_with_other_tills_and_does_not_send_those_back(world: World) -> None:
    # Till 2 opened an order upstream before the line dropped.
    with api(world.up_engine) as c:
        body = order_body(world.venue, seq=1, order_number=2000)
        placed = c.post("/orders", json=body, headers=auth(TILL2_TOKEN))
        assert placed.status_code == 200, placed.text
        upstream_order = placed.json()["id"]
    report = _pull(world)
    assert report.events_applied == 1
    with Session(world.hub_engine) as s:
        assert s.get(Order, upstream_order) is not None
    assert _status(world)["events_waiting"] == 0
    assert _push(world).sent == 0


# --- hub: selling offline, then replicating --------------------------------------------


def _sell_on_hub(world: World) -> tuple[str, CapturePrinter]:
    printer: CapturePrinter
    with _till_on_hub(world) as (c, printer):
        till = auth(world.venue.token)
        placed = c.post("/orders", json=order_body(world.venue, seq=1), headers=till)
        assert placed.status_code == 200, placed.text
        order = placed.json()
        sent = c.post(f"/orders/{order['id']}/send-to-kitchen", json=cmd(2), headers=till)
        assert sent.status_code == 200 and sent.json()["printed"] is True
        assert b"ORDER #1000" in printer.sent
        dosa = order["lines"][0]["id"]
        body = {**cmd(3), "line_ids": [dosa], "reason": "Burnt"}
        needs = c.post(f"/orders/{order['id']}/remove-lines", json=body, headers=till)
        assert (needs.status_code, needs.json()["code"]) == (403, "manager_pin_required")
        done = c.post(
            f"/orders/{order['id']}/remove-lines",
            json={**body, "manager_pin": MANAGER_PIN},
            headers=till,
        )
        assert done.status_code == 200, done.text  # the hub holds the PIN hashes
        paid = c.post(
            f"/orders/{order['id']}/pay",
            json={**cmd(4), "payment_id": new_ulid(), "amount_cents": 0, "method": "cash"},
            headers=till,
        )
        assert paid.status_code in (200, 422), paid.text
        return str(order["id"]), printer


def test_tills_sell_on_the_hub_offline_and_the_upstream_takes_it_all_once(world: World) -> None:
    _pull(world)
    order_id, _ = _sell_on_hub(world)
    waiting = _status(world)["events_waiting"]
    assert waiting >= 3

    report = _push(world)
    assert (report.sent, report.applied, report.rejected) == (waiting, waiting, 0)
    with Session(world.up_engine) as s:
        assert s.get(Order, order_id) is not None
        assert s.get(Device, world.venue.device_id).last_seq >= 3  # type: ignore[union-attr]
    up_events = _count(world.up_engine, Event)
    assert up_events == waiting
    status = _status(world)
    assert status["events_waiting"] == 0 and status["last_push_at"] is not None

    # Pushing again sends nothing; replaying the batch by hand changes nothing upstream.
    assert _push(world).sent == 0
    with Session(world.hub_engine) as s:
        wire = [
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
            for e in s.scalars(select(Event).order_by(Event.seq))
        ]
    replay = world.up.post("/hub/replicate", json={"events": wire}, headers=auth(world.key))
    assert {a["status"] for a in replay.json()["acks"]} == {"duplicate"}
    assert _count(world.up_engine, Event) == up_events

    # The till's own outbox later pushes the same events straight to the upstream: harmless.
    with api(world.up_engine) as c:
        pushed = c.post("/sync/push", json={"events": wire}, headers=auth(world.venue.token))
        assert pushed.status_code == 200, pushed.text
        assert {a["status"] for a in pushed.json()["acks"]} == {"duplicate"}
    assert _count(world.up_engine, Event) == up_events


def test_an_upstream_that_took_the_till_events_first_makes_the_hub_push_a_no_op(
    world: World,
) -> None:
    _pull(world)
    _sell_on_hub(world)
    with Session(world.hub_engine) as s:
        wire = [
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
            for e in s.scalars(select(Event).order_by(Event.seq))
        ]
    with api(world.up_engine) as c:  # the till got through to the upstream by itself first
        c.post("/sync/push", json={"events": wire}, headers=auth(world.venue.token))
    report = _push(world)
    assert report.applied == 0 and report.duplicate == report.sent and report.rejected == 0
    assert _count(world.up_engine, Event) == len(wire)


# --- failures and back-off ---------------------------------------------------------------


def test_a_revoked_key_stops_the_hub_and_says_so(world: World) -> None:
    _pull(world)
    _sell_on_hub(world)
    with Session(world.up_engine) as s:
        revoke_hub_key(s, world.key_id)
        s.commit()
    with Session(world.hub_engine) as s, pytest.raises(UpstreamRefused):
        hub_pull(s, world.client)
    with Session(world.hub_engine) as s, pytest.raises(UpstreamRefused):
        hub_push(s, world.client)
    status = _status(world)
    assert "refused" in str(status["last_pull_error"]) and "refused" in str(status["last_push_error"])
    assert status["events_waiting"] >= 3  # nothing lost; it waits for a working key


def _dead_client() -> HubClient:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    return HubClient("http://upstream", "vhub_x", http=httpx.Client(transport=httpx.MockTransport(refuse)))


def test_an_unreachable_upstream_is_reported_and_loses_nothing(world: World) -> None:
    _pull(world)
    _sell_on_hub(world)
    dead = _dead_client()
    with Session(world.hub_engine) as s, pytest.raises(UpstreamUnreachable):
        hub_push(s, dead)
    status = _status(world)
    assert status["events_waiting"] >= 3 and "can't reach" in str(status["last_push_error"])
    # The line comes back: the same events go through, resuming from the stored cursor.
    assert _push(world).sent == status["events_waiting"]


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


def test_a_server_that_is_not_a_hub_has_nothing_to_report() -> None:
    engine = make_engine()
    with Session(engine) as s:
        assert hub_status(s)["location_id"] is None
        with pytest.raises(Exception, match="pulled"):
            hub_push(s, _dead_client())
