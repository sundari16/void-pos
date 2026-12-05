"""Rosters, the time clock and timesheets on screens: the API, the pay rules, the CSV."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterator
from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from support import ADMIN_TOKEN, Venue, api, auth, make_engine, seed_venue
from void_pos.ids import new_ulid
from void_pos.rostering.pay import RuleSet, WorkSpan, classify, estimate, price, unpaid_break
from void_pos.staff import create_staff

ADMIN = auth(ADMIN_TOKEN)
BNE = ZoneInfo("Australia/Brisbane")
MON, SAT, SUN = date(2026, 11, 2), date(2026, 11, 7), date(2026, 11, 8)
Ctx = tuple[TestClient, Venue, Session, dict[str, str]]


def at(day: date, hh: int, mm: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=BNE).astimezone(UTC)


def local(day: date, hh: int, mm: int = 0) -> str:
    """A venue-local datetime as the screens send it: no offset."""
    return f"{day.isoformat()}T{hh:02d}:{mm:02d}:00"


@pytest.fixture
def ctx() -> Iterator[Ctx]:
    engine = make_engine()
    with Session(engine) as s:
        venue = seed_venue(s)
        people = {
            "manager": create_staff(
                s, location_id=venue.location_id, name="Meera", role="manager", pin="9999"
            ).id,
            "asha": create_staff(
                s, location_id=venue.location_id, name="Asha", role="staff", pin="4821"
            ).id,
            "ben": create_staff(
                s, location_id=venue.location_id, name="Ben", role="staff", pin="1357"
            ).id,
        }
        s.commit()
        with api(engine) as client:
            yield client, venue, s, people


def admin(venue: Venue, path: str) -> str:
    return f"/admin/locations/{venue.location_id}/{path}"


def shift(client: TestClient, venue: Venue, staff_id: str, day: date, start: str, end: str) -> dict:  # type: ignore[type-arg]
    r = client.post(
        admin(venue, "shifts"),
        headers=ADMIN,
        json={"staff_id": staff_id, "day": day.isoformat(), "start": start, "end": end},
    )
    assert r.status_code == 201, r.text
    return r.json()  # type: ignore[no-any-return]


# --- pay arithmetic ---------------------------------------------------------------------


def test_neutral_rules_put_every_minute_in_ordinary() -> None:
    spans = [WorkSpan(at(SAT, 9), at(SAT, 17))]
    assert classify(spans, RuleSet(), "Australia/Brisbane") == {"ordinary": 480}
    lines, gross = estimate(spans, RuleSet(), "Australia/Brisbane", set(), 3000)
    assert gross == 8 * 3000 and [line.rate_class for line in lines] == ["ordinary"]


def test_weekend_evening_overtime_and_holiday_take_the_highest_rate() -> None:
    rules = RuleSet(
        saturday_pct=125,
        sunday_pct=150,
        public_holiday_pct=200,
        evening_from=time(18, 0),
        evening_to=time(22, 0),
        evening_pct=115,
        overtime_after_minutes=8 * 60,
        overtime_pct=150,
    )
    tz = "Australia/Brisbane"
    # Saturday 14:00-20:00: 4h Saturday (125), then 2h evening (115 < 125) stays Saturday.
    assert classify([WorkSpan(at(SAT, 14), at(SAT, 20))], rules, tz) == {"saturday": 360}
    # Monday 16:00-23:00: 2h ordinary, 4h evening, 1h ordinary (after 22:00).
    assert classify([WorkSpan(at(MON, 16), at(MON, 23))], rules, tz) == {
        "ordinary": 180,
        "evening": 240,
    }
    # A 10h Monday day: the last 2h are overtime.
    assert classify([WorkSpan(at(MON, 8), at(MON, 18))], rules, tz) == {
        "ordinary": 480,
        "overtime": 120,
    }
    # A shift across midnight into Sunday changes class at midnight.
    got = classify([WorkSpan(at(SAT, 22), at(SUN, 2))], rules, tz)
    assert got == {"saturday": 120, "sunday": 120}
    # A listed holiday beats the weekend.
    assert classify([WorkSpan(at(SAT, 9), at(SAT, 10))], rules, tz, {SAT}) == {"public_holiday": 60}


def test_unpaid_break_comes_out_and_totals_add_up() -> None:
    rules = RuleSet(break_after_minutes=300, break_minutes=30)
    assert unpaid_break(rules, 300) == 0
    assert unpaid_break(rules, 301) == 30
    assert unpaid_break(RuleSet(), 600) == 0
    spans = [WorkSpan(at(MON, 9), at(MON, 15), unpaid_break(rules, 360))]
    lines, gross = price(classify(spans, rules, "Australia/Brisbane"), rules, 2500)
    assert sum(line.minutes for line in lines) == 330
    assert gross == sum(line.cents or 0 for line in lines) == 13750
    assert price({"ordinary": 60}, rules, None)[1] is None


# --- shifts and the roster --------------------------------------------------------------


def test_roster_add_change_remove_and_totals(ctx: Ctx) -> None:
    client, venue, _, who = ctx
    client.put(f"/admin/staff/{who['asha']}/pay-rate", headers=ADMIN, json={"hourly_rate_cents": 3000})
    made = shift(client, venue, who["asha"], MON, "09:00", "17:00")
    assert made["minutes"] == 480 and made["start"] == "09:00" and not made["ends_next_day"]
    overnight = shift(client, venue, who["asha"], SAT, "20:00", "02:00")
    assert overnight["ends_next_day"] and overnight["minutes"] == 360

    r = client.get(
        admin(venue, "roster"), headers=ADMIN, params={"start": MON.isoformat(), "end": SUN.isoformat()}
    )
    body = r.json()
    asha = next(p for p in body["people"] if p["name"] == "Asha")
    assert asha["minutes"] == 840 and asha["cost_cents"] == 14 * 3000
    assert [p["name"] for p in body["people"]] == ["Asha", "Ben", "Meera"]
    assert body["missing_rates"] == [] and body["rates_set"] is True
    assert body["total_minutes"] == 840 and body["total_cost_cents"] == 42000
    assert next(d for d in body["days"] if d["day"] == MON.isoformat())["minutes"] == 480

    # A clash is refused, a change moves the shift, a removal takes it away.
    clash = client.post(
        admin(venue, "shifts"),
        headers=ADMIN,
        json={"staff_id": who["asha"], "day": MON.isoformat(), "start": "16:00", "end": "20:00"},
    )
    assert clash.status_code == 409 and clash.json()["code"] == "shift_overlap"
    moved = client.patch(
        f"/admin/shifts/{made['id']}", headers=ADMIN, json={"start": "10:00", "role": "front"}
    ).json()
    assert moved["start"] == "10:00" and moved["end"] == "17:00" and moved["role"] == "front"
    assert client.delete(f"/admin/shifts/{made['id']}", headers=ADMIN).status_code == 204
    assert client.delete(f"/admin/shifts/{made['id']}", headers=ADMIN).status_code == 404


def test_roster_shows_hours_without_a_cost_when_no_rate_is_set(ctx: Ctx) -> None:
    client, venue, _, who = ctx
    shift(client, venue, who["ben"], MON, "09:00", "13:00")
    body = client.get(
        admin(venue, "roster"), headers=ADMIN, params={"start": MON.isoformat(), "end": SUN.isoformat()}
    ).json()
    ben = next(p for p in body["people"] if p["name"] == "Ben")
    assert ben["minutes"] == 240 and ben["cost_cents"] is None
    assert body["rates_set"] is False and body["missing_rates"] == []


def test_copy_week_is_safe_to_press_twice(ctx: Ctx) -> None:
    client, venue, _, who = ctx
    shift(client, venue, who["asha"], MON, "09:00", "17:00")
    shift(client, venue, who["ben"], SAT, "20:00", "02:00")
    next_week = date(2026, 11, 9)
    first = client.post(
        admin(venue, "roster/copy"),
        headers=ADMIN,
        json={"from_start": MON.isoformat(), "to_start": next_week.isoformat()},
    ).json()
    assert len(first["created"]) == 2 and first["skipped"] == []
    assert {s["day"] for s in first["created"]} == {"2026-11-09", "2026-11-14"}
    second = client.post(
        admin(venue, "roster/copy"),
        headers=ADMIN,
        json={"from_start": MON.isoformat(), "to_start": next_week.isoformat()},
    ).json()
    assert second["created"] == [] and len(second["skipped"]) == 2
    odd = client.post(
        admin(venue, "roster/copy"),
        headers=ADMIN,
        json={"from_start": MON.isoformat(), "to_start": "2026-11-10"},
    )
    assert odd.status_code == 422


def test_roster_routes_are_admin_only(ctx: Ctx) -> None:
    client, venue, _, _ = ctx
    r = client.get(
        admin(venue, "roster"),
        headers=auth(venue.token),
        params={"start": MON.isoformat(), "end": SUN.isoformat()},
    )
    assert r.status_code == 403


# --- clock entries and timesheets -------------------------------------------------------


def add_entry(client: TestClient, venue: Venue, staff_id: str, day: date, a: int, b: int) -> dict:  # type: ignore[type-arg]
    r = client.post(
        admin(venue, "clock-entries"),
        headers=ADMIN,
        json={
            "staff_id": staff_id,
            "clock_in_at": local(day, a),
            "clock_out_at": local(day, b),
            "reason": "forgot to clock on",
        },
    )
    assert r.status_code == 201, r.text
    return r.json()  # type: ignore[no-any-return]


def test_a_correction_keeps_what_it_was_and_why(ctx: Ctx) -> None:
    client, venue, _, who = ctx
    entry = add_entry(client, venue, who["asha"], MON, 9, 17)
    assert entry["clock_in_local"] == "2026-11-02T09:00" and entry["worked_minutes"] == 480
    fixed = client.patch(
        f"/admin/clock-entries/{entry['id']}",
        headers=ADMIN,
        json={"clock_out_at": local(MON, 16), "break_minutes": 30, "reason": "left early"},
    )
    assert fixed.status_code == 200, fixed.text
    assert fixed.json()["worked_minutes"] == 420 and fixed.json()["break_minutes"] == 30
    kinds = [(c["action"], c["reason"]) for c in fixed.json()["changes"]]
    assert kinds == [("add", "forgot to clock on"), ("correct", "left early")]
    before = fixed.json()["changes"][1]["before"]
    assert before["break_minutes"] == 0 and before["clock_out_at"].startswith("2026-11-02T07:00")

    no_reason = client.patch(
        f"/admin/clock-entries/{entry['id']}", headers=ADMIN, json={"break_minutes": 5, "reason": " "}
    )
    assert no_reason.status_code == 422 and no_reason.json()["code"] == "reason_required"
    future = client.patch(
        f"/admin/clock-entries/{entry['id']}",
        headers=ADMIN,
        json={"clock_out_at": "2099-01-01T10:00:00", "reason": "typo"},
    )
    assert future.status_code == 422

    gone = client.post(
        f"/admin/clock-entries/{entry['id']}/remove", headers=ADMIN, json={"reason": "duplicate"}
    )
    assert gone.status_code == 204
    changes = client.get(admin(venue, "clock-changes"), headers=ADMIN).json()
    assert changes[0]["action"] == "remove" and changes[0]["before"]["break_minutes"] == 30


def test_timesheets_build_approve_reopen_and_freeze(ctx: Ctx) -> None:
    client, venue, _, who = ctx
    client.put(f"/admin/staff/{who['asha']}/pay-rate", headers=ADMIN, json={"hourly_rate_cents": 2000})
    client.put(
        admin(venue, "pay-rules"),
        headers=ADMIN,
        json={"saturday_pct": 150, "break_after_minutes": 300, "break_minutes": 30},
    )
    shift(client, venue, who["asha"], SAT, "09:00", "17:00")
    entry = add_entry(client, venue, who["asha"], SAT, 9, 17)

    built = client.post(
        admin(venue, "timesheets/build"),
        headers=ADMIN,
        json={"start": MON.isoformat(), "end": SUN.isoformat()},
    ).json()
    [sheet] = built["timesheets"]
    # Added by hand with no break given: the rule's 30 minutes unpaid applies.
    assert sheet["scheduled_minutes"] == 480 and sheet["worked_minutes"] == 480
    assert sheet["break_minutes"] == 30 and sheet["paid_minutes"] == 450
    assert [line["rate_class"] for line in sheet["pay_lines"]] == ["saturday"]
    assert sheet["estimated_gross_cents"] == 450 * 2000 * 150 // 6000 == 22500

    wrong = client.post(
        admin(venue, "timesheets/approve"),
        headers=ADMIN,
        json={"timesheet_ids": [sheet["id"]], "manager_pin": "4821"},
    )
    assert wrong.status_code == 403 and wrong.json()["code"] == "wrong_pin"
    ok = client.post(
        admin(venue, "timesheets/approve"),
        headers=ADMIN,
        json={"timesheet_ids": [sheet["id"]], "manager_pin": "9999"},
    )
    assert ok.status_code == 200 and ok.json()[0]["status"] == "approved"

    # Approved is frozen: the clock entry can't be fixed until it is reopened.
    frozen = client.patch(
        f"/admin/clock-entries/{entry['id']}",
        headers=ADMIN,
        json={"clock_out_at": local(SAT, 16), "reason": "left early"},
    )
    assert frozen.status_code == 409 and frozen.json()["code"] == "timesheet_approved"
    rebuilt = client.post(
        admin(venue, "timesheets/build"),
        headers=ADMIN,
        json={"start": SAT.isoformat(), "end": SAT.isoformat()},
    ).json()["timesheets"][0]
    assert rebuilt["status"] == "approved"

    assert client.post(f"/admin/timesheets/{sheet['id']}/reopen", headers=ADMIN).json()["status"] == "draft"
    fixed = client.patch(
        f"/admin/clock-entries/{entry['id']}",
        headers=ADMIN,
        json={"clock_out_at": local(SAT, 16), "reason": "left early"},
    )
    assert fixed.status_code == 200
    now = client.get(
        admin(venue, "timesheets"),
        headers=ADMIN,
        params={"start": SAT.isoformat(), "end": SAT.isoformat()},
    ).json()["timesheets"][0]
    assert now["worked_minutes"] == 420 and now["status"] == "draft"


def test_a_day_with_someone_still_on_cannot_be_approved(ctx: Ctx) -> None:
    client, venue, _, who = ctx
    r = client.post(
        admin(venue, "clock-entries"),
        headers=ADMIN,
        json={"staff_id": who["ben"], "clock_in_at": local(MON, 9), "reason": "forgot to clock on"},
    )
    assert r.status_code == 201
    built = client.post(
        admin(venue, "timesheets/build"),
        headers=ADMIN,
        json={"start": MON.isoformat(), "end": MON.isoformat()},
    ).json()
    assert built["open_days"] == [{"staff_id": who["ben"], "business_date": MON.isoformat()}]
    sheet = built["timesheets"][0]
    refused = client.post(
        admin(venue, "timesheets/approve"),
        headers=ADMIN,
        json={"timesheet_ids": [sheet["id"]], "manager_pin": "9999"},
    )
    assert refused.status_code == 409 and refused.json()["code"] == "still_clocked_on"


def test_csv_download_for_a_pay_period(ctx: Ctx) -> None:
    client, venue, _, who = ctx
    client.put(f"/admin/staff/{who['asha']}/pay-rate", headers=ADMIN, json={"hourly_rate_cents": 3000})
    add_entry(client, venue, who["asha"], MON, 9, 13)
    add_entry(client, venue, who["ben"], MON, 10, 12)
    client.post(
        admin(venue, "timesheets/build"),
        headers=ADMIN,
        json={"start": MON.isoformat(), "end": SUN.isoformat()},
    )
    r = client.get(
        admin(venue, "timesheets.csv"),
        headers=ADMIN,
        params={"start": MON.isoformat(), "end": SUN.isoformat()},
    )
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "timesheets-2026-11-02-to-2026-11-08.csv" in r.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(r.text)))
    asha = next(row for row in rows if row["Staff"] == "Asha")
    assert asha["Worked hours"] == "4.00" and asha["Estimated gross"] == "120.00"
    assert next(row for row in rows if row["Staff"] == "Ben")["Estimated gross"] == ""
    by_person = client.get(
        admin(venue, "timesheets.csv"),
        headers=ADMIN,
        params={"start": MON.isoformat(), "end": SUN.isoformat(), "by": "person"},
    )
    assert "Paid hours" in by_person.text.splitlines()[0]


# --- the till ---------------------------------------------------------------------------


def test_a_till_clocks_a_person_on_then_off_and_a_retry_changes_nothing(ctx: Ctx) -> None:
    client, venue, s, _who = ctx
    till = auth(venue.token)
    first_id, second_id = new_ulid(), new_ulid()

    on = client.post("/clock/punch", headers=till, json={"pin": "4821", "punch_id": first_id})
    assert on.status_code == 200, on.text
    assert on.json()["action"] == "in" and on.json()["name"] == "Asha" and not on.json()["replayed"]
    retry = client.post("/clock/punch", headers=till, json={"pin": "4821", "punch_id": first_id})
    assert retry.json()["action"] == "in" and retry.json()["replayed"] is True

    now = client.get("/clock/on-now", headers=till).json()
    assert [p["name"] for p in now] == ["Asha"]

    # Straight away is too soon to clock off (an accidental double tap).
    too_soon = client.post("/clock/punch", headers=till, json={"pin": "4821", "punch_id": second_id})
    assert too_soon.status_code == 409 and too_soon.json()["code"] == "just_clocked_in"

    from sqlalchemy import update

    from void_pos.models import ClockEntry

    s.execute(update(ClockEntry).values(clock_in_at=datetime(2026, 11, 2, 0, 0, tzinfo=UTC)))
    s.commit()
    off = client.post("/clock/punch", headers=till, json={"pin": "4821", "punch_id": second_id})
    assert off.status_code == 200 and off.json()["action"] == "out"
    assert off.json()["worked_minutes"] and off.json()["at_local"]
    again = client.post("/clock/punch", headers=till, json={"pin": "4821", "punch_id": second_id})
    assert again.json()["action"] == "out" and again.json()["replayed"] is True
    assert client.get("/clock/on-now", headers=till).json() == []


def test_a_wrong_pin_is_refused_and_throttled(ctx: Ctx) -> None:
    client, venue, _, _ = ctx
    till = auth(venue.token)
    for _ in range(5):
        r = client.post("/clock/punch", headers=till, json={"pin": "0000", "punch_id": new_ulid()})
        assert r.status_code == 403 and r.json()["code"] == "wrong_pin"
    blocked = client.post("/clock/punch", headers=till, json={"pin": "4821", "punch_id": new_ulid()})
    assert blocked.status_code == 429


def test_punch_needs_a_till_and_on_now_needs_a_location_for_the_admin(ctx: Ctx) -> None:
    client, venue, _, _ = ctx
    r = client.post("/clock/punch", headers=ADMIN, json={"pin": "4821", "punch_id": new_ulid()})
    assert r.status_code == 403
    assert client.get("/clock/on-now", headers=ADMIN).status_code == 404
    assert (
        client.get("/clock/on-now", headers=ADMIN, params={"location_id": venue.location_id}).json()
        == []
    )


def test_a_till_break_comes_from_the_unpaid_break_rule(ctx: Ctx) -> None:
    client, venue, s, _who = ctx
    client.put(admin(venue, "pay-rules"), headers=ADMIN, json={"break_after_minutes": 300, "break_minutes": 30})
    till = auth(venue.token)
    a, b = new_ulid(), new_ulid()
    client.post("/clock/punch", headers=till, json={"pin": "1357", "punch_id": a})
    from sqlalchemy import update

    from void_pos.models import ClockEntry

    s.execute(update(ClockEntry).values(clock_in_at=datetime(2026, 11, 2, 0, 0, tzinfo=UTC)))
    s.commit()
    off = client.post("/clock/punch", headers=till, json={"pin": "1357", "punch_id": b}).json()
    assert off["break_minutes"] == 30


# --- pay settings -----------------------------------------------------------------------


def test_pay_rules_default_to_neutral_and_reject_nonsense(ctx: Ctx) -> None:
    client, venue, _, who = ctx
    assert client.get(admin(venue, "pay-rules"), headers=ADMIN).json() == {
        "saturday_pct": 100, "sunday_pct": 100, "public_holiday_pct": 100,
        "evening_from": None, "evening_to": None, "evening_pct": 100,
        "overtime_after_minutes": None, "overtime_pct": 100,
        "break_after_minutes": None, "break_minutes": 0,
    }  # fmt: skip
    for bad in (
        {"saturday_pct": 50},
        {"evening_from": "18:00"},
        {"evening_pct": 120},
        {"overtime_pct": 150},
        {"break_after_minutes": 300, "break_minutes": 300},
    ):
        r = client.put(admin(venue, "pay-rules"), headers=ADMIN, json=bad)
        assert r.status_code == 422, bad
    ok = client.put(
        admin(venue, "pay-rules"),
        headers=ADMIN,
        json={"evening_from": "18:00", "evening_to": "22:00", "evening_pct": 120},
    )
    assert ok.status_code == 200 and ok.json()["evening_from"] == "18:00:00"

    h = client.post(
        admin(venue, "public-holidays"),
        headers=ADMIN,
        json={"holiday_date": "2026-12-25", "name": "Christmas Day"},
    )
    assert h.status_code == 201
    assert client.post(
        admin(venue, "public-holidays"), headers=ADMIN, json={"holiday_date": "2026-12-25"}
    ).status_code == 409
    assert len(client.get(admin(venue, "public-holidays"), headers=ADMIN).json()) == 1
    assert client.delete(f"/admin/public-holidays/{h.json()['id']}", headers=ADMIN).status_code == 204

    assert client.put(f"/admin/staff/{who['ben']}/pay-rate", headers=ADMIN, json={"hourly_rate_cents": 2750}).json()[
        "hourly_rate_cents"
    ] == 2750
    assert client.get(admin(venue, "pay-rates"), headers=ADMIN).json() == [
        {"staff_id": who["ben"], "hourly_rate_cents": 2750}
    ]
    assert client.put(f"/admin/staff/{who['ben']}/pay-rate", headers=ADMIN, json={}).json()[
        "hourly_rate_cents"
    ] is None
