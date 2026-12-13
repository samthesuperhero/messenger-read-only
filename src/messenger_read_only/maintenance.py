"""Protect unsettled work while aging settled payloads and reporting storage pressure."""

import asyncio
import shutil
import sqlite3
import time
from pathlib import Path

from .config import Policy, stamp
from .logs import log


def storage(db: sqlite3.Connection) -> dict:
    """Measure database allocation and unacknowledged payload pressure.

    :param db: Open state database in the CLI status snapshot.
    :returns: Byte counters, oldest creation time in Moscow and queue age in seconds.
    """
    name = db.execute("PRAGMA database_list").fetchone()[2]
    page_size = db.execute("PRAGMA page_size").fetchone()[0]
    size, oldest = db.execute("""SELECT coalesce(sum(length(CAST(body AS BLOB))),0),min(created_at)
                                 FROM deliveries WHERE done=0 AND abandoned=0""").fetchone()
    return dict(database_bytes=page_size*db.execute("PRAGMA page_count").fetchone()[0],
                reusable_bytes=page_size*db.execute("PRAGMA freelist_count").fetchone()[0],
                free_bytes=shutil.disk_usage(Path(name).parent).free if name else None,
                pending_payload_bytes=size,oldest_pending=stamp(oldest) if oldest is not None else None,
                oldest_pending_seconds=max(0,int(time.time()-oldest)) if oldest is not None else None)


def prune(db: sqlite3.Connection, policy: Policy, now: float) -> int:
    """Expire settled state under one short writer lock, leaving pending rows and media intact.

    :param db: Idle application connection.
    :param policy: Retention durations in elapsed days.
    :param now: Fixed Unix sweep timestamp in seconds.
    :returns: Number of changed rows. Repeat after yielding until zero.
    """
    start = db.total_changes
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""UPDATE deliveries SET body='' WHERE rowid IN
                      (SELECT rowid FROM deliveries WHERE done=1 AND body<>'' AND settled_at<? LIMIT 500)""",
                   (now-policy.payload_days*86400,))
        # Keep job counts stable until the job itself expires. Detach old IDs in
        # the same transaction as job removal so delivery foreign keys remain valid.
        expired = db.execute("""SELECT id FROM jobs WHERE finished_at<?
                                AND NOT EXISTS (SELECT 1 FROM deliveries WHERE job=jobs.id AND done=0 AND abandoned=0)
                                LIMIT 25""",(now-policy.job_days*86400,)).fetchall()
        db.executemany("UPDATE deliveries SET job=NULL WHERE job=?",expired)
        db.executemany("DELETE FROM jobs WHERE id=?",expired)
        db.execute("""DELETE FROM deliveries WHERE rowid IN
                      (SELECT rowid FROM deliveries WHERE job IS NULL AND (done=1 OR abandoned=1)
                       AND settled_at<? LIMIT 500)""",(now-policy.dedup_days*86400,))
    return db.total_changes-start


async def maintain(db: sqlite3.Connection, policy: Policy) -> None:
    """Sweep on startup and hourly without disrupting ingestion during a storage outage.

    :param db: Shared event-loop connection.
    :param policy: Validated release retention settings.
    """
    while True:
        now = time.time()
        try:
            while prune(db,policy,now):
                await asyncio.sleep(0)
        except sqlite3.Error as exc:
            log("retention","sweep_failed",reason=type(exc).__name__)
        await asyncio.sleep(3600)


def failures(db: sqlite3.Connection, consumer: str, after: str = "") -> list:
    """List up to 100 failed pending events without exposing credentials or bodies.

    :param db: Open application database.
    :param consumer: Exact destination label.
    :param after: Exclusive event ID cursor for the next page.
    :returns: Event and job identifiers, attempt counts, sanitized errors and Moscow times.
    """
    rows = db.execute("""SELECT event,job,attempts,blocked,last_error,created_at,attempted_at,due
                         FROM deliveries WHERE consumer=? AND event>? AND done=0 AND abandoned=0
                         AND attempts>0 ORDER BY event LIMIT 100""",(consumer,after))
    return [dict(event_id=row["event"],job_id=row["job"],attempts=row["attempts"],
                 state="blocked" if row["blocked"] else "retrying",error=row["last_error"],
                 queued_at=stamp(row["created_at"]),last_attempt=stamp(row["attempted_at"]) if row["attempted_at"] else None,
                 next_attempt=stamp(row["due"]) if row["due"] else None) for row in rows]


def resolve(db: sqlite3.Connection, consumer: str, event: str, abandon: bool) -> None:
    """Schedule one failed delivery now or permanently discard it under the service lock.

    :param db: Idle operator connection.
    :param consumer: Destination owning the event.
    :param event: Exact event ID from the failure list.
    :param abandon: True only after operator confirmation and exclusive service ownership.
    :raises KeyError: Unknown, unattempted or already settled delivery.
    """
    with db:
        where = " WHERE consumer=? AND event=? AND done=0 AND abandoned=0 AND attempts>0"
        if abandon:
            result = db.execute("UPDATE deliveries SET abandoned=1,blocked=0,body='',settled_at=?,last_error='operator_abandoned'"+where,
                                (time.time(),consumer,event))
        else:
            result = db.execute("UPDATE deliveries SET due=0"+where,(consumer,event))
        if not result.rowcount:
            raise KeyError("no failed delivery")
