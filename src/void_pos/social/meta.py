"""Meta (Facebook Page / Instagram) adapter: a config-driven ``SocialPoster`` over the
Graph API, mirroring the Twilio and SendGrid senders.

The venue supplies its own Page id, Instagram account id and Page access token. The token
stays on the server: it travels in the request body (never in a URL), is left out of the
poster's ``repr`` and is never logged or put in a result. Tests inject a mock
``httpx.Client`` and never reach Meta.

Graph API version targeted: v27.0 (checked against Meta's documentation, December 2026).

- Facebook, text with an optional link:  ``POST /{page-id}/feed``    (``message``, ``link``)
- Facebook, photo:                       ``POST /{page-id}/photos``  (``url``, ``caption``)
- Instagram, photo, in two steps:        ``POST /{ig-user-id}/media`` (``image_url``,
  ``caption``) makes a container, then  ``POST /{ig-user-id}/media_publish``
  (``creation_id``) publishes it. Meta fetches the image itself, so its address must be
  public; Instagram takes JPEG only.

A refusal comes back as a ``failed`` result with a message a venue owner can act on, never
as an exception: the caller records it against the post.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from .poster import Network, PostResult, SocialPost, validate_post

GRAPH_API = "https://graph.facebook.com"
GRAPH_API_VERSION = "v27.0"
log = logging.getLogger(__name__)

_NAMES: dict[str, str] = {"facebook": "Facebook", "instagram": "Instagram"}

# Graph API error codes, grouped by what the venue owner has to do about them.
_TOKEN_CODES = {102, 190}  # 190 covers expired, revoked and malformed tokens
_PERMISSION_CODES = {3, 10, 283}  # plus the 200-299 range
_RATE_CODES = {4, 17, 32, 80001, 80002, 613}
_TEMPORARY_CODES = {-1, 1, 2}
_NOT_READY_CODE = 9007  # Instagram: the container is still being prepared

_SUBCODES: dict[int, str] = {
    2207001: "Instagram had a problem on its side. Try again in a minute.",
    2207003: (
        "Instagram took too long to download the image. Check the image address opens "
        "quickly in a browser, then try again."
    ),
    2207004: "The image is too big for Instagram. Use a JPEG under 8 MB.",
    2207005: "Instagram only takes JPEG photos. Save the image as a .jpg and use that address.",
    2207006: "Instagram lost track of this post. Try again.",
    2207008: "Instagram lost track of this post. Try again.",
    2207009: (
        "Instagram can't use this image's shape. Use a photo between 4:5 (portrait) and "
        "1.91:1 (landscape); a square photo always works."
    ),
    2207010: (
        "The caption is too long for Instagram: at most 2,200 characters, 30 hashtags and "
        "20 @ mentions."
    ),
    2207020: "Instagram lost track of this post. Try again.",
    2207027: "Instagram is still preparing the image. Try again in a minute.",
    2207032: "Instagram couldn't prepare the image. Try again.",
    2207042: (
        "This Instagram account has reached its daily limit for posts made this way. Try "
        "again tomorrow."
    ),
    2207050: (
        "This Instagram account is restricted. Open the Instagram app and follow its steps "
        "to fix the account, then try again."
    ),
    2207051: (
        "Instagram blocked this post as possible spam. Wait a while, change the wording and "
        "try again."
    ),
    2207052: (
        "Instagram couldn't fetch the image from that address. It must be a public web "
        "address that opens the photo itself (a .jpg), not a page or a private link."
    ),
}

_TOKEN_MESSAGE = (
    "{name} says the access token has expired or is no longer valid. Make a new Page "
    "access token and put it in VOIDPOS_META_PAGE_ACCESS_TOKEN on the server."
)
_PERMISSION_MESSAGES: dict[str, str] = {
    "facebook": (
        "The access token isn't allowed to post to this Facebook Page. It needs the "
        "pages_manage_posts and pages_read_engagement permissions, from someone who can "
        "create content on the Page."
    ),
    "instagram": (
        "The access token isn't allowed to post to this Instagram account. It needs the "
        "instagram_basic, instagram_content_publish and pages_read_engagement permissions, and the Instagram "
        "account must be a professional account linked to the Facebook Page."
    ),
}


@dataclass(frozen=True)
class _Refusal:
    """What Meta said, reduced to what we branch on. ``message`` is Meta's own wording."""

    status: int
    code: int | None
    subcode: int | None
    message: str
    trace: str | None = None


@dataclass
class MetaPoster:
    """Posts to the venue's Facebook Page and its linked Instagram account."""

    page_access_token: str = field(repr=False)
    page_id: str | None = None
    instagram_account_id: str | None = None
    network: Network = "facebook"
    graph_version: str = GRAPH_API_VERSION
    client: httpx.Client | None = field(default=None, repr=False)
    # Instagram can need a moment between making the container and publishing it.
    publish_attempts: int = 4
    retry_wait_seconds: float = 2.0
    sleep: Callable[[float], None] = field(default=time.sleep, repr=False)

    def post(self, post: SocialPost) -> PostResult:
        validate_post(post)
        if post.network == "instagram":
            return self._post_instagram(post)
        return self._post_facebook(post)

    # --- Facebook ---------------------------------------------------------------------

    def _post_facebook(self, post: SocialPost) -> PostResult:
        if not self.page_id:
            return self._failed(post, "No Facebook Page is set up (VOIDPOS_META_PAGE_ID).")
        if post.image_url:
            # A photo post has no separate link field, so the link goes in the caption.
            caption = post.text
            if post.link and post.link not in caption:
                caption = f"{caption}\n\n{post.link}"
            answer = self._call(
                f"/{self.page_id}/photos", {"url": post.image_url, "caption": caption}
            )
        else:
            data = {"message": post.text}
            if post.link:
                data["link"] = post.link
            answer = self._call(f"/{self.page_id}/feed", data)
        if isinstance(answer, _Refusal):
            return self._failed(post, self._explain(answer, post.network))
        ref = answer.get("post_id") or answer.get("id")
        return PostResult(
            network=post.network, status="posted", external_ref=str(ref) if ref else None
        )

    # --- Instagram --------------------------------------------------------------------

    def _post_instagram(self, post: SocialPost) -> PostResult:
        if not self.instagram_account_id:
            return self._failed(
                post, "No Instagram account is set up (VOIDPOS_META_INSTAGRAM_ACCOUNT_ID)."
            )
        account = self.instagram_account_id
        container = self._call(
            f"/{account}/media", {"image_url": post.image_url or "", "caption": post.text}
        )
        if isinstance(container, _Refusal):
            return self._failed(post, self._explain(container, post.network))
        creation_id = container.get("id")
        if not creation_id:
            return self._failed(post, "Instagram didn't accept the image. Try again.")
        published: dict[str, Any] | _Refusal = _Refusal(0, None, None, "")
        for attempt in range(max(1, self.publish_attempts)):
            if attempt:
                self.sleep(self.retry_wait_seconds)
            published = self._call(f"/{account}/media_publish", {"creation_id": str(creation_id)})
            if not (isinstance(published, _Refusal) and published.code == _NOT_READY_CODE):
                break
        if isinstance(published, _Refusal):
            return self._failed(post, self._explain(published, post.network))
        ref = published.get("id")
        return PostResult(
            network=post.network, status="posted", external_ref=str(ref) if ref else None
        )

    # --- the Graph API ----------------------------------------------------------------

    def _call(self, path: str, data: dict[str, str]) -> dict[str, Any] | _Refusal:
        """One Graph API call. The token goes in the form body so it never appears in a
        URL, and nothing here logs the request."""
        body = {**data, "access_token": self.page_access_token}
        client = self.client or httpx.Client(
            base_url=f"{GRAPH_API}/{self.graph_version}", timeout=30
        )
        try:
            response = client.post(path, data=body)
        except httpx.HTTPError as exc:
            # The exception text can carry the request; log only what kind it was.
            log.warning("Meta unreachable for %s: %s", path, type(exc).__name__)
            return _Refusal(0, None, None, "")
        finally:
            if self.client is None:
                client.close()
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if not isinstance(payload, dict):
            payload = {}
        error = payload.get("error")
        if response.status_code >= 400 or isinstance(error, dict):
            error = error if isinstance(error, dict) else {}
            refusal = _Refusal(
                status=response.status_code,
                code=_as_int(error.get("code")),
                subcode=_as_int(error.get("error_subcode")),
                message=str(error.get("error_user_msg") or error.get("message") or ""),
                trace=str(error.get("fbtrace_id")) if error.get("fbtrace_id") else None,
            )
            log.warning(
                "Meta refused %s: http=%s code=%s subcode=%s trace=%s",
                path, refusal.status, refusal.code, refusal.subcode, refusal.trace,
            )
            return refusal
        return payload

    def _explain(self, refusal: _Refusal, network: Network) -> str:
        """A refusal in words a venue owner can act on."""
        name = _NAMES[network]
        if refusal.status == 0:
            return (
                f"Couldn't reach {name}. Check the internet connection and try again. If "
                f"this happened while posting, look at your {name} page before trying "
                "again, in case the post went out."
            )
        code, subcode = refusal.code, refusal.subcode
        if subcode in _SUBCODES:
            return _SUBCODES[subcode]
        if code in _TOKEN_CODES:
            return _TOKEN_MESSAGE.format(name=name)
        if code is not None and (code in _PERMISSION_CODES or 200 <= code <= 299):
            return _PERMISSION_MESSAGES[network]
        if code in _RATE_CODES:
            return f"{name} is limiting how often this account can post. Wait a while, then try again."
        if code == 324:
            return (
                "Facebook couldn't use the image at that address. It must be a public web "
                "address that opens the photo itself."
            )
        if code == 368:
            return (
                f"{name} blocked this post as possible spam. Wait a while, change the "
                "wording and try again."
            )
        if code in _TEMPORARY_CODES or refusal.status >= 500:
            return f"{name} had a problem on its side. Try again in a minute."
        said = self._scrub(refusal.message).strip()
        return f"{name} refused the post: {said}" if said else f"{name} refused the post."

    def _scrub(self, text: str) -> str:
        """Meta doesn't echo tokens back, but a message is stored and shown, so be sure."""
        return text.replace(self.page_access_token, "[token]") if text else text

    def _failed(self, post: SocialPost, detail: str) -> PostResult:
        return PostResult(network=post.network, status="failed", detail=self._scrub(detail))


def _as_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return None
    return None
