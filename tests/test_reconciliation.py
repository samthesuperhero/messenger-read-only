"""Verify source counters, compatibility and the consumer projection across both endpoints."""

import asyncio
import json
import runpy
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from itertools import permutations
from pathlib import Path
from unittest.mock import patch

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from telethon import types

from messenger_read_only.db import connect, migrate
from messenger_read_only.events import enqueue, key, request_job
from messenger_read_only.http import deliver
from messenger_read_only.maintenance import prune
from messenger_read_only.config import Policy

# Load the independently usable consumer example directly from this checkout.
ROOT = Path(__file__).resolve().parents[1]
CONTRACT = ROOT/"contract"
reconcile = runpy.run_path(str(ROOT/"examples/reconcile.py"))["reconcile"]
# Freeze the 0.1.3 reader's fields so a change to the current schema cannot hide a break.
LEGACY = {"version","event_id","kind","account_id","source_id","post_id","observed_at","job_id","payload","attachments"}
# Sender fields arrive together independently of the older observation metadata.
SENDERS = {"sender_id","sender_username","sender_display_name"}
ADDITIONS = {"source_sequence","delivery_mode","message_created_at","message_edited_at"}


def register(db):
    """Populate private destinations and three independently sequenced account/source pairs.

    :param db: Migrated fixture database.
    """
    with db:
        db.execute("INSERT INTO accounts(id,identity) VALUES ('a',1),('b',2)")
        db.execute("INSERT INTO sources VALUES ('a','10','first'),('a','20','second'),('b','10','third')")
        for name in ("one","two","later"):
            db.execute("INSERT INTO consumers VALUES (?,?,?,?,?)",(name,name,"live","history","secret"))
        db.execute("INSERT INTO routes VALUES ('one','a','10'),('two','a','10'),('one','a','20'),('one','b','10')")


@pytest.fixture
def ledger(tmp_path):
    """Create the current ledger in a disposable directory.

    :param tmp_path: Private pytest storage.
    :yields: Shared database connection.
    """
    with closing(connect(tmp_path/"state.db")) as db:
        migrate(db)
        register(db)
        yield db


def message(text,second=None):
    """Construct a real message crossing the Moscow New Year boundary when edited.

    :param text: Synthetic contents.
    :param second: Second within the first minute of the new year or None for a creation.
    :returns: Serializable message with native creation and modification timestamps.
    """
    created = datetime(2026,12,31,20,59,58,tzinfo=timezone.utc)
    edited = datetime(2026,12,31,21,0,second,tzinfo=timezone.utc) if second is not None else None
    return types.Message(id=7,peer_id=types.PeerUser(10),message=text,date=created,edit_date=edited)


def bodies(db,consumer="one"):
    """Return parsed nonempty deliveries in commit order.

    :param db: Live test connection.
    :param consumer: Destination selected for comparison.
    :returns: Stored envelopes for this destination.
    """
    return [json.loads(r[0]) for r in db.execute("SELECT body FROM deliveries WHERE consumer=? AND body<>'' ORDER BY rowid",(consumer,))]


def test_fanout_replay_and_expiry(ledger,tmp_path):
    """Keep stable observations across subscriber changes, pruning and a process restart.

    :param ledger: Current multi-account database.
    :param tmp_path: Parent used to reopen the ledger.
    """
    db = ledger
    first = time.time()-10*86400
    with patch("messenger_read_only.events.time.time",return_value=first),db:
        enqueue(db,"a","10",7,"post.created",message("first"))
        enqueue(db,"a","10",7,"post.created",message("first"))
    initial = bodies(db)
    assert len(initial)==1 and initial==bodies(db,"two")
    assert initial[0]["source_sequence"] == 1
    with db:
        db.execute("UPDATE deliveries SET done=1,settled_at=?",(first,))
    prune(db,Policy(),time.time())
    assert not bodies(db)
    with db:
        db.execute("INSERT INTO routes VALUES ('later','a','10')")
        enqueue(db,"a","10",7,"post.created",message("first"))
        enqueue(db,"a","20",7,"post.deleted")
        enqueue(db,"b","10",7,"post.deleted")
    assert bodies(db,"later")==initial
    assert db.execute("SELECT created_at>source_observed_at FROM deliveries WHERE consumer='later'").fetchone()[0]
    assert [(r["account_id"],r["source_id"],r["source_sequence"]) for r in bodies(db)]==[("a","20",1),("b","10",1)]
    with db:
        db.execute("UPDATE deliveries SET done=1,settled_at=?",(first,))
    prune(db,Policy(),time.time()+100*86400)
    assert not db.execute("SELECT 1 FROM deliveries").fetchone()
    with closing(connect(tmp_path/"state.db")) as reopened:
        migrate(reopened)
        with reopened:
            enqueue(reopened,"a","10",7,"post.deleted")
        assert bodies(reopened)[0]["source_sequence"] == 2


def test_rollback_and_unrouted(ledger):
    """Roll back both fan-out copies and the counter if a destination write fails.

    :param ledger: Multi-route database.
    """
    with ledger:
        ledger.execute("DELETE FROM routes WHERE source='20'")
        enqueue(ledger,"a","20",1,"post.deleted")
        ledger.execute("""CREATE TRIGGER fail_copy BEFORE INSERT ON deliveries WHEN NEW.consumer='two'
                          BEGIN SELECT RAISE(ABORT,'second recipient failure'); END""")
    with pytest.raises(sqlite3.IntegrityError),ledger:
        enqueue(ledger,"a","10",7,"post.created",message("first"))
    assert not ledger.execute("SELECT 1 FROM source_sequences").fetchone()
    assert not bodies(ledger)
    with ledger:
        ledger.execute("DROP TRIGGER fail_copy")
        enqueue(ledger,"a","10",7,"post.created",message("first"))
    assert bodies(ledger)[0]["source_sequence"] == 1


def test_wire_and_projection(ledger):
    """Reconcile same-second edits, stale and fresh history, repeated events and deletions.

    :param ledger: Multi-route state with one consumer requesting history.
    """
    jobs = [request_job(ledger,"one","a","10",2,str(i)) for i in range(3)]
    with ledger:
        enqueue(ledger,"a","10",7,"post.created",message("original"))
        enqueue(ledger,"a","10",7,"post.edited",message("intermediate",2))
        enqueue(ledger,"a","10",7,"post.edited",message("corrected",2))
        enqueue(ledger,"a","10",7,"post.snapshot",message("stale",2),jobs[0],"one")
        enqueue(ledger,"a","10",7,"post.snapshot",message("newer",3),jobs[1],"one")
        enqueue(ledger,"a","10",7,"post.deleted")
        enqueue(ledger,"a","10",7,"post.snapshot",message("late",4),jobs[2],"one")
    events = bodies(ledger)
    assert [e["source_sequence"] for e in events] == list(range(1,8))
    assert [e["source_sequence"] for e in bodies(ledger,"two")] == [1,2,3,6]
    for e in events:
        assert LEGACY | ADDITIONS | SENDERS <= e.keys()
        assert e["delivery_mode"] == ("backfill" if e["kind"]=="post.snapshot" else "live")
        assert e["message_created_at"] == (None if e["kind"]=="post.deleted" else "31.12.2026 23:59:58")
        assert e["message_edited_at"] == (e["payload"] or {}).get("edit_date")
        # A previous reader can ignore all additions and still reproduce the event ID.
        old = {k:e[k] for k in LEGACY}
        assert old["version"] == "0.1"
        assert old["event_id"] == key("a","10",7,old["kind"],old["job_id"],old["payload"])
    assert events[1]["message_edited_at"] == "01.01.2027 00:00:02"
    for subset,winner in [(events[:4],events[2]),(events[:5],events[4]),(events[2:],events[5])]:
        for order in permutations(subset):
            current = None
            for event in order:
                current = reconcile(current,event)
                assert reconcile(current,event) == current
            assert current == winner
    legacy_edit = {k:events[2][k] for k in LEGACY}
    assert reconcile(legacy_edit,events[3]) == legacy_edit
    assert reconcile(events[3],legacy_edit) == legacy_edit
    assert reconcile(events[0],events[1]) == events[1]
    with pytest.raises(ValueError):
        reconcile(events[5],dict(events[0],account_id="b"))


def test_definition_bundle():
    """Keep the schema, sample, topology and executable arrival scenarios synchronized."""
    schema = json.loads((CONTRACT/"event.schema.json").read_text())
    topology = json.loads((CONTRACT/"topology.json").read_text())
    sample = json.loads((CONTRACT/"example-event.json").read_text())
    cases = json.loads((CONTRACT/topology["reconciliation_examples"]).read_text())
    assert topology["version"] == (ROOT/"VERSION").read_text().strip()
    assert sample["version"] == topology["envelope_version"] == schema["properties"]["version"]["const"]
    assert set(schema["required"]) == LEGACY
    assert set(schema["dependentRequired"]) == ADDITIONS | SENDERS
    assert set(sample) == LEGACY | ADDITIONS | SENDERS
    lookup = {event["event_id"]:event for event in cases["events"]}
    for case in cases["scenarios"]:
        current = None
        for event,winner in zip(case["arrival"],case["winner_after_each"],strict=True):
            current = reconcile(current,lookup[event])
            assert current == lookup[winner]


@pytest.mark.asyncio
async def test_upgrade_retry_bytes(tmp_path):
    """Deliver a pre-migration retry unchanged beside a new sequenced callback over HTTP.

    :param tmp_path: Temporary database, v6 SQL and synthetic secret.
    """
    secret = tmp_path/"secret"
    secret.write_text("fixture")
    secret.chmod(0o600)
    for file in (ROOT/"src/messenger_read_only").glob("000[1-6].sql"):
        (tmp_path/file.name).write_bytes(file.read_bytes())
    old = json.loads((CONTRACT/"reconciliation.json").read_text())["events"][0]
    raw = json.dumps(old,indent=2)+"\n"
    seen = []

    async def accept(request):
        """Capture exact request bytes.

        :param request: Authenticated loopback callback.
        :returns: Successful acknowledgment.
        """
        seen.append(await request.read())
        return web.Response(status=204)

    app = web.Application()
    app.router.add_post("/",accept)
    async with TestServer(app) as server:
        with closing(connect(tmp_path/"upgrade.db")) as db:
            migrate(db,tmp_path)
            register(db)
            with db:
                db.execute("UPDATE consumers SET live=?,secret_path=? WHERE id='one'",(str(server.make_url("/")),str(secret)))
                db.execute("INSERT INTO deliveries(event,consumer,body,attempts,created_at) VALUES (?,'one',?,3,?)",(old["event_id"],raw,time.time()))
            migrate(db)
            with db:
                enqueue(db,"a","10",7,"post.edited",message("edit",2))
            worker = asyncio.create_task(deliver(db,"one"))
            try:
                async with asyncio.timeout(4):
                    while db.execute("SELECT count(*) FROM deliveries WHERE consumer='one' AND done=1").fetchone()[0] < 2:
                        await asyncio.sleep(0.01)
            finally:
                worker.cancel()
                await asyncio.gather(worker,return_exceptions=True)
            assert raw.encode() in seen
            assert [json.loads(body).get("source_sequence") for body in seen if body!=raw.encode()] == [1]
