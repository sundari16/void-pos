"""The export leaves nothing behind.

``test_every_table_is_exported_or_excluded_with_a_reason`` walks every model. A table that
holds a venue's data and is in neither ``EXPORTED_TABLES`` nor ``EXCLUDED_TABLES`` (both in
``void_pos/export/service.py``) fails it. To fix: add the table to ``EXPORTED_TABLES`` (and
dump its rows in ``export_location``), or to ``EXCLUDED_TABLES`` with a reason; one line.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy.orm import Session

from support import make_engine
from void_pos.export import export_location
from void_pos.export.service import EXCLUDED_TABLES, EXPORTED_TABLES, SECRET_COLUMNS
from void_pos.ids import new_ulid
from void_pos.models import (
    AggregatorOrder,
    Base,
    ClockEntry,
    Delivery,
    Device,
    FeatureRequest,
    FeatureRequestVote,
    Location,
    MenuItem,
    MenuItemModifierGroup,
    ModifierGroup,
    Order,
    Org,
    RosteredShift,
    Staff,
    Timesheet,
    XeroConnection,
)

NOW = datetime(2026, 11, 15, 2, 0, tzinfo=UTC)
DAY = date(2026, 11, 15)


def _walk(bundle: Any, path: str) -> Any:
    """The bundle's value at a dotted path; a list on the way (``orders.lines``) is walked
    through, collecting what is under each element."""
    here = bundle
    for key in path.split("."):
        if isinstance(here, list):
            here = [x for item in here for x in (item[key] if isinstance(item[key], list) else [item[key]])]
        else:
            here = here[key]
    return here


def test_every_table_is_exported_or_excluded_with_a_reason() -> None:
    tables = {t.name for t in Base.metadata.sorted_tables}
    exported, excluded = set(EXPORTED_TABLES), set(EXCLUDED_TABLES)

    missing = sorted(tables - exported - excluded)
    assert not missing, (
        f"tables neither exported nor excluded: {missing}. Add each to EXPORTED_TABLES "
        "(and dump its rows in export_location) or to EXCLUDED_TABLES with a reason, in "
        "src/void_pos/export/service.py"
    )
    assert not exported & excluded, f"both exported and excluded: {sorted(exported & excluded)}"
    stale = sorted((exported | excluded) - tables)
    assert not stale, f"listed but no such table (renamed or removed?): {stale}"
    assert all(reason.strip() for reason in EXCLUDED_TABLES.values()), "an exclusion needs a reason"


def test_secret_columns_exist_and_are_never_exported() -> None:
    columns = {t.name: {c.name for c in t.columns} for t in Base.metadata.sorted_tables}
    for table, secret in SECRET_COLUMNS.items():
        assert set(secret) <= columns[table], f"{table}: {secret} not all columns any more"
    for table, names in columns.items():
        for column in names:
            if column.endswith(("_hash", "_secret", "_token")) or column == "refresh_token":
                assert column in SECRET_COLUMNS.get(table, ()), (
                    f"{table}.{column} looks like a secret: list it in SECRET_COLUMNS "
                    "(or rename it if it is not one)"
                )


def test_each_exported_table_has_a_place_in_the_bundle() -> None:
    with Session(make_engine()) as s:
        org = Org(name="Empty Venue")
        s.add(org)
        s.flush()
        loc = Location(org_id=org.id, name="Empty")
        s.add(loc)
        s.commit()
        bundle = export_location(s, loc.id)
    for table, path in EXPORTED_TABLES.items():
        top = path.split(".")[0]
        assert top in bundle, f"{table}: {top!r} is not in the export"
        if "." in path and top not in ("orders",):
            _walk(bundle, path)  # raises if the nested place is missing


def test_the_new_tables_and_only_this_venues_rows_are_in_the_export() -> None:
    with Session(make_engine()) as s:
        org = Org(name="Madras Curry House")
        s.add(org)
        s.flush()
        ours = Location(org_id=org.id, name="CBD")
        other = Location(org_id=org.id, name="Elsewhere")
        s.add_all([ours, other])
        s.flush()

        def venue(loc: Location, tag: str) -> dict[str, str]:
            till = Device(
                location_id=loc.id, name=f"Till {tag}", order_number_start=1, order_number_end=99,
                token_hash=f"token-hash-{tag}", pairing_code_hash=f"pair-hash-{tag}",
            )
            asha = Staff(location_id=loc.id, name=f"Asha {tag}", role="manager",
                         pin_hash=f"pin-hash-{tag}")
            s.add_all([till, asha])
            s.flush()
            shift = RosteredShift(location_id=loc.id, staff_id=asha.id, starts_at=NOW,
                                  ends_at=NOW.replace(hour=10), business_date=DAY)
            s.add(shift)
            s.flush()
            s.add_all([
                ClockEntry(location_id=loc.id, staff_id=asha.id, clock_in_at=NOW,
                           business_date=DAY, shift_id=shift.id),
                Timesheet(location_id=loc.id, staff_id=asha.id, business_date=DAY,
                          worked_minutes=480, approved_by_staff_id=asha.id),
                XeroConnection(location_id=loc.id, tenant_id=f"tenant-{tag}",
                               refresh_token=f"xero-refresh-{tag}", authorised_at=NOW),
            ])
            order = Order(location_id=loc.id, device_id=till.id, order_number=1,
                          business_date=DAY, channel="aggregator", fulfillment="delivery",
                          state="paid")
            s.add(order)
            s.flush()
            s.add_all([
                Delivery(order_id=order.id, location_id=loc.id, business_date=DAY,
                         provider="mock", dropoff_name=f"Cust {tag}", dropoff_phone="0400",
                         dropoff_address="1 Main St", fee_cents=700),
                AggregatorOrder(location_id=loc.id, order_id=order.id, provider="mock",
                                external_order_id=f"ext-{tag}", status="accepted",
                                raw={"customer": tag}, decided_at=NOW),
            ])
            item = MenuItem(location_id=loc.id, name=f"Dosa {tag}", base_price_cents=1800)
            group = ModifierGroup(location_id=loc.id, name=f"Size {tag}")
            s.add_all([item, group])
            s.flush()
            s.add(MenuItemModifierGroup(menu_item_id=item.id, modifier_group_id=group.id))
            return {"group": group.id, "item": item.id}

        mine = venue(ours, "ours")
        venue(other, "other")
        request = FeatureRequest(title="Split bills", body="please", author="Madras")
        s.add(request)
        s.flush()
        s.add(FeatureRequestVote(request_id=request.id, voter=new_ulid()))
        s.commit()

        bundle = export_location(s, ours.id)

    assert [t["name"] for t in bundle["tills"]] == ["Till ours"]
    assert len(bundle["rostered_shifts"]) == 1
    assert len(bundle["clock_entries"]) == 1 and bundle["clock_entries"][0]["shift_id"]
    assert len(bundle["timesheets"]) == 1 and bundle["timesheets"][0]["worked_minutes"] == 480
    assert [d["dropoff_name"] for d in bundle["deliveries"]] == ["Cust ours"]
    assert [a["external_order_id"] for a in bundle["delivery_app_orders"]] == ["ext-ours"]
    assert bundle["delivery_app_orders"][0]["raw"] == {"customer": "ours"}
    assert [a["tenant_id"] for a in bundle["accounting"]] == ["tenant-ours"]
    assert [r["title"] for r in bundle["request_board"]["requests"]] == ["Split bills"]
    assert len(bundle["request_board"]["votes"]) == 1
    assert bundle["menu"]["item_modifier_groups"] == [
        {"menu_item_id": mine["item"], "modifier_group_id": mine["group"]}
    ]
    assert bundle["location"]["org"]["name"] == "Madras Curry House"

    text = json.dumps(bundle)  # also proves everything is JSON-safe
    assert "other" not in text.replace("Elsewhere", "").replace("another", "")
    for secret in ("token-hash-", "pair-hash-", "pin-hash-", "xero-refresh-"):
        assert secret not in text, f"{secret} leaked into the export"
