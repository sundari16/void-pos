"""Social posts from the back office, admin only: caption ideas, drafts, post now, history.

Nothing here returns or logs the Meta access token; the status endpoint only says whether
real posting is switched on and which networks are set up.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from ..config import Settings, get_settings
from ..social.service import (
    delete_draft,
    list_posts,
    make_poster,
    post_now,
    poster_status,
    save_draft,
    suggest_captions,
)
from .auth import AdminDep
from .deps import get_session
from .social_schemas import CaptionOut, CaptionRequest, PostIn, PostOut, SocialStatusOut

router = APIRouter(prefix="/admin/locations/{location_id}/social", tags=["social"])

SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


@router.get("/status", response_model=SocialStatusOut)
def social_status(location_id: str, settings: SettingsDep, _: AdminDep) -> SocialStatusOut:
    return SocialStatusOut.of(poster_status(settings))


@router.post("/captions", response_model=list[CaptionOut])
def captions(
    location_id: str, body: CaptionRequest, session: SessionDep, _: AdminDep
) -> list[CaptionOut]:
    """A few caption options, written from templates (free, no outside service)."""
    options = suggest_captions(
        session,
        location_id,
        theme=body.theme,
        tone=body.tone,
        dish_id=body.dish_id,
        details=body.details,
        suburb=body.suburb,
        link=body.link,
        count=body.count,
        seed=body.seed,
    )
    return [CaptionOut(text=c.text, hashtags=list(c.hashtags)) for c in options]


@router.get("/posts", response_model=list[PostOut])
def history(
    location_id: str,
    session: SessionDep,
    _: AdminDep,
    post_status: Annotated[Literal["draft", "posted", "failed"] | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[PostOut]:
    return [PostOut.of(p) for p in list_posts(session, location_id, status=post_status, limit=limit)]


@router.post("/posts", response_model=PostOut, status_code=status.HTTP_201_CREATED)
def create_draft(location_id: str, body: PostIn, session: SessionDep, _: AdminDep) -> PostOut:
    post = save_draft(
        session,
        location_id,
        network=body.network,
        text=body.text,
        image_url=body.image_url,
        link=body.link,
    )
    session.commit()
    return PostOut.of(post)


@router.put("/posts/{post_id}", response_model=PostOut)
def edit_draft(
    location_id: str, post_id: str, body: PostIn, session: SessionDep, _: AdminDep
) -> PostOut:
    post = save_draft(
        session,
        location_id,
        network=body.network,
        text=body.text,
        image_url=body.image_url,
        link=body.link,
        post_id=post_id,
    )
    session.commit()
    return PostOut.of(post)


@router.post("/posts/{post_id}/post", response_model=PostOut)
def post_it(
    location_id: str, post_id: str, session: SessionDep, settings: SettingsDep, _: AdminDep
) -> PostOut:
    """Send the draft now. Uses the log-only poster (nothing is published) unless the venue
    switched on Meta. A network refusal comes back as a post with status ``failed`` and a
    plain message in ``error``."""
    post = post_now(
        session, location_id, post_id, poster=make_poster(settings), settings=settings
    )
    session.commit()
    return PostOut.of(post)


@router.delete("/posts/{post_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove(location_id: str, post_id: str, session: SessionDep, _: AdminDep) -> Response:
    delete_draft(session, location_id, post_id)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
