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

from sqlalchemy import exists, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from ..clock import as_aware, utcnow
from ..errors import Conflict, InvalidRequest, VoidPosError
from ..models import Event, HubState, HubUpstreamEvent
from ..models.hub import HUB_STATE_ID
from ..sync import sequence_events
from .client import HubClient
from .replica import apply_bootstrap, apply_counters, apply_upstream_events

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
    """What went wrong, safe to store and show. A database error's own text quotes the row
    it failed on, and a bootstrap row carries PIN and token hashes, so only its first line
    (the constraint, not the values) is kept."""
    if isinstance(exc, VoidPosError):
        text = exc.message
    elif isinstance(exc, SQLAlchemyError):
        orig = getattr(exc, "orig", None)
        first = (str(orig).splitlines() or [""])[0] if orig is not None else ""
        text = f"{type(exc).__name__}: {first}".rstrip(": ")
    else:
        text = f"{type(exc).__name__}: {exc}"
    return text[:300]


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
        if state.location_id is not None and boot["location_id"] != state.location_id:
            raise Conflict(
                "this box already holds another venue; a hub serves one venue, so give a "
                "different venue's key a fresh database",
                code="hub_other_venue",
            )
        rows_changed = 0
        bootstrapped = False
        if not boot["unchanged"]:
            rows_changed = sum(apply_bootstrap(session, boot).values())
            state.bootstrap_digest = boot["digest"]
            bootstrapped = True
        state.location_id = boot["location_id"]
        apply_counters(session, boot.get("counters", []))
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
    sent: int = 0
    applied: int = 0
    duplicate: int = 0
    rejected: int = 0
    # Recorded upstream, but its order was not there or had already moved on (the upstream
    # settles those: see "Who settles a disagreement" in docs/hub-mode.md).
    other: int = 0


def _waiting(state: HubState) -> Any:
    """This hub's own events not yet sent: past the cursor, and not ones that came from the
    upstream in the first place."""
    return (
        Event.location_id == state.location_id,
        Event.sync_seq > state.push_cursor,
        ~exists().where(HubUpstreamEvent.event_id == Event.event_id),
    )


def _pending(session: Session, state: HubState, limit: int) -> list[Event]:
    """The next batch to send, in the order this hub applied the events. The upstream sorts
    each batch by ``(occurred_at, event_id)``; tills' clocks disagree, so a batch is cut
    wherever that order would differ from ours (a payment stamped earlier than the order it
    pays, say). Batch after batch, the upstream then applies everything in the hub's order."""
    rows = session.scalars(
        select(Event).where(*_waiting(state)).order_by(Event.sync_seq).limit(limit)
    ).all()
    batch: list[Event] = []
    latest: tuple[Any, str] | None = None
    for event in rows:
        key = (as_aware(event.occurred_at), event.event_id)
        if latest is not None and key < latest:
            break
        batch.append(event)
        latest = key
    return batch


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


def hub_push(session: Session, client: HubClient, *, batch_size: int = PUSH_BATCH) -> PushReport:
    """Send the events this hub took to the upstream, from a stored cursor. Resumable: the
    cursor moves (and is committed) only after the upstream has answered for a batch, and
    the upstream treats an event it already has as a no-op. So if the answer is lost, or
    this process dies before the cursor is stored, the batch simply goes again: nothing is
    lost and nothing is applied twice."""
    state = get_state(session)
    if state.location_id is None:
        raise InvalidRequest("this hub has not pulled yet: run hub-pull first", code="hub_not_pulled")
    report = PushReport()
    try:
        sequence_events(session, state.location_id)
        session.commit()
        for _ in range(MAX_PAGES):
            batch = _pending(session, state, batch_size)
            if not batch:
                break
            acks = client.replicate([_wire(e) for e in batch])["acks"]
            rejected = 0
            for ack in acks:
                if ack["status"] == "applied":
                    report.applied += 1
                elif ack["status"] == "duplicate":
                    report.duplicate += 1
                elif ack["status"] == "rejected":
                    rejected += 1
                    state.last_rejection = (
                        f"{ack['event_id']}: {ack.get('code')} {ack.get('detail') or ''}"
                    )[:300]
                else:
                    report.other += 1
            report.sent += len(batch)
            report.rejected += rejected
            state.push_cursor = batch[-1].sync_seq or state.push_cursor
            state.pushed_total += len(batch)
            state.rejected_total += rejected
            session.commit()
        state.last_push_at = utcnow()
        state.last_push_error = None
        session.commit()
        return report
    except Exception as exc:
        session.rollback()
        state = get_state(session)
        state.last_push_error = _short(exc)
        session.commit()
        raise


def hub_status(session: Session) -> dict[str, Any]:
    """Last pull and push, the last error of each, and how many events wait to go upstream.
    On a server that has never pulled (not a hub) it reads nothing else and writes nothing."""
    state = session.get(HubState, HUB_STATE_ID)
    waiting = 0
    if state is not None and state.location_id is not None:
        sequence_events(session, state.location_id)
        waiting = int(
            session.scalar(select(func.count()).select_from(Event).where(*_waiting(state))) or 0
        )
        session.commit()
    return {
        "location_id": state.location_id if state else None,
        "last_pull_at": state.last_pull_at.isoformat() if state and state.last_pull_at else None,
        "last_push_at": state.last_push_at.isoformat() if state and state.last_push_at else None,
        "last_pull_error": state.last_pull_error if state else None,
        "last_push_error": state.last_push_error if state else None,
        "events_waiting": waiting,
        "events_sent_total": state.pushed_total if state else 0,
        "events_rejected_total": state.rejected_total if state else 0,
        "last_rejection": state.last_rejection if state else None,
    }


def hub_sync_once(
    sessions: sessionmaker[Session], client: HubClient, *, history_days: int
) -> tuple[PullReport | None, PushReport | None]:
    """One round: pull, then push. Each half is tried even when the other fails, whatever
    the failure: a refresh that trips on one bad row must not hold the venue's sales back."""
    pulled: PullReport | None = None
    pushed: PushReport | None = None
    first: Exception | None = None
    with sessions() as session:
        try:
            pulled = hub_pull(session, client, history_days=history_days)
        except Exception as exc:  # noqa: BLE001 - the push below must still be tried
            first = exc
    with sessions() as session:
        try:
            pushed = hub_push(session, client)
        except Exception as exc:  # noqa: BLE001 - raised below, once both halves have run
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
    """Sync every ``interval`` seconds; after a round that fails (the upstream unreachable
    or refusing, or anything else), double the wait up to ``max_backoff`` and go back to
    ``interval`` after the first success. Nothing but an interrupt stops the loop.
    ``rounds`` bounds it (tests); None runs until interrupted."""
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
        except Exception as exc:  # noqa: BLE001 - the loop must outlive any one bad round
            wait = min(max(wait * 2, interval), max_backoff)
            report(f"sync failed ({_short(exc)}); trying again in {wait:.0f}s")
        if rounds is None or done < rounds:
            sleep(wait)
