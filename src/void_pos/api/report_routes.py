"""Reports over a range of business dates, for the back office (admin only).

Every report takes ``start`` and ``end`` (business dates, both included; today when
neither is given) and has a spreadsheet twin at ``.../range/{report}/csv``. The single-day
close-out stays where it was (``GET /reports/{location_id}/closeout``).
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from ..reporting.range_reports import (
    payments_by_type,
    report_csv,
    sales_by_category,
    sales_by_channel,
    sales_by_day,
    sales_by_hour,
    sales_by_item,
    shift_report,
    staff_hours,
    staff_report,
)
from .auth import AdminDep
from .deps import get_session
from .report_schemas import (
    PaymentsByType,
    SalesByCategory,
    SalesByChannel,
    SalesByDay,
    SalesByHour,
    SalesByItem,
    ShiftReport,
    StaffHours,
    StaffReport,
)

router = APIRouter(prefix="/reports/{location_id}/range", tags=["reports"])

SessionDep = Annotated[Session, Depends(get_session)]
Day = date | None  # a business date, YYYY-MM-DD


@router.get("/by-day", response_model=SalesByDay)
def by_day(
    location_id: str, session: SessionDep, _: AdminDep, start: Day = None, end: Day = None
) -> dict[str, Any]:
    """Sales, GST, discounts, tips and refunds for each business date."""
    return sales_by_day(session, location_id, start, end)


@router.get("/by-hour", response_model=SalesByHour)
def by_hour(
    location_id: str, session: SessionDep, _: AdminDep, start: Day = None, end: Day = None
) -> dict[str, Any]:
    """Paid sales by the local hour the order was rung up."""
    return sales_by_hour(session, location_id, start, end)


@router.get("/by-item", response_model=SalesByItem)
def by_item(
    location_id: str, session: SessionDep, _: AdminDep, start: Day = None, end: Day = None
) -> dict[str, Any]:
    """Quantity, sales and share of the total for each item sold."""
    return sales_by_item(session, location_id, start, end)


@router.get("/by-category", response_model=SalesByCategory)
def by_category(
    location_id: str, session: SessionDep, _: AdminDep, start: Day = None, end: Day = None
) -> dict[str, Any]:
    """Quantity, sales and share of the total for each category."""
    return sales_by_category(session, location_id, start, end)


@router.get("/by-channel", response_model=SalesByChannel)
def by_channel(
    location_id: str, session: SessionDep, _: AdminDep, start: Day = None, end: Day = None
) -> dict[str, Any]:
    """Paid orders and sales from the till, the web, table QR codes, delivery apps and voice."""
    return sales_by_channel(session, location_id, start, end)


@router.get("/by-payment", response_model=PaymentsByType)
def by_payment(
    location_id: str, session: SessionDep, _: AdminDep, start: Day = None, end: Day = None
) -> dict[str, Any]:
    """Payments, tips and refunds by how the money was paid."""
    return payments_by_type(session, location_id, start, end)


@router.get("/by-staff", response_model=StaffReport)
def by_staff(
    location_id: str, session: SessionDep, _: AdminDep, start: Day = None, end: Day = None
) -> dict[str, Any]:
    """Each staff member's hours and what their PIN approved; not sales (not recorded)."""
    return staff_report(session, location_id, start, end)


@router.get("/by-shift", response_model=ShiftReport)
def by_shift(
    location_id: str, session: SessionDep, _: AdminDep, start: Day = None, end: Day = None
) -> dict[str, Any]:
    """Each till on each business date, and who was rostered and clocked on."""
    return shift_report(session, location_id, start, end)


@router.get("/staff-hours", response_model=StaffHours)
def hours(
    location_id: str, session: SessionDep, _: AdminDep, start: Day = None, end: Day = None
) -> dict[str, Any]:
    """The roster and the time clock: one row per person per business date."""
    return staff_hours(session, location_id, start, end)


@router.get("/{report}/csv")
def csv_download(
    location_id: str,
    report: str,
    session: SessionDep,
    _: AdminDep,
    start: Day = None,
    end: Day = None,
) -> Response:
    """Any of the reports above as a spreadsheet (money in dollars, local times)."""
    text = report_csv(session, location_id, report, start, end)
    return Response(
        content=text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{report}.csv"'},
    )
