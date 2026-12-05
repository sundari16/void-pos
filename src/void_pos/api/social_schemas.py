"""Request and response shapes for the back-office social posts."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from ..models import SocialPostRecord
from ..social.service import PosterStatus

NetworkName = Literal["facebook", "instagram"]
ThemeName = Literal[
    "dish", "new_dish", "todays_special", "weekend_offer", "holiday_hours", "order_online"
]
ToneName = Literal["friendly", "punchy", "festive"]


class SocialStatusOut(BaseModel):
    poster: Literal["log", "meta"]
    real: bool  # false: the log-only poster is active and nothing is published
    facebook_ready: bool
    instagram_ready: bool
    graph_version: str | None

    @classmethod
    def of(cls, s: PosterStatus) -> SocialStatusOut:
        return cls(
            poster="meta" if s.poster == "meta" else "log",
            real=s.real,
            facebook_ready=s.facebook_ready,
            instagram_ready=s.instagram_ready,
            graph_version=s.graph_version,
        )


class CaptionRequest(BaseModel):
    theme: ThemeName
    tone: ToneName = "friendly"
    dish_id: str | None = None
    details: str | None = Field(default=None, max_length=500)
    suburb: str | None = Field(default=None, max_length=100)
    link: str | None = Field(default=None, max_length=2000)
    count: int = Field(default=3, ge=1, le=5)
    seed: int = Field(default=0, ge=0, le=2**31)


class CaptionOut(BaseModel):
    text: str
    hashtags: list[str]


class PostIn(BaseModel):
    network: NetworkName
    text: Annotated[str, StringConstraints(max_length=10_000)]
    image_url: str | None = Field(default=None, max_length=2000)
    link: str | None = Field(default=None, max_length=2000)


class PostOut(BaseModel):
    id: str
    location_id: str
    network: str
    text: str
    image_url: str | None
    link: str | None
    status: str
    poster: str | None
    external_ref: str | None
    error: str | None
    created_by: str
    posted_by: str | None
    posted_at: datetime | None
    created_at: datetime

    @classmethod
    def of(cls, p: SocialPostRecord) -> PostOut:
        return cls(
            id=p.id,
            location_id=p.location_id,
            network=p.network,
            text=p.text,
            image_url=p.image_url,
            link=p.link,
            status=p.status,
            poster=p.poster,
            external_ref=p.external_ref,
            error=p.error,
            created_by=p.created_by,
            posted_by=p.posted_by,
            posted_at=p.posted_at,
            created_at=p.created_at,
        )
