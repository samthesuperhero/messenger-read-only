"""Translate observations into provider-neutral envelopes and durable per-consumer work."""

import base64
import hashlib
import json
import sqlite3
import time
import uuid
from datetime import datetime

from .config import Policy, stamp
from .senders import Sender, resolve


class JobLimit(ValueError):
    """A consumer already owns the configured maximum number of unsettled jobs."""


def native_json(value: object) -> str:
    """Encode native bytes as base64 and all native datetimes in Moscow local time.

    :param value: Native object encountered by the JSON encoder.
    :raises TypeError: Unsupported native type.
    """
    if isinstance(value, bytes):
        return base64.b64encode(value).decode("ascii")
    if isinstance(value, datetime):
        return stamp(value.timestamp())
    raise TypeError("unsupported native JSON value")


def key(*parts: object) -> str:
    """Hash a length-unambiguous JSON tuple into a stable public identifier.

    :param parts: JSON-compatible identity components.
    :returns: SHA-256 hex identifier.
    """
    return hashlib.sha256(json.dumps(parts, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def observation(db: sqlite3.Connection, account: str, source: str, event: str, consumer: str | None, now: float) -> tuple[int,float] | None:
    """Allocate one durable position per routed observation under the existing writer lock.

    :param db: Connection already writing the post in the caller's transaction.
    :param account: Local account label defining the sequence scope with source.
    :param source: Signed decimal source ID.
    :param event: Original payload-based event ID, independent of allocation and delivery.
    :param consumer: Only this backfill recipient, or all matching live routes when None.
    :param now: Unix seconds for a first observation.
    :returns: Position and original timestamp, or None when no new recipient needs work.
    """
    missing = db.execute("""SELECT 1 FROM routes r WHERE r.account=? AND r.source=?
                            AND (? IS NULL OR r.consumer=?)
                            AND NOT EXISTS (SELECT 1 FROM deliveries d WHERE d.event=? AND d.consumer=r.consumer)
                            LIMIT 1""",(account,source,consumer,consumer,event)).fetchone()
    if not missing:
        return None
    # A new route may see a replay while another consumer retains only an ID.
    prior = db.execute("""SELECT source_sequence,source_observed_at FROM deliveries
                          WHERE event=? AND source_sequence IS NOT NULL LIMIT 1""",(event,)).fetchone()
    if prior:
        return prior[0],prior[1]
    sequence = db.execute("""INSERT INTO source_sequences(account,source,last_sequence) VALUES (?,?,1)
                             ON CONFLICT(account,source) DO UPDATE SET last_sequence=last_sequence+1
                             RETURNING last_sequence""",(account,source)).fetchone()[0]
    return sequence,now


def enqueue(db: sqlite3.Connection, account: str, source: str, post: int, kind: str, message=None, job: str | None = None, consumer: str | None = None, *, sender: Sender | None = None, owner: Sender | None = None) -> None:
    """Record an enabled observation under a writer lock, skipping disabled sources.

    Start a transaction if necessary. The caller owns commit or rollback.

    :param db: Backend connection participating in the caller's transaction.
    :param account: Local account label.
    :param source: Signed source ID as a decimal string.
    :param post: Native message number.
    :param kind: Wire change type.
    :param message: Native message or None for deletion.
    :param job: Backfill job ID or None for live.
    :param consumer: Destination restricted to this consumer for a backfill.
    :param sender: Actor captured with a live update, if available.
    :param owner: Verified account profile for history or legacy replay.
    :raises ValueError: Inconsistent event type, message or delivery scope.
    """
    if kind not in ("post.created","post.edited","post.deleted","post.snapshot") or (message is None) != (kind=="post.deleted"):
        raise ValueError("invalid post observation")
    if (kind=="post.snapshot") != (job is not None) or (job is None) != (consumer is None):
        raise ValueError("invalid delivery scope")
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    if db.execute("SELECT 1 FROM disabled_sources WHERE account=? AND source=?",(account,source)).fetchone():
        return
    payload = json.loads(message.to_json(default=native_json)) if message is not None else None
    event = key(account, source, post, kind, job, payload)
    files = []
    if message is not None:
        medium = getattr(message,"photo",None) or getattr(message,"document",None)
        if medium:
            native = f"{type(medium).__name__}:{medium.id}"
            identifier = key(account, source, post, native)
            info = message.file
            db.execute("INSERT OR IGNORE INTO media (id,account,source,post,native,name,mime,size) VALUES (?,?,?,?,?,?,?,?)", (identifier, account, source, post, native, info.name, info.mime_type, info.size))
            files.append(dict(id=native, download_path=f"/v1/attachments/{native}", filename=info.name, media_type=info.mime_type, size_bytes=info.size))
    db.execute("INSERT OR IGNORE INTO posts VALUES (?,?,?)", (account,source,post))
    now = time.time()
    if job is None:
        db.execute("UPDATE accounts SET observed_at=? WHERE id=?", (now,account))
    position = observation(db,account,source,event,consumer,now)
    if position is None:
        return
    sequence,observed = position
    actor = (sender or resolve(db,account,message,owner=owner)) if message is not None else None
    sender_id,username,display = actor or (None,None,None)
    body = dict(sender_id=sender_id, sender_username=username, sender_display_name=display,
                version="0.1", event_id=event, kind=kind, account_id=account, source_id=source,
                post_id=str(post), observed_at=stamp(observed), job_id=job, payload=payload, attachments=files,
                source_sequence=sequence, delivery_mode="backfill" if job is not None else "live",
                message_created_at=payload.get("date") if payload else None,
                message_edited_at=payload.get("edit_date") if payload else None)
    db.execute("""INSERT INTO deliveries(event,consumer,job,body,created_at,due,source_sequence,source_observed_at)
                  SELECT ?,consumer,?,?,?,?,?,? FROM routes WHERE account=? AND source=? AND (? IS NULL OR consumer=?)
                  ON CONFLICT(event,consumer) DO NOTHING""",
               (event,job,json.dumps(body,ensure_ascii=False),now,now,sequence,observed,account,source,consumer,consumer))


def request_job(db: sqlite3.Connection, consumer: str, account: str, source: str, days: int, token: str, policy: Policy = Policy()) -> str:
    """Persist an idempotent request after checking the current route.

    :param db: Idle SQLite connection owned by the caller.
    :param consumer: Authenticated or operator-selected recipient.
    :param account: Local account identity.
    :param source: Monitored source identity.
    :param days: Positive whole number of elapsed days.
    :param token: Consumer-scoped idempotency key.
    :param policy: Maximum unsettled jobs, checked after idempotency under the writer lock.
    :raises JobLimit: This new job would exceed the consumer quota.
    :returns: Existing or new job ID.
    :raises KeyError: If the consumer lacks a route.
    :raises FileExistsError: If a request key is reused with changed input.
    """
    if type(days) is not int or not 1 <= days <= 3652058 or not isinstance(token,str) or not 1 <= len(token) <= 255:
        raise ValueError("invalid depth or idempotency key")
    with db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM enabled_routes WHERE consumer=? AND account=? AND source=?", (consumer,account,source)).fetchone():
            raise KeyError("unknown subscription")
        old = db.execute("SELECT id,account,source,depth FROM jobs WHERE consumer=? AND request_key=?", (consumer,token)).fetchone()
        if old:
            if tuple(old)[1:] != (account, source, days):
                raise FileExistsError("conflicting idempotency key")
            return old[0]
        if db.execute("SELECT count(*) FROM jobs WHERE consumer=? AND finished_at IS NULL",(consumer,)).fetchone()[0] >= policy.jobs_per_consumer:
            raise JobLimit("pending job limit reached")
        identifier = uuid.uuid4().hex
        db.execute("INSERT INTO jobs(id,consumer,account,source,depth,upper,request_key) VALUES(?,?,?,?,?,?,?)", (identifier,consumer,account,source,days,time.time(),token))
        return identifier


def job_status(db: sqlite3.Connection, consumer: str, identifier: str) -> dict:
    """Read job progress, counting only acknowledged callbacks as delivered.

    :param db: Runtime database.
    :param consumer: Required ownership scope.
    :param identifier: Job ID from acceptance.
    :returns: Public progress object.
    :raises KeyError: If missing or owned by another consumer.
    """
    row = db.execute("SELECT scanned,cursor,failure FROM jobs WHERE id=? AND consumer=?", (identifier,consumer)).fetchone()
    if not row:
        raise KeyError("unknown job")
    total, delivered, blocked, abandoned = db.execute("SELECT count(*),coalesce(sum(done),0),coalesce(sum(blocked),0),coalesce(sum(abandoned),0) FROM deliveries WHERE job=?", (identifier,)).fetchone()
    if row["failure"]:
        return dict(job_id=identifier,state="failed",delivered_count=delivered,error=row["failure"])
    if blocked:
        return dict(job_id=identifier,state="blocked",delivered_count=delivered,blocked_count=blocked)
    if abandoned and row["scanned"] and total == delivered+abandoned:
        return dict(job_id=identifier,state="failed",delivered_count=delivered,error="delivery_abandoned")
    state = "completed" if row[0] and total == delivered else "running" if total or row[0] or row[1] else "queued"
    return dict(job_id=identifier, state=state, delivered_count=delivered)
