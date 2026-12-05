from __future__ import annotations

import csv
import io
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from support import ADMIN_TOKEN, api, auth, make_engine
from void_pos.events import ingest_event
from void_pos.ids import new_ulid
from void_pos.models import ClockEntry, Device, Location, Org, RosteredShift
from void_pos.reporting import shift_closeout
from void_pos.reporting.range_reports import (
    payments_by_type,
    report_csv,
    resolve_range,
    sales_by_category,
    sales_by_channel,
    sales_by_day,
    sales_by_hour,
    sales_by_item,
    shift_report,
    staff_report,
)
from void_pos.staff import create_staff

D1, D2, D3 = date(2026, 11, 14), date(2026, 11, 15), date(2026, 11, 16)
T0 = datetime(2026, 11, 15, 2, 0, tzinfo=UTC)  # 12:00 in Brisbane


class Seed:
    def __init__(self, s: Session) -> None:
        org = Org(name="Madras Curry House")
        s.add(org)
        s.flush()
        loc = Location(org_id=org.id, name="Brisbane CBD", timezone="Australia/Brisbane")
        s.add(loc)
        s.flush()
        self.s, self.loc = s, loc.id
        self.till1 = self._till("Till 1", 1000)
        self.till2 = self._till("Till 2", 2000)
        self.asha = create_staff(s, location_id=loc.id, name="Asha", role="manager", pin="4821")
        self.ben = create_staff(s, location_id=loc.id, name="Ben", role="staff", pin="1357")
        self.seq = 0
        s.flush()

    def _till(self, name: str, start: int) -> str:
        d = Device(
            location_id=self.loc, name=name, order_number_start=start, order_number_end=start + 999
        )
        self.s.add(d)
        self.s.flush()
        return d.id

    def ev(
        self, till: str, day: date, minutes: int, type: str, payload: dict[str, Any]
    ) -> None:
        self.seq += 1
        res = ingest_event(
            self.s,
            {
                "event_id": new_ulid(),
                "device_id": till,
                "seq": self.seq,
                "location_id": self.loc,
                "business_date": day,
                "occurred_at": T0 + timedelta(minutes=minutes),
                "type": type,
                "payload": payload,
            },
        )
        assert res.status == "applied", res

    def order(
        self,
        till: str,
        day: date,
        minutes: int,
        *,
        name: str,
        category: str | None,
        qty: int,
        price: int,
        number: int,
        channel: str = "pos",
        provider: str | None = "cash",
        tip: int = 0,
    ) -> tuple[str, str]:
        order_id, pay_id = new_ulid(), new_ulid()
        self.ev(till, day, minutes, "order.placed", {
            "order_id": order_id, "order_number": number, "channel": channel,
            "fulfillment": "pickup",
            "lines": [{"id": new_ulid(), "parent_line_id": None, "quantity": qty,
                       "name_snapshot": name, "unit_price_cents": price,
                       "category_snapshot": category}]})
        if provider:
            self.ev(till, day, minutes + 1, "order.paid", {
                "order_id": order_id,
                "payment": {"id": pay_id, "provider": provider, "amount_cents": qty * price,
                            "tip_cents": tip}})
        return order_id, pay_id


@pytest.fixture
def seed() -> Iterator[Seed]:
    with Session(make_engine()) as s:
        z = Seed(s)
        # D1 (Sat): till 1 sells 2 dosas by cash and a drink on the web by card.
        z.order(z.till1, D1, 0, name="Dosa", category="Mains", qty=2, price=1800, number=1000)
        z.order(z.till1, D1, 120, name="Lassi", category="Drinks", qty=1, price=600, number=1001,
                channel="web", provider="external", tip=100)
        # D2 (Sun): till 1 sells a dosa; till 2 a QR order and a voided one, and a refund.
        z.order(z.till1, D2, 5, name="Dosa", category="Mains", qty=1, price=1800, number=1002)
        qr_order, pay = z.order(z.till2, D2, 10, name="Lassi", category="Drinks", qty=2, price=600,
                         number=2000, channel="qr")
        voided, _unpaid = z.order(z.till2, D2, 20, name="Dosa", category="Mains", qty=1, price=1800,
                            number=2001, provider=None)
        z.ev(z.till2, D2, 21, "order.voided", {
            "order_id": voided, "approved_by": z.asha.id, "approved_by_name": "Asha"})
        z.ev(z.till2, D2, 30, "order.refunded", {
            "order_id": qr_order, "approved_by": z.asha.id, "approved_by_name": "Asha",
            "refund": {"id": new_ulid(), "payment_id": pay, "amount_cents": 300,
                       "reason": "cold", "provider": "cash"}})
        # Time clock and roster for Ben on D2.
        clock_in = T0 - timedelta(hours=1)
        z.s.add(RosteredShift(location_id=z.loc, staff_id=z.ben.id, starts_at=clock_in,
                              ends_at=clock_in + timedelta(hours=8), business_date=D2))
        z.s.add(ClockEntry(location_id=z.loc, staff_id=z.ben.id, clock_in_at=clock_in,
                           clock_out_at=clock_in + timedelta(hours=8, minutes=30),
                           business_date=D2, break_minutes=30))
        z.s.commit()
        yield z


def test_by_day_ties_to_each_days_closeout(seed: Seed) -> None:
    data = sales_by_day(seed.s, seed.loc, D1, D3)
    assert [r["business_date"] for r in data["rows"]] == ["2026-11-14", "2026-11-15", "2026-11-16"]
    for row in data["rows"]:
        close = shift_closeout(seed.s, seed.loc, date.fromisoformat(row["business_date"]))
        assert row["sales_cents"] == close["paid_sales_cents"]
        assert row["orders"] == close["orders"]["paid"]
        assert row["voided_orders"] == close["orders"]["voided"]
        assert row["payments_cents"] == sum(close["payments_by_provider"].values())
    assert data["rows"][2]["sales_cents"] == 0  # a quiet day is still listed
    assert data["totals"]["sales_cents"] == 3600 + 600 + 1800 + 1200
    assert data["totals"]["refunds_cents"] == 300
    assert data["totals"]["tips_cents"] == 100
    assert data["totals"]["voided_orders"] == 1


def test_by_hour_uses_local_time(seed: Seed) -> None:
    data = sales_by_hour(seed.s, seed.loc, D1, D2)
    by_hour = {r["hour"]: r for r in data["rows"]}
    assert len(data["rows"]) == 24
    assert by_hour[12]["orders"] == 3 and by_hour[12]["sales_cents"] == 3600 + 1800 + 1200
    assert by_hour[14]["sales_cents"] == 600
    assert data["totals"]["sales_cents"] == 7200


def test_by_item_and_category_share(seed: Seed) -> None:
    items = sales_by_item(seed.s, seed.loc, D1, D2)
    assert [(r["name"], r["quantity"], r["sales_cents"]) for r in items["rows"]] == [
        ("Dosa", 3, 5400),
        ("Lassi", 3, 1800),
    ]
    assert items["rows"][0]["share_bp"] == 7500
    assert items["totals"]["paid_sales_cents"] == 7200
    cats = sales_by_category(seed.s, seed.loc, D1, D2)
    assert [(r["category"], r["sales_cents"]) for r in cats["rows"]] == [
        ("Mains", 5400),
        ("Drinks", 1800),
    ]


def test_by_channel_lists_every_channel(seed: Seed) -> None:
    rows = {r["channel"]: r for r in sales_by_channel(seed.s, seed.loc, D1, D2)["rows"]}
    assert set(rows) >= {"pos", "web", "qr", "aggregator", "voice"}
    assert (rows["pos"]["orders"], rows["pos"]["sales_cents"]) == (2, 5400)
    assert rows["web"]["sales_cents"] == 600
    assert rows["qr"]["sales_cents"] == 1200
    assert rows["voice"]["orders"] == 0


def test_by_payment_type(seed: Seed) -> None:
    rows = {r["provider"]: r for r in payments_by_type(seed.s, seed.loc, D1, D2)["rows"]}
    assert rows["cash"]["amount_cents"] == 3600 + 1800 + 1200
    assert rows["cash"]["refunds_cents"] == 300
    assert rows["external"]["tips_cents"] == 100


def test_by_shift_is_per_till_per_day(seed: Seed) -> None:
    data = shift_report(seed.s, seed.loc, D1, D2)
    rows = {(r["business_date"], r["till"]): r for r in data["rows"]}
    assert set(rows) == {("2026-11-14", "Till 1"), ("2026-11-15", "Till 1"),
                         ("2026-11-15", "Till 2")}
    till2 = rows[("2026-11-15", "Till 2")]
    assert (till2["orders"], till2["voided_orders"], till2["sales_cents"]) == (1, 1, 1200)
    assert till2["refunds_cents"] == 300 and till2["cash_cents"] == 1200
    assert rows[("2026-11-14", "Till 1")]["card_cents"] == 600
    assert data["totals"]["sales_cents"] == 7200
    assert data["not_recorded"]
    assert [r["name"] for r in data["staff_hours"]] == ["Ben"]


def test_by_staff_attributes_only_what_records_a_person(seed: Seed) -> None:
    data = staff_report(seed.s, seed.loc, D1, D2)
    rows = {r["name"]: r for r in data["rows"]}
    assert rows["Asha"]["voids"] == 1 and rows["Asha"]["voids_cents"] == 1800
    assert (rows["Asha"]["refunds"], rows["Asha"]["refunds_cents"]) == (1, 300)
    assert rows["Ben"]["days_worked"] == 1
    assert rows["Ben"]["paid_minutes"] == 8 * 60
    assert "sales_cents" not in rows["Ben"]
    assert len(data["not_recorded"]) >= 3


def test_csv_downloads(seed: Seed) -> None:
    for name in ("by-day", "by-hour", "by-item", "by-category", "by-channel", "by-payment",
                 "by-staff", "by-shift", "staff-hours"):
        text = report_csv(seed.s, seed.loc, name, D1, D2)
        assert next(iter(csv.reader(io.StringIO(text)))), name
    rows = list(csv.reader(io.StringIO(report_csv(seed.s, seed.loc, "by-day", D1, D2))))
    assert rows[0][:2] == ["Date", "Day"]
    assert rows[-1][0] == "Total" and rows[-1][4] == "72.00"
    items = list(csv.reader(io.StringIO(report_csv(seed.s, seed.loc, "by-item", D1, D2))))
    assert items[1] == ["Dosa", "Mains", "3", "54.00", "0.00", "75.0"]


def test_csv_does_not_run_formulas(seed: Seed) -> None:
    seed.order(seed.till1, D3, 0, name="=SUM(A1)", category=None, qty=1, price=100, number=1003)
    seed.s.commit()
    items = list(csv.reader(io.StringIO(report_csv(seed.s, seed.loc, "by-item", D3, D3))))
    assert items[1][0] == "'=SUM(A1)" and items[1][1] == "No category"


def test_range_rules(seed: Seed) -> None:
    location = seed.s.get(Location, seed.loc)
    assert location is not None
    with pytest.raises(Exception, match="before it starts"):
        resolve_range(location, D2, D1)
    with pytest.raises(Exception, match="at most"):
        resolve_range(location, date(2024, 1, 1), date(2026, 1, 1))
    one = resolve_range(location, D2, None)
    assert one.start == one.end == D2


def test_api_needs_admin_and_serves_json_and_csv(seed: Seed) -> None:
    seed.s.commit()
    engine = seed.s.get_bind()
    with api(engine) as client:  # type: ignore[arg-type]
        assert isinstance(client, TestClient)
        url = f"/reports/{seed.loc}/range/by-day?start={D1}&end={D2}"
        assert client.get(url).status_code in (401, 403)
        ok = client.get(url, headers=auth(ADMIN_TOKEN))
        assert ok.status_code == 200 and ok.json()["totals"]["sales_cents"] == 7200
        for name in ("by-hour", "by-item", "by-category", "by-channel", "by-payment",
                     "by-staff", "by-shift", "staff-hours"):
            r = client.get(f"/reports/{seed.loc}/range/{name}?start={D1}&end={D2}",
                           headers=auth(ADMIN_TOKEN))
            assert r.status_code == 200, (name, r.text)
        csv_r = client.get(f"/reports/{seed.loc}/range/by-day/csv?start={D1}&end={D2}",
                           headers=auth(ADMIN_TOKEN))
        assert csv_r.status_code == 200
        assert csv_r.headers["content-type"].startswith("text/csv")
        assert "attachment" in csv_r.headers["content-disposition"]
        bad = client.get(f"/reports/{seed.loc}/range/by-day?start={D2}&end={D1}",
                         headers=auth(ADMIN_TOKEN))
        assert bad.status_code == 422
        assert client.get(f"/reports/{seed.loc}/range/nope/csv",
                          headers=auth(ADMIN_TOKEN)).status_code == 404

