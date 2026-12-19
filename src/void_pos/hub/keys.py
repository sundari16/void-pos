"""Hub keys: what a venue's hub box signs in with at the upstream (the cloud system of
record). A key opens one location only. Only its SHA-256 hash is stored, so a leaked
database does not leak working keys; the key itself is shown once, when issued."""

from __future__ import annotations

import hmac
import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..clock import utcnow
from ..devices import get_location, hash_secret
from ..errors import InvalidRequest, NotFound
from ..models import HubKey

KEY_PREFIX = "vhub_"


def issue_hub_key(session: Session, *, location_id: str, name: str) -> tuple[HubKey, str]:
    """Make a key for ``location_id``. Returns the row and the key, which is not kept."""
    get_location(session, location_id)
    name = name.strip()
    if not name:
        raise InvalidRequest("give the hub a name, e.g. 'Kitchen box'", code="invalid_name")
    key = KEY_PREFIX + secrets.token_urlsafe(32)
    row = HubKey(location_id=location_id, name=name, key_hash=hash_secret(key))
    session.add(row)
    session.flush()
    return row, key


def list_hub_keys(session: Session, location_id: str) -> list[HubKey]:
    get_location(session, location_id)
    return list(
        session.scalars(
            select(HubKey).where(HubKey.location_id == location_id).order_by(HubKey.created_at, HubKey.id)
        ).all()
    )


def revoke_hub_key(session: Session, key_id: str) -> HubKey:
    """Cut a hub off: its key stops working at once. Revoking twice is harmless."""
    row = session.get(HubKey, key_id)
    if row is None:
        raise NotFound("hub key not found")
    if row.revoked_at is None:
        row.revoked_at = utcnow()
    session.flush()
    return row


def authenticate_hub_key(session: Session, key: str) -> HubKey | None:
    """The key's row, or None when it is unknown or revoked. Checked on every call, so a
    revoked key stops working at once. The key is found by its hash (it is 32 random bytes,
    so the hash gives nothing away) and the hashes are then compared in constant time."""
    presented = hash_secret(key)
    row = session.scalars(select(HubKey).where(HubKey.key_hash == presented)).first()
    if row is None or not hmac.compare_digest(row.key_hash, presented):
        return None
    if row.revoked_at is not None:
        return None
    row.last_used_at = utcnow()
    return row
