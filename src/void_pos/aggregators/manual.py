"""The tablet fallback: a delivery-app order keyed into the till by hand.

When Uber Eats, DoorDash or Menulog isn't connected (or the link is down) the order shows
up on the platform's own tablet and staff type it in. It is placed on the ``aggregator``
channel with the platform's order code as its label, and settled as "paid by <platform>":
a payment whose provider is the platform and whose external reference is the code, so no
cash or card is involved and the close-out lists the platform's money on its own line.

Nothing is stored beyond the order and its payment: the platform and code are read back
from that payment. The same code can't be keyed twice for a platform on one business day.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..errors import Conflict
from ..models import Payment
from ..payments.provider import ChargeRequest, ChargeResult, RefundRequest, RefundResult

PLATFORMS: dict[str, str] = {
    "uber_eats": "Uber Eats",
    "doordash": "DoorDash",
    "menulog": "Menulog",
}


@dataclass(frozen=True)
class DeliveryApp:
    platform: str
    label: str
    code: str


@dataclass
class DeliveryAppProvider:
    """A payment the platform already took from the customer. ``name`` is the platform and
    ``external_ref`` the platform's order code."""

    name: str
    external_ref: str

    def charge(self, request: ChargeRequest) -> ChargeResult:
        return ChargeResult(
            provider=self.name,
            external_ref=self.external_ref,
            amount_cents=request.amount_cents,
            currency=request.currency,
            status="captured",
        )

    def refund(self, request: RefundRequest) -> RefundResult:
        # The platform refunds its customer; nothing leaves the till.
        return RefundResult(external_ref=request.payment_external_ref)


def delivery_app_of(payments: Iterable[Payment]) -> DeliveryApp | None:
    """The platform and code an order was settled under, if it was a delivery-app order."""
    for payment in payments:
        if payment.status == "captured" and payment.provider in PLATFORMS:
            return DeliveryApp(
                payment.provider, PLATFORMS[payment.provider], payment.external_ref or ""
            )
    return None


def delivery_apps_for(session: Session, order_ids: list[str]) -> dict[str, DeliveryApp]:
    if not order_ids:
        return {}
    found: dict[str, DeliveryApp] = {}
    for payment in session.scalars(
        select(Payment).where(
            Payment.order_id.in_(order_ids),
            Payment.provider.in_(list(PLATFORMS)),
            Payment.status == "captured",
        )
    ):
        found.setdefault(
            payment.order_id,
            DeliveryApp(payment.provider, PLATFORMS[payment.provider], payment.external_ref or ""),
        )
    return found


def clean_code(code: str) -> str:
    return " ".join(code.split())


def ensure_code_free(
    session: Session,
    location_id: str,
    platform: str,
    code: str,
    business_date: date,
    *,
    except_payment_id: str | None = None,
) -> None:
    """Refuse a code already keyed for this platform on this business date."""
    stmt = select(Payment.id).where(
        Payment.location_id == location_id,
        Payment.business_date == business_date,
        Payment.provider == platform,
        Payment.status != "failed",
        func.lower(Payment.external_ref) == clean_code(code).lower(),
    )
    if except_payment_id is not None:
        stmt = stmt.where(Payment.id != except_payment_id)
    if session.scalar(stmt.limit(1)) is not None:
        raise Conflict(
            f"{PLATFORMS.get(platform, platform)} order {clean_code(code)} was already entered "
            "today. Check the code, or open that order instead.",
            code="delivery_code_used",
        )
