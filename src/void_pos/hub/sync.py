"""The hub side: pull reference data and events from the upstream, push the hub's own
events up, report status, and run both on a loop that backs off while the upstream is away.

Everything a till does on the hub goes through the usual routes and the usual ingest path;
this module only moves data between the hub's database and the upstream's.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from ..clock import as_aware, utcnow
from ..errors import InvalidRequest, VoidPosError
from ..models import Event, HubState, HubUpstreamEvent
from ..models.hub import HUB_STATE_ID
from ..sync import sequence_events
from .client import HubClient
from .replica import apply_bootstrap, apply_upstream_events

PUSH_BATCH = 200
PULL_BATCH = 200
MAX_PAGES = 200


def get_state(session: Session) -> HubState:
    state = session.get(HubState, HUB_STATE_ID)
    if state is None:
        state = HubState(id=HUB_STATE_ID, push_cursor=0, pushed_total=0, rejected_total=0)
        session.add(state)
        session.flush()
    return state


def _short(exc: Exception) -> str:
    return (exc.message if isinstance(exc, VoidPosError) else f"{type(exc).__name__}: {exc}")[:300]


@dataclass
class PullReport:
    bootstrapped: bool
    rows_changed: int
    events_applied: int
    events_seen: int


def hub_pull(session: Session, client: HubClient, *, history_days: int = 2) -> PullReport:
    """Refresh the reference data (cheap when nothing changed) and catch up with the events
    other tills recorded upstream. Commits as it goes, so a dropped line loses nothing."""
    state = get_state(session)
    try:
        boot = client.bootstrap(cursor=state.bootstrap_digest)
        rows_changed = 0
        bootstrapped = False
        if not boot["unchanged"]:
            rows_changed = sum(apply_bootstrap(session, boot).values())
            state.location_id = boot["location_id"]
            state.bootstrap_digest = boot["digest"]
            bootstrapped = True
        elif state.location_id is None:
            state.location_id = boot["location_id"]
        session.commit()

        since = (utcnow() - timedelta(days=history_days)).date().isoformat()
        seen = applied = 0
        for _ in range(MAX_PAGES):
            page = client.events(cursor=state.pull_cursor, limit=PULL_BATCH, since=since)
            counts = apply_upstream_events(session, page["events"])
            seen += len(page["events"])
            applied += counts["applied"]
            state.pull_cursor = page["next_cursor"]
            session.commit()
            if not page["has_more"]:
                break
        state.last_pull_at = utcnow()
        state.last_pull_error = None
        session.commit()
        return PullReport(bootstrapped, rows_changed, applied, seen)
    except Exception as exc:
        session.rollback()
        state = get_state(session)
        state.last_pull_error = _short(exc)
        session.commit()
        raise


@dataclass
class PushReport:
    sent: int
    applied: int
    duplicate: int
    rejected: int


def _pending(session: Session, state: HubState, limit: int) -> list[Event]:
    assert state.location_id is not None
    return list(
        session.scalars(
            select(Event)
            .where(
                Event.location_id == state.location_id,
                Event.sync_seq > state.push_cursor,
                Event.event_id.not_in(select(HubUpstreamEvent.event_id)),
            )
            .order_by(Event.sync_seq)
            .limit(limit)
        ).all()
    )


def _wire(event: Event) -> dict[str, Any]:
    return {
        "event_id": event.event_id,
        "device_id": event.device_id,
        "seq": event.seq,
        "location_id": event.location_id,
        "business_date": event.business_date.isoformat(),
        "occurred_at": as_aware(event.occurred_at).isoformat(),
        "type": event.type,
        "payload": event.payload,
    }


def hub_push(session: Session, client: HubClient) -> PushReport:
    """Send the events this hub took to the upstream, from a stored cursor. Resumable: the
    cursor moves only after the upstream has answered for a batch, and the upstream treats a
    repeat as a no-op, so a drop mid-batch costs nothing."""
    state = get_state(session)
    if state.location_id is None:
        raise InvalidRequest("this hub has not pulled yet: run hub-pull first", code="hub_not_pulled")
    sent = applied = duplicate = rejected = 0
    try:
        sequence_events(session, state.location_id)
        session.commit()
        for _ in range(MAX_PAGES):
            batch = _pending(session, state, PUSH_BATCH)
            if not batch:
                break
            acks = client.replicate([_wire(e) for e in batch])["acks"]
            for ack in acks:
                if ack["status"] == "applied":
                    applied += 1
                elif ack["status"] == "duplicate":
                    duplicate += 1
                elif ack["status"] == "rejected":
                    rejected += 1
                    state.last_rejection = (
                        f"{ack['event_id']}: {ack.get('code')} {ack.get('detail') or ''}"
                    )[:300]
            sent += len(batch)
            state.push_cursor = batch[-1].sync_seq or state.push_cursor
            state.pushed_total += len(batch)
            state.rejected_total += sum(1 for a in acks if a["status"] == "rejected")
            session.commit()
            if len(batch) < PUSH_BATCH:
                break
        state.last_push_at = utcnow()
        state.last_push_error = None
        session.commit()
        return PushReport(sent, applied, duplicate, rejected)
    except Exception as exc:
        session.rollback()
        state = get_state(session)
        state.last_push_error = _short(exc)
        session.commit()
        raise


def hub_status(session: Session) -> dict[str, Any]:
    state = get_state(session)
    waiting = 0
    if state.location_id is not None:
        sequence_events(session, state.location_id)
        waiting = int(
            session.scalar(
                select(func.count())
                .select_from(Event)
                .where(
                    Event.location_id == state.location_id,
                    Event.sync_seq > state.push_cursor,
                    Event.event_id.not_in(select(HubUpstreamEvent.event_id)),
                )
            )
            or 0
        )
    session.commit()
    return {
        "location_id": state.location_id,
        "last_pull_at": state.last_pull_at.isoformat() if state.last_pull_at else None,
        "last_push_at": state.last_push_at.isoformat() if state.last_push_at else None,
        "last_pull_error": state.last_pull_error,
        "last_push_error": state.last_push_error,
        "events_waiting": waiting,
        "events_sent_total": state.pushed_total,
        "events_rejected_total": state.rejected_total,
        "last_rejection": state.last_rejection,
    }


def hub_sync_once(
    sessions: sessionmaker[Session], client: HubClient, *, history_days: int
) -> tuple[PullReport | None, PushReport | None]:
    """One round: pull, then push. Each half is tried even when the other fails."""
    pulled: PullReport | None = None
    pushed: PushReport | None = None
    first: Exception | None = None
    with sessions() as session:
        try:
            pulled = hub_pull(session, client, history_days=history_days)
        except VoidPosError as exc:
            first = exc
    with sessions() as session:
        try:
            pushed = hub_push(session, client)
        except VoidPosError as exc:
            first = first or exc
    if first is not None:
        raise first
    return pulled, pushed


def hub_loop(
    sessions: sessionmaker[Session],
    client: HubClient,
    *,
    interval: float,
    max_backoff: float,
    history_days: int,
    report: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
    rounds: int | None = None,
) -> None:
    """Sync every ``interval`` seconds; while the upstream is unreachable or refuses, double
    the wait up to ``max_backoff`` and go back to ``interval`` after the first success.
    ``rounds`` bounds the loop (tests); None runs until interrupted."""
    wait = interval
    done = 0
    while rounds is None or done < rounds:
        done += 1
        try:
            pulled, pushed = hub_sync_once(sessions, client, history_days=history_days)
            wait = interval
            report(
                f"synced: {pulled.events_applied if pulled else 0} event(s) in, "
                f"{pushed.sent if pushed else 0} out"
            )
        except VoidPosError as exc:
            wait = min(max(wait * 2, interval), max_backoff)
            report(f"upstream not available ({exc.message}); trying again in {wait:.0f}s")
        if rounds is None or done < rounds:
            sleep(wait)
