"""Posts a venue writes and sends: drafts, the history, and the choice of poster.

The poster is chosen by a setting the way the marketing senders are: the log poster (nothing
is published) unless the venue selected ``meta`` and gave its own Page id, Instagram account
id and Page access token. ``post_now`` records what happened on the post itself, so the
history shows plainly whether a post really went out.
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..clock import utcnow
from ..config import Settings
from ..errors import Conflict, InvalidRequest, NotFound
from ..models import Location, MenuItem, SocialPostRecord
from .content import Caption, CaptionBrief, Theme, Tone, generate_captions
from .meta import MetaPoster
from .poster import LogPoster, Network, SocialPost, SocialPoster, validate_post

NETWORKS: tuple[Network, ...] = ("facebook", "instagram")


@dataclass(frozen=True)
class PosterStatus:
    poster: str  # "log" (nothing is published) or "meta"
    real: bool
    facebook_ready: bool
    instagram_ready: bool
    graph_version: str | None


def poster_status(settings: Settings) -> PosterStatus:
    if settings.social_poster != "meta":
        return PosterStatus("log", False, False, False, None)
    has_token = settings.meta_page_access_token is not None
    return PosterStatus(
        "meta",
        True,
        has_token and bool(settings.meta_page_id),
        has_token and bool(settings.meta_instagram_account_id),
        settings.meta_graph_version,
    )


def make_poster(settings: Settings, *, client: httpx.Client | None = None) -> SocialPoster:
    """The configured poster: the no-op log poster by default, or the Meta adapter when the
    venue selected and configured it."""
    if settings.social_poster == "meta":
        if not (
            settings.meta_page_access_token
            and (settings.meta_page_id or settings.meta_instagram_account_id)
        ):
            raise InvalidRequest(
                "set VOIDPOS_META_PAGE_ACCESS_TOKEN and VOIDPOS_META_PAGE_ID (and "
                "VOIDPOS_META_INSTAGRAM_ACCOUNT_ID for Instagram) to post for real",
                code="meta_not_configured",
            )
        return MetaPoster(
            page_access_token=settings.meta_page_access_token.get_secret_value(),
            page_id=settings.meta_page_id,
            instagram_account_id=settings.meta_instagram_account_id,
            graph_version=settings.meta_graph_version,
            client=client,
        )
    return LogPoster()


# --- captions ---------------------------------------------------------------------------


def suggest_captions(
    session: Session,
    location_id: str,
    *,
    theme: Theme,
    tone: Tone,
    dish_id: str | None,
    details: str | None,
    suburb: str | None,
    link: str | None,
    count: int,
    seed: int,
) -> list[Caption]:
    location = _location(session, location_id)
    dish_name: str | None = None
    dish_price: int | None = None
    if dish_id:
        item = session.get(MenuItem, dish_id)
        if item is None or item.location_id != location_id or item.deleted_at is not None:
            raise NotFound("that dish is not on this venue's menu")
        dish_name, dish_price = item.name, item.base_price_cents
    brief = CaptionBrief(
        venue_name=location.business_name or location.name,
        theme=theme,
        tone=tone,
        suburb=suburb,
        dish_name=dish_name,
        dish_price_cents=dish_price,
        details=details,
        link=link,
    )
    return generate_captions(brief, count=count, seed=seed)


# --- drafts and history -----------------------------------------------------------------


def _location(session: Session, location_id: str) -> Location:
    location = session.get(Location, location_id)
    if location is None:
        raise NotFound("location not found")
    return location


def _web_address(value: str | None, what: str) -> str | None:
    value = (value or "").strip()
    if not value:
        return None
    if not value.lower().startswith(("http://", "https://")) or " " in value:
        raise InvalidRequest(
            f"the {what} must be a web address starting with https://",
            code="invalid_social_post",
        )
    return value


def get_post(session: Session, location_id: str, post_id: str) -> SocialPostRecord:
    post = session.get(SocialPostRecord, post_id)
    if post is None or post.location_id != location_id:
        raise NotFound("post not found")
    return post


def save_draft(
    session: Session,
    location_id: str,
    *,
    network: Network,
    text: str,
    image_url: str | None,
    link: str | None,
    actor: str = "admin",
    post_id: str | None = None,
) -> SocialPostRecord:
    """Save a new draft, or (with ``post_id``) replace the wording of an unsent or failed
    one. A post that went out is history and is never edited."""
    _location(session, location_id)
    if network not in NETWORKS:
        raise InvalidRequest("the network must be facebook or instagram", code="invalid_social_post")
    image_url = _web_address(image_url, "image address")
    link = _web_address(link, "link")
    if not text.strip():
        raise InvalidRequest("a post needs some text", code="invalid_social_post")
    if post_id:
        post = get_post(session, location_id, post_id)
        if post.status == "posted":
            raise Conflict("this post has already gone out and can't be changed", code="posted")
        post.network, post.text, post.image_url, post.link = network, text.strip(), image_url, link
        post.status = "draft"
        post.error = None
    else:
        post = SocialPostRecord(
            location_id=location_id,
            network=network,
            text=text.strip(),
            image_url=image_url,
            link=link,
            status="draft",
            created_by=actor,
        )
        session.add(post)
    session.flush()
    return post


def post_now(
    session: Session,
    location_id: str,
    post_id: str,
    *,
    poster: SocialPoster,
    settings: Settings,
    actor: str = "admin",
) -> SocialPostRecord:
    """Send a draft (or retry a failed post) and record the outcome on it. A rule the post
    breaks (no image for Instagram, a caption too long) is refused before anything is sent
    and leaves the post as it was."""
    post = get_post(session, location_id, post_id)
    if post.status == "posted":
        raise Conflict("this post has already gone out", code="already_posted")
    network: Network = "instagram" if post.network == "instagram" else "facebook"
    outgoing = SocialPost(network=network, text=post.text, image_url=post.image_url, link=post.link)
    validate_post(outgoing)
    result = poster.post(outgoing)
    post.poster = poster_status(settings).poster
    post.external_ref = result.external_ref
    if result.status == "posted":
        post.status, post.error = "posted", None
        post.posted_by, post.posted_at = actor, utcnow()
    else:
        post.status = "failed"
        post.error = (result.detail or "The post was not sent.")[:500]
    session.flush()
    return post


def list_posts(
    session: Session, location_id: str, *, status: str | None = None, limit: int = 100
) -> list[SocialPostRecord]:
    _location(session, location_id)
    query = select(SocialPostRecord).where(SocialPostRecord.location_id == location_id)
    if status:
        query = query.where(SocialPostRecord.status == status)
    query = query.order_by(SocialPostRecord.created_at.desc(), SocialPostRecord.id.desc())
    return list(session.scalars(query.limit(limit)).all())


def delete_draft(session: Session, location_id: str, post_id: str) -> None:
    post = get_post(session, location_id, post_id)
    if post.status == "posted":
        raise Conflict(
            "a post that went out stays in the history; delete it on the network itself",
            code="already_posted",
        )
    session.delete(post)
    session.flush()
