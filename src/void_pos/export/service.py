"""Full data export — the anti-lock-in promise: an owner can take everything out.

``export_location`` returns a complete, JSON-serializable dump (menu, customers with
loyalty balances, orders with their lines and payments, and the loyalty ledger).
``export_csv`` renders a single entity as CSV for spreadsheets.

Every table a venue's data lives in is either exported (``EXPORTED_TABLES``, naming where
in the bundle it is) or left out on purpose with the reason (``EXCLUDED_TABLES``);
``tests/test_export_complete.py`` fails when a table is in neither. Adding a table to the
export is one line in ``EXPORTED_TABLES`` plus a ``_dump`` of its rows in ``export_location``.
Secrets (PIN, token and pairing hashes, the accounting refresh token) never leave:
``SECRET_COLUMNS`` lists them and ``_dump`` skips them.
"""

from __future__ import annotations

import csv
from collections import defaultdict
from datetime import UTC, date, datetime, time
from decimal import Decimal
from io import StringIO
from typing import Any, cast

from sqlalchemy import Table, select
from sqlalchemy.orm import Session

from ..clock import as_aware
from ..errors import NotFound
from ..models import (
    AggregatorOrder,
    Base,
    Campaign,
    CampaignDelivery,
    ClockEntry,
    Customer,
    Delivery,
    Device,
    DiningTable,
    Event,
    FeatureRequest,
    FeatureRequestVote,
    Location,
    LoyaltyLedger,
    MenuChange,
    MenuItem,
    MenuItemModifierGroup,
    Modifier,
    ModifierGroup,
    Order,
    OrderAdjustment,
    OrderLine,
    Org,
    Payment,
    Refund,
    RosteredShift,
    SocialPostRecord,
    Staff,
    Timesheet,
    XeroConnection,
)
from ..models.catalog import ModifierModifierGroup
from ..models.kitchen import KitchenStation, KitchenStationCategory
from ..models.menu_schedule import MenuCategorySchedule
from ..models.rostering import ClockEntryChange, PayRules, PublicHoliday, StaffPayRate

CSV_ENTITIES = ("menu_items", "orders", "order_lines", "payments", "customers", "loyalty_ledger")

# Table name -> where its rows are in the bundle.
EXPORTED_TABLES: dict[str, str] = {
    "org": "location.org",
    "location": "location",
    "staff": "staff",
    "device": "tills",
    "dining_table": "tables",
    "menu_item": "menu.items",
    "modifier_group": "menu.modifier_groups",
    "modifier": "menu.modifiers",
    "menu_item_modifier_group": "menu.item_modifier_groups",
    "menu_change": "menu_changes",
    "customer": "customers",
    "loyalty_ledger": "loyalty_ledger",
    "pos_order": "orders",
    "order_line": "orders.lines",
    "order_adjustment": "orders.adjustments",
    "payment": "orders.payments",
    "refund": "orders.refunds",
    "rostered_shift": "rostered_shifts",
    "clock_entry": "clock_entries",
    "timesheet": "timesheets",
    "delivery": "deliveries",
    "aggregator_order": "delivery_app_orders",
    "xero_connection": "accounting",
    "feature_request": "request_board.requests",
    "feature_request_vote": "request_board.votes",
    "campaign": "marketing.campaigns",
    "campaign_delivery": "marketing.deliveries",
    "social_post": "social_posts",
    "clock_entry_change": "clock_entry_changes",
    "pay_rules": "pay.rules",
    "public_holiday": "pay.public_holidays",
    "staff_pay_rate": "pay.staff_rates",
    "menu_category_schedule": "menu.category_hours",
    "kitchen_station": "kitchen.stations",
    "kitchen_station_category": "kitchen.categories",
    "modifier_modifier_group": "menu.modifier_modifier_groups",
    "event": "events",
}

# Table name -> why it is not exported. A table holding a venue's data is never here
# without a reason a venue owner would accept.
EXCLUDED_TABLES: dict[str, str] = {
    "sync_counter": "bookkeeping for tills syncing with the server; rebuilt from the events",
    "hub_key": "a secret: the hash of a key that lets a venue's hub box read its data",
    "hub_state": "bookkeeping for a hub box replicating from the cloud; not venue data",
    "hub_upstream_event": "bookkeeping for a hub box: which events came from the cloud",
    "hub_device_counter": "bookkeeping for a hub box: where the cloud says each till's order numbers carry on",
}

# Columns that are never exported, by table: they would let someone sign in as the venue.
SECRET_COLUMNS: dict[str, tuple[str, ...]] = {
    "staff": ("pin_hash",),
    "device": ("token_hash", "pairing_code_hash"),
    "xero_connection": ("refresh_token",),
    "hub_key": ("key_hash",),
}


def _value(value: Any) -> Any:
    if isinstance(value, datetime):
        return as_aware(value).isoformat()
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


def _dump(row: Base) -> dict[str, Any]:
    """Every column of ``row`` except the secrets, so a column added to a model is exported
    without anyone remembering to."""
    table = cast(Table, row.__table__)
    secret = SECRET_COLUMNS.get(table.name, ())
    return {c.name: _value(getattr(row, c.key)) for c in table.columns if c.name not in secret}


def _all(session: Session, model: Any, *where: Any, order: tuple[Any, ...] = ()) -> list[Any]:
    query = select(model).where(*where)
    return list(session.scalars(query.order_by(*(order or (model.id,)))))


def export_location(
    session: Session, location_id: str, *, include_events: bool = True
) -> dict[str, Any]:
    """The whole venue as JSON. ``include_events`` adds the event log (every order, void,
    refund and payment as the tills recorded it, with who approved what); the single-entity
    CSV exports leave it out, as they don't need it."""
    loc = session.get(Location, location_id)
    if loc is None:
        raise NotFound("location not found")
    org = session.get(Org, loc.org_id)

    items = session.scalars(select(MenuItem).where(MenuItem.location_id == location_id)).all()
    groups = session.scalars(
        select(ModifierGroup).where(ModifierGroup.location_id == location_id)
    ).all()
    group_ids = [g.id for g in groups]
    modifiers = (
        session.scalars(select(Modifier).where(Modifier.group_id.in_(group_ids))).all()
        if group_ids
        else []
    )
    modifier_ids = [m.id for m in modifiers]
    nested = (
        session.execute(
            select(ModifierModifierGroup.modifier_id, ModifierModifierGroup.modifier_group_id)
            .where(ModifierModifierGroup.modifier_id.in_(modifier_ids))
            .order_by(ModifierModifierGroup.modifier_id, ModifierModifierGroup.modifier_group_id)
        ).all()
        if modifier_ids
        else []
    )
    orders = session.scalars(select(Order).where(Order.location_id == location_id)).all()
    order_ids = [o.id for o in orders]
    lines = (
        session.scalars(select(OrderLine).where(OrderLine.order_id.in_(order_ids))).all()
        if order_ids
        else []
    )
    payments = session.scalars(select(Payment).where(Payment.location_id == location_id)).all()
    ledger = session.scalars(
        select(LoyaltyLedger).where(LoyaltyLedger.location_id == location_id)
    ).all()
    customers = session.scalars(select(Customer).where(Customer.location_id == location_id)).all()
    staff = session.scalars(
        select(Staff).where(Staff.location_id == location_id).order_by(Staff.name)
    ).all()
    tables = session.scalars(
        select(DiningTable).where(DiningTable.location_id == location_id).order_by(DiningTable.id)
    ).all()
    changes = session.scalars(
        select(MenuChange)
        .where(MenuChange.location_id == location_id)
        .order_by(MenuChange.number)
    ).all()

    group_links = (
        session.scalars(
            select(MenuItemModifierGroup).where(MenuItemModifierGroup.modifier_group_id.in_(group_ids))
        ).all()
        if group_ids
        else []
    )
    shifts = _all(session, RosteredShift, RosteredShift.location_id == location_id)
    clock_entries = _all(session, ClockEntry, ClockEntry.location_id == location_id)
    timesheets = _all(session, Timesheet, Timesheet.location_id == location_id)
    deliveries = _all(session, Delivery, Delivery.location_id == location_id)
    app_orders = _all(session, AggregatorOrder, AggregatorOrder.location_id == location_id)
    tills = _all(session, Device, Device.location_id == location_id)
    xero = _all(session, XeroConnection, XeroConnection.location_id == location_id)
    campaigns = _all(session, Campaign, Campaign.location_id == location_id)
    campaign_ids = [c.id for c in campaigns]
    campaign_deliveries = (
        _all(session, CampaignDelivery, CampaignDelivery.campaign_id.in_(campaign_ids))
        if campaign_ids
        else []
    )
    social_posts = _all(session, SocialPostRecord, SocialPostRecord.location_id == location_id)
    clock_changes = _all(session, ClockEntryChange, ClockEntryChange.location_id == location_id)
    pay_rules = _all(session, PayRules, PayRules.location_id == location_id)
    holidays = _all(session, PublicHoliday, PublicHoliday.location_id == location_id)
    pay_rates = _all(session, StaffPayRate, StaffPayRate.location_id == location_id)
    category_hours = _all(
        session, MenuCategorySchedule, MenuCategorySchedule.location_id == location_id
    )
    stations = _all(session, KitchenStation, KitchenStation.location_id == location_id)
    station_categories = _all(
        session, KitchenStationCategory, KitchenStationCategory.location_id == location_id
    )
    requests = _all(session, FeatureRequest)
    votes = _all(session, FeatureRequestVote)
    events = (
        _all(
            session,
            Event,
            Event.location_id == location_id,
            order=(Event.occurred_at, Event.event_id),
        )
        if include_events
        else []
    )

    balances: dict[str, int] = defaultdict(int)
    for entry in ledger:
        balances[entry.customer_id] += entry.points_delta

    lines_by_order: dict[str, list[OrderLine]] = defaultdict(list)
    for line in lines:
        lines_by_order[line.order_id].append(line)
    payments_by_order: dict[str, list[Payment]] = defaultdict(list)
    for payment in payments:
        payments_by_order[payment.order_id].append(payment)
    adjustments_by_order: dict[str, list[OrderAdjustment]] = defaultdict(list)
    refunds_by_order: dict[str, list[Refund]] = defaultdict(list)
    if order_ids:
        for adj in session.scalars(
            select(OrderAdjustment).where(OrderAdjustment.order_id.in_(order_ids))
        ):
            adjustments_by_order[adj.order_id].append(adj)
        for refund in session.scalars(select(Refund).where(Refund.order_id.in_(order_ids))):
            refunds_by_order[refund.order_id].append(refund)

    return {
        "exported_at": datetime.now(UTC).isoformat(),
        "location": {
            "id": loc.id,
            "org_id": loc.org_id,
            "name": loc.name,
            "timezone": loc.timezone,
            "business_name": loc.business_name,
            "abn": loc.abn,
            "address": loc.address,
            "phone": loc.phone,
            "receipt_footer": loc.receipt_footer,
            "holiday_surcharge_bp": loc.holiday_surcharge_bp,
            "org": {"id": org.id, "name": org.name} if org is not None else None,
        },
        # The tills (their sign-in secrets stay behind).
        "tills": [_dump(d) for d in tills],
        # Who works here; PIN hashes stay behind.
        "staff": [
            {"id": p.id, "name": p.name, "role": p.role, "active": p.active} for p in staff
        ],
        "tables": [
            {"id": t.id, "label": t.label, "area": t.area, "seats": t.seats} for t in tables
        ],
        # Kitchen stations (with their printer addresses) and which category each makes.
        "kitchen": {
            "stations": [_dump(s) for s in stations],
            "categories": [_dump(c) for c in station_categories],
        },
        "menu": {
            "items": [_menu_item(i) for i in items],
            "modifier_groups": [_modifier_group(g) for g in groups],
            "modifiers": [_modifier(m) for m in modifiers],
            "item_modifier_groups": [_dump(link) for link in group_links],
            "category_hours": [_dump(r) for r in category_hours],
            # Nested modifiers: the groups a modifier opens once it is chosen.
            "modifier_modifier_groups": [
                {"modifier_id": modifier_id, "modifier_group_id": group_id}
                for modifier_id, group_id in nested
            ],
        },
        "customers": [
            {**_customer(c), "loyalty_balance": balances.get(c.id, 0)} for c in customers
        ],
        "orders": [
            {
                **_order(o),
                "lines": [_order_line(line) for line in lines_by_order.get(o.id, [])],
                "payments": [_payment(p) for p in payments_by_order.get(o.id, [])],
                "adjustments": [_adjustment(a) for a in adjustments_by_order.get(o.id, [])],
                "refunds": [_refund(r) for r in refunds_by_order.get(o.id, [])],
            }
            for o in orders
        ],
        "loyalty_ledger": [_ledger_entry(e) for e in ledger],
        "menu_changes": [_menu_change(c) for c in changes],
        "rostered_shifts": [_dump(r) for r in shifts],
        "clock_entries": [_dump(r) for r in clock_entries],
        "timesheets": [_dump(r) for r in timesheets],
        "clock_entry_changes": [_dump(r) for r in clock_changes],
        # Pay settings: percentages and hourly rates the owner entered, and their holidays.
        "pay": {
            "rules": [_dump(r) for r in pay_rules],
            "public_holidays": [_dump(r) for r in holidays],
            "staff_rates": [_dump(r) for r in pay_rates],
        },
        "deliveries": [_dump(r) for r in deliveries],
        "delivery_app_orders": [_dump(r) for r in app_orders],
        # The Xero link, without the token that lets anyone act as the venue in Xero.
        "accounting": [_dump(r) for r in xero],
        # The feature-request board is shared by every venue on this server.
        "request_board": {
            "requests": [_dump(r) for r in requests],
            "votes": [_dump(r) for r in votes],
        },
        # Campaigns sent from the Marketing page, with who each one went to.
        "marketing": {
            "campaigns": [_dump(r) for r in campaigns],
            "deliveries": [_dump(r) for r in campaign_deliveries],
        },
        "social_posts": [_dump(r) for r in social_posts],
        "events": [_dump(e) for e in events],
    }


def export_csv(session: Session, location_id: str, entity: str) -> str:
    if entity not in CSV_ENTITIES:
        raise NotFound(
            f"unknown export {entity!r}; one of {', '.join(CSV_ENTITIES)}", code="unknown_entity"
        )
    bundle = export_location(session, location_id, include_events=False)
    rows, header = _csv_rows(bundle, entity)
    buf = StringIO()
    writer = csv.DictWriter(buf, fieldnames=header, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()


def _csv_rows(bundle: dict[str, Any], entity: str) -> tuple[list[dict[str, Any]], list[str]]:
    if entity == "menu_items":
        return bundle["menu"]["items"], [
            "id", "name", "kitchen_name", "category", "base_price_cents", "tax_rate", "is_available"
        ]
    if entity == "orders":
        rows = [{k: v for k, v in o.items() if k not in ("lines", "payments")} for o in bundle["orders"]]
        return rows, [
            "id", "order_number", "business_date", "channel", "fulfillment", "state",
            "customer_id", "device_id"
        ]
    if entity == "order_lines":
        rows = [{"order_id": o["id"], **line} for o in bundle["orders"] for line in o["lines"]]
        return rows, [
            "order_id", "id", "parent_line_id", "menu_item_id", "modifier_id", "quantity",
            "name", "unit_price_cents", "tax_rate", "category", "seat_number", "course_number"
        ]
    if entity == "payments":
        rows = [{"order_id": o["id"], **p} for o in bundle["orders"] for p in o["payments"]]
        return rows, [
            "order_id", "id", "provider", "external_ref", "amount_cents", "currency", "status",
            "business_date"
        ]
    if entity == "customers":
        return bundle["customers"], ["id", "name", "phone", "email", "loyalty_balance"]
    # loyalty_ledger
    return bundle["loyalty_ledger"], ["id", "customer_id", "order_id", "points_delta", "reason"]


def _menu_item(i: MenuItem) -> dict[str, Any]:
    return {
        "id": i.id,
        "name": i.name,
        "kitchen_name": i.kitchen_name,
        "category": i.category,
        "base_price_cents": i.base_price_cents,
        "tax_rate": float(i.tax_rate),
        "is_available": i.is_available,
        "available_from": _value(i.available_from),
        "available_to": _value(i.available_to),
        "deleted_at": _value(i.deleted_at),
    }


def _modifier_group(g: ModifierGroup) -> dict[str, Any]:
    return {
        "id": g.id,
        "name": g.name,
        "min_select": g.min_select,
        "max_select": g.max_select,
        "available_from": _value(g.available_from),
        "available_to": _value(g.available_to),
    }


def _modifier(m: Modifier) -> dict[str, Any]:
    return {
        "id": m.id,
        "group_id": m.group_id,
        "name": m.name,
        "kitchen_name": m.kitchen_name,
        "price_delta_cents": m.price_delta_cents,
    }


def _customer(c: Customer) -> dict[str, Any]:
    return {
        "id": c.id,
        "name": c.name,
        "phone": c.phone,
        "email": c.email,
        "marketing_opt_in": c.marketing_opt_in,
        "location_id": c.location_id,
    }


def _order(o: Order) -> dict[str, Any]:
    return {
        "id": o.id,
        "order_number": o.order_number,
        "business_date": o.business_date.isoformat(),
        "channel": o.channel,
        "fulfillment": o.fulfillment,
        "state": o.state,
        "table_label": o.table_label,
        "customer_id": o.customer_id,
        "device_id": o.device_id,
        "delivery_address": o.delivery_address,
        "customer_note": o.customer_note,
        "placed_at": _value(o.placed_at),
    }


def _order_line(line: OrderLine) -> dict[str, Any]:
    return {
        "id": line.id,
        "parent_line_id": line.parent_line_id,
        "menu_item_id": line.menu_item_id,
        "modifier_id": line.modifier_id,
        "quantity": line.quantity,
        "name": line.name_snapshot,
        "kitchen_name": line.kitchen_name_snapshot,
        "unit_price_cents": line.unit_price_cents,
        "tax_rate": float(line.tax_rate_snapshot),
        "category": line.category_snapshot,
        "seat_number": line.seat_number,
        "course_number": line.course_number,
        "sent_at": as_aware(line.sent_at).isoformat() if line.sent_at else None,
        "ready_at": as_aware(line.ready_at).isoformat() if line.ready_at else None,
        "removed_at": as_aware(line.removed_at).isoformat() if line.removed_at else None,
    }


def _payment(p: Payment) -> dict[str, Any]:
    return {
        "id": p.id,
        "provider": p.provider,
        "external_ref": p.external_ref,
        "amount_cents": p.amount_cents,
        "tip_cents": p.tip_cents,
        "currency": p.currency,
        "status": p.status,
        "business_date": p.business_date.isoformat(),
    }


def _adjustment(a: OrderAdjustment) -> dict[str, Any]:
    return {
        "id": a.id,
        "kind": a.kind,
        "basis": a.basis,
        "value": a.value,
        "label": a.label,
        "approved_by": a.approved_by,
        "removed_at": as_aware(a.removed_at).isoformat() if a.removed_at else None,
    }


def _refund(r: Refund) -> dict[str, Any]:
    return {
        "id": r.id,
        "payment_id": r.payment_id,
        "amount_cents": r.amount_cents,
        "reason": r.reason,
        "provider": r.provider,
        "external_ref": r.external_ref,
        "approved_by": r.approved_by,
        "business_date": r.business_date.isoformat(),
    }


def _ledger_entry(e: LoyaltyLedger) -> dict[str, Any]:
    return {
        "id": e.id,
        "customer_id": e.customer_id,
        "order_id": e.order_id,
        "points_delta": e.points_delta,
        "reason": e.reason,
    }


def _menu_change(c: MenuChange) -> dict[str, Any]:
    return {
        "number": c.number,
        "entity": c.entity,
        "entity_id": c.entity_id,
        "action": c.action,
        "before": c.before,
        "after": c.after,
        "reverts_id": c.reverts_id,
        "actor": c.actor,
        "changed_at": c.created_at.isoformat(),
    }
