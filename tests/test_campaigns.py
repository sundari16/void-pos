from __future__ import annotations

import itertools
from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from support import ADMIN_TOKEN, Venue, api, auth, make_engine, seed_venue
from void_pos.clock import local_date
from void_pos.config import Settings
from void_pos.errors import InvalidRequest
from void_pos.marketing.audience import audience
from void_pos.marketing.campaigns import compose, run_campaign, save_draft
from void_pos.marketing.sender import CampaignMessage, SendResult
from void_pos.marketing.unsubscribe import make_token, read_token
from void_pos.models import Campaign, CampaignDelivery, Customer, Location, LoyaltyLedger, Order

_NUMBERS = itertools.count(1000)
SETTINGS = Settings(_env_file=None, admin_token=ADMIN_TOKEN)  # type: ignore[call-arg]


def _customer(s: Session, venue: Venue, **kw: object) -> Customer:
    kw.setdefault("marketing_opt_in", True)
    kw.setdefault("location_id", venue.location_id)
    c = Customer(org_id=venue.org_id, **kw)  # type: ignore[arg-type]
    s.add(c)
    s.flush()
    return c


def _order(s: Session, venue: Venue, customer: Customer, days_ago: int, n: int = 1) -> None:
    today = local_date("Australia/Brisbane")
    for _ in range(n):
        s.add(
            Order(
                location_id=venue.location_id, device_id=venue.device_id,
                customer_id=customer.id, order_number=next(_NUMBERS),
                business_date=today - timedelta(days=days_ago),
                channel="web", fulfillment="pickup", state="paid",
            )
        )
    s.flush()


@pytest.fixture()
def seeded():  # type: ignore[no-untyped-def]
    engine = make_engine()
    with Session(engine) as s:
        venue = seed_venue(s)
        loc = s.get(Location, venue.location_id)
        assert loc is not None
        loc.business_name = "Madras Curry House Pty Ltd"
        regular = _customer(s, venue, name="Ada Regular", phone="+61400000001", email="ada@x.io")
        _order(s, venue, regular, 2, n=3)
        lapsed = _customer(s, venue, name="Bo Lapsed", phone="+61400000002", email="bo@x.io")
        _order(s, venue, lapsed, 60)
        _customer(s, venue, name="Cy New", phone="+61400000003")  # never ordered, no email
        _customer(s, venue, name="Di Out", phone="+61400000004", marketing_opt_in=False)
        _order(s, venue, s.scalars(select(Customer).where(Customer.name == "Di Out")).one(), 1)
        s.add(LoyaltyLedger(location_id=venue.location_id, customer_id=regular.id,
                            points_delta=120, reason="earn"))
        s.commit()
    return engine, venue


def names(people):  # type: ignore[no-untyped-def]
    return sorted(p.customer.name for p in people)


def test_audiences(seeded) -> None:  # type: ignore[no-untyped-def]
    engine, venue = seeded
    with Session(engine) as s:
        loc = venue.location_id
        assert names(audience(s, loc, "sms", "all", None)) == ["Ada Regular", "Bo Lapsed", "Cy New"]
        assert names(audience(s, loc, "email", "all", None)) == ["Ada Regular", "Bo Lapsed"]
        assert names(audience(s, loc, "sms", "ordered_recent", 30)) == ["Ada Regular"]
        assert names(audience(s, loc, "sms", "lapsed", 30)) == ["Bo Lapsed", "Cy New"]
        assert names(audience(s, loc, "sms", "min_orders", 2)) == ["Ada Regular"]
        assert names(audience(s, loc, "sms", "min_points", 100)) == ["Ada Regular"]
        assert audience(s, loc, "sms", "min_points", 500) == []
        with pytest.raises(InvalidRequest):
            audience(s, loc, "sms", "lapsed", None)


def test_other_venues_customers_are_not_in_the_audience(seeded) -> None:  # type: ignore[no-untyped-def]
    engine, venue = seeded
    with Session(engine) as s:
        other = Location(org_id=venue.org_id, name="Other")
        s.add(other)
        s.flush()
        s.add(Customer(org_id=venue.org_id, location_id=other.id, name="Elsewhere",
                       phone="+61400000009", marketing_opt_in=True))
        s.commit()
        assert "Elsewhere" not in names(audience(s, venue.location_id, "sms", "all", None))
        assert names(audience(s, other.id, "sms", "all", None)) == ["Elsewhere"]


def test_one_phone_is_contacted_once(seeded) -> None:  # type: ignore[no-untyped-def]
    engine, venue = seeded
    with Session(engine) as s:
        _customer(s, venue, name="Twin", phone="+61400000001")
        s.commit()
        people = audience(s, venue.location_id, "sms", "all", None)
        assert [p.address for p in people].count("+61400000001") == 1


def test_token_cannot_be_forged() -> None:
    token = make_token(SETTINGS, "C" * 26, "L" * 26)
    assert token is not None
    assert read_token(SETTINGS, token) == ("C" * 26, "L" * 26)
    forged = "D" * 26 + token[26:]
    assert read_token(SETTINGS, forged) is None
    assert read_token(SETTINGS, token[:-1] + ("A" if token[-1] != "A" else "B")) is None
    other = Settings(_env_file=None, admin_token="another-admin-token-0123456789")  # type: ignore[call-arg]
    assert read_token(other, token) is None
    assert read_token(SETTINGS, "short") is None
    nosecret = Settings(_env_file=None)  # type: ignore[call-arg]
    assert make_token(nosecret, "C" * 26, "L" * 26) is None


def test_messages_name_the_business_and_carry_the_opt_out(seeded) -> None:  # type: ignore[no-untyped-def]
    engine, venue = seeded
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None, admin_token=ADMIN_TOKEN, public_web_url="https://eat.example.com.au/"
    )
    with Session(engine) as s:
        loc = s.get(Location, venue.location_id)
        assert loc is not None
        ada = s.scalars(select(Customer).where(Customer.name == "Ada Regular")).one()
        link = f"https://eat.example.com.au/unsubscribe/{make_token(settings, ada.id, loc.id)}"
        sms = compose(settings, loc, channel="sms", subject=None, body="Hi {name}, 2 for 1",
                      customer=ada, to="+61400000001", link=link)
        assert sms.body.startswith("Hi Ada, 2 for 1")
        assert "Madras Curry House Pty Ltd" in sms.body and link in sms.body
        mail = compose(settings, loc, channel="email", subject="Deals", body="Hello {name}",
                       customer=ada, to="ada@x.io", link=link)
        assert "Madras Curry House Pty Ltd" in mail.body and link in mail.body
        assert mail.subject == "Deals"


class Recorder:
    channel = "sms"

    def __init__(self, fail: set[str] | None = None) -> None:
        self.sent: list[CampaignMessage] = []
        self.fail = fail or set()

    def send(self, message: CampaignMessage) -> SendResult:
        self.sent.append(message)
        if message.to in self.fail:
            return SendResult(to=message.to, status="failed", detail="bounced")
        return SendResult(to=message.to, status="sent", external_ref="ref")


def test_a_campaign_is_sent_once_and_recorded(seeded) -> None:  # type: ignore[no-untyped-def]
    engine, venue = seeded
    with Session(engine) as s:
        draft = save_draft(
            s, campaign=None, location_id=venue.location_id, channel="sms", subject=None,
            body="Hi {name}", kind="all", value=None, created_by="Back office",
        )
        s.commit()
        rec = Recorder(fail={"+61400000002"})
        done = run_campaign(s, SETTINGS, draft.id, sender=rec, sender_name="log")
        assert (done.status, done.recipients_count, done.sent_count, done.failed_count) == (
            "sent", 3, 2, 1,
        )
        rows = s.scalars(select(CampaignDelivery).where(CampaignDelivery.campaign_id == draft.id)).all()
        assert sorted((r.address, r.status) for r in rows)[1] == ("+61400000002", "failed")
        assert all("Opt out:" in m.body for m in rec.sent)
        with pytest.raises(Exception) as err:
            run_campaign(s, SETTINGS, draft.id, sender=rec, sender_name="log")
        assert getattr(err.value, "code", "") == "campaign_already_sent"
        assert len(rec.sent) == 3


def test_api_flow_preview_test_send_history(seeded) -> None:  # type: ignore[no-untyped-def]
    engine, venue = seeded
    h = auth(ADMIN_TOKEN)
    msg = {"location_id": venue.location_id, "channel": "sms", "body": "Hi {name}!",
           "audience_kind": "ordered_recent", "audience_value": 30}
    with api(engine) as c:
        p = c.post("/marketing/preview", json=msg, headers=h).json()
        assert p["count"] == 1 and "Ada" in p["sample"]["body"]
        assert p["sender"] == {"mode": "log", "real": False, "problem": None}
        assert p["link_public"] is False
        t = c.post("/marketing/test", headers=h, json={
            "location_id": venue.location_id, "channel": "sms", "body": "Hi {name}",
            "to": "+61411111111"}).json()
        assert t["status"] == "sent" and t["sender"]["real"] is False
        draft = c.post("/marketing/campaigns", json=msg, headers=h)
        assert draft.status_code == 201
        cid = draft.json()["id"]
        assert c.put(f"/marketing/campaigns/{cid}", headers=h,
                     json={**msg, "audience_kind": "all", "audience_value": None}).status_code == 200
        stale = c.post(f"/marketing/campaigns/{cid}/send", json={"expected_recipients": 1}, headers=h)
        assert stale.status_code == 409 and stale.json()["code"] == "audience_changed"
        sent = c.post(f"/marketing/campaigns/{cid}/send", json={"expected_recipients": 3}, headers=h)
        assert sent.status_code == 200
        body = sent.json()
        assert body["status"] == "sent" and body["sent_count"] == 3 and len(body["deliveries"]) == 3
        again = c.post(f"/marketing/campaigns/{cid}/send", json={}, headers=h)
        assert again.status_code == 409
        edit = c.put(f"/marketing/campaigns/{cid}", json=msg, headers=h)
        assert edit.status_code == 409
        hist = c.get("/marketing/campaigns", params={"location_id": venue.location_id}, headers=h)
        assert [x["id"] for x in hist.json()] == [cid]
        assert c.get(f"/marketing/campaigns/{cid}", headers=h).json()["deliveries"][0]["address"]


def test_marketing_needs_the_admin_token(seeded) -> None:  # type: ignore[no-untyped-def]
    engine, venue = seeded
    with api(engine) as c:
        assert c.get("/marketing/campaigns", params={"location_id": venue.location_id}).status_code == 401
        till = auth("till-1-token-for-the-test-suite")
        assert c.get("/marketing/campaigns", params={"location_id": venue.location_id},
                     headers=till).status_code == 403


def test_email_needs_a_subject(seeded) -> None:  # type: ignore[no-untyped-def]
    engine, venue = seeded
    with api(engine) as c:
        r = c.post("/marketing/test", headers=auth(ADMIN_TOKEN), json={
            "location_id": venue.location_id, "channel": "email", "body": "Hi", "to": "a@b.co"})
        assert r.status_code == 422 and r.json()["code"] == "subject_required"


def test_unsubscribe_and_undo(seeded) -> None:  # type: ignore[no-untyped-def]
    engine, venue = seeded
    with Session(engine) as s:
        ada = s.scalars(select(Customer).where(Customer.name == "Ada Regular")).one()
        ada_id = ada.id
    token = make_token(SETTINGS, ada_id, venue.location_id)
    with api(engine) as c:
        info = c.get(f"/online/unsubscribe/{token}").json()
        assert info == {"business_name": "Madras Curry House Pty Ltd", "subscribed": True}
        out = c.post(f"/online/unsubscribe/{token}").json()
        assert out["subscribed"] is False
        assert c.post(f"/online/unsubscribe/{token}").json()["subscribed"] is False
        with Session(engine) as s:
            cust = s.get(Customer, ada_id)
            assert cust is not None
            assert cust.marketing_opt_in is False and cust.marketing_opted_out_at is not None
            assert "Ada Regular" not in names(audience(s, venue.location_id, "sms", "all", None))
        assert c.post(f"/online/unsubscribe/{token}/undo").json()["subscribed"] is True
        with Session(engine) as s:
            cust = s.get(Customer, ada_id)
            assert cust is not None
            assert cust.marketing_opt_in is True and cust.marketing_opted_out_at is None
        assert c.post("/online/unsubscribe/" + "x" * 74).status_code == 404
        tampered = token[:-1] + ("A" if token and token[-1] != "A" else "B")  # type: ignore[index]
        assert c.post(f"/online/unsubscribe/{tampered}").status_code == 404


def test_owner_can_opt_a_customer_out(seeded) -> None:  # type: ignore[no-untyped-def]
    engine, venue = seeded
    with Session(engine) as s:
        cid = s.scalars(select(Customer).where(Customer.name == "Bo Lapsed")).one().id
    with api(engine) as c:
        r = c.put(f"/marketing/customers/{cid}/opt-in", json={"opt_in": False},
                  headers=auth(ADMIN_TOKEN))
        assert r.json() == {"opt_in": False}
        rows = c.get(f"/admin/locations/{venue.location_id}/customers", headers=auth(ADMIN_TOKEN)).json()
        assert {x["name"]: x["marketing_opt_in"] for x in rows}["Bo Lapsed"] is False
        assert Campaign.__tablename__ == "campaign"
