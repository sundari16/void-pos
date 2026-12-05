"""Unsubscribe links: a per-customer token nobody can guess or forge.

The token is the customer id, the venue's location id and a signature over both, made with
a server secret (``VOIDPOS_UNSUBSCRIBE_SECRET``, or a key derived from the admin token when
that is unset). It carries no expiry: an old email's link keeps working. Someone who changes
a character, or swaps in another customer's id, fails the signature check.
"""

from __future__ import annotations

import base64
import hashlib
import hmac

from ..config import Settings

_ID_LEN = 26  # a ULID
_SIG_LEN = 22  # 16 bytes, base64url without padding
_CONTEXT = b"void-pos/unsubscribe/v1"


def _key(settings: Settings) -> bytes | None:
    secret = settings.unsubscribe_secret or settings.admin_token
    if secret is None:
        return None
    return hmac.new(
        secret.get_secret_value().encode("utf-8"), _CONTEXT, hashlib.sha256
    ).digest()


def _sign(key: bytes, customer_id: str, location_id: str) -> str:
    mac = hmac.new(key, f"{customer_id}{location_id}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac[:16]).decode("ascii").rstrip("=")


def make_token(settings: Settings, customer_id: str, location_id: str) -> str | None:
    """The token for this customer at this venue, or None when no server secret is set."""
    key = _key(settings)
    if key is None:
        return None
    return f"{customer_id}{location_id}{_sign(key, customer_id, location_id)}"


def read_token(settings: Settings, token: str) -> tuple[str, str] | None:
    """(customer id, location id) when the signature holds, else None."""
    key = _key(settings)
    if key is None or len(token) != 2 * _ID_LEN + _SIG_LEN or not token.isascii():
        return None
    customer_id, location_id, sig = (
        token[:_ID_LEN],
        token[_ID_LEN : 2 * _ID_LEN],
        token[2 * _ID_LEN :],
    )
    if not hmac.compare_digest(sig.encode(), _sign(key, customer_id, location_id).encode()):
        return None
    return customer_id, location_id


def link_base(settings: Settings) -> tuple[str, bool]:
    """Where unsubscribe links point, and whether that is the venue's public address. With
    no public address set, links use the first browser origin the API allows, which only
    works on the shop's own network."""
    if settings.public_web_url:
        return settings.public_web_url.rstrip("/"), True
    origins = settings.cors_origin_list
    return (origins[0].rstrip("/") if origins else "http://localhost:3000"), False


def unsubscribe_url(settings: Settings, customer_id: str, location_id: str) -> str | None:
    token = make_token(settings, customer_id, location_id)
    if token is None:
        return None
    return f"{link_base(settings)[0]}/unsubscribe/{token}"
