from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from ..models import HubKey
from .schemas import Ack, EventIn


class HubKeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class HubKeyOut(BaseModel):
    id: str
    location_id: str
    name: str
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None

    @classmethod
    def of(cls, row: HubKey) -> HubKeyOut:
        return cls(
            id=row.id,
            location_id=row.location_id,
            name=row.name,
            created_at=row.created_at,
            last_used_at=row.last_used_at,
            revoked_at=row.revoked_at,
        )


class HubKeyCreated(HubKeyOut):
    key: str  # shown once; only its hash is kept


class ReplicateRequest(BaseModel):
    events: list[EventIn] = Field(min_length=1, max_length=500)


class ReplicateResponse(BaseModel):
    acks: list[Ack]


class HubEventsOut(BaseModel):
    events: list[dict[str, Any]]
    next_cursor: str | None = None
    has_more: bool
