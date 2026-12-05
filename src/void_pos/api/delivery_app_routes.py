"""Delivery-app orders keyed into the till by hand (the tablet fallback)."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..aggregators.manual import clean_code, ensure_code_free
from ..clock import local_date
from ..devices import get_location
from .auth import PrincipalDep
from .deps import get_session

router = APIRouter(tags=["delivery-app"])
SessionDep = Annotated[Session, Depends(get_session)]


class CodeCheckOut(BaseModel):
    free: bool = True


@router.get(
    "/locations/{location_id}/delivery-app-orders/check", response_model=CodeCheckOut
)
def check_code(
    location_id: str,
    session: SessionDep,
    principal: PrincipalDep,
    platform: Literal["uber_eats", "doordash", "menulog"],
    code: Annotated[str, Query(min_length=1, max_length=200)],
    business_date: date | None = None,
) -> CodeCheckOut:
    """Whether this platform order code can still be keyed today; 409 if it was already."""
    principal.require_location(location_id)
    day = business_date or local_date(get_location(session, location_id).timezone)
    ensure_code_free(session, location_id, platform, clean_code(code), day)
    return CodeCheckOut()
