"""Exercise durable cursor recovery and isolate malformed operator input from healthy jobs."""

import asyncio
import struct
import time
from contextlib import closing
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from telethon import errors, types

from messenger_read_only.cli import parser
from messenger_read_only.db import connect, migrate
from messenger_read_only.events import job_status, request_job
from messenger_read_only.monitor import Monitor


def register(db,source):
    """Seed an authorized legacy source even when current CLI validation would refuse it.

    :param db: Migrated test database.
    :param source: Stored decimal operator input.
    :returns: New backfill job ID.
    """
    with db:
        db.execute("INSERT OR IGNORE INTO accounts(id,identity) VALUES ('a',42)")
        db.execute("INSERT OR IGNORE INTO consumers VALUES ('c','hash','live','history','secret')")
        db.execute("INSERT INTO sources VALUES ('a',?,'name')",(source,))
        if source.startswith("-"):
            db.execute("INSERT INTO directory VALUES ('a',?,'name','group','[]')",(source,))
        db.execute("INSERT INTO routes VALUES ('c','a',?)",(source,))
    return request_job(db,"c","a",source,2,source)


@pytest.mark.asyncio
async def test_missing_key_preserves_history(tmp_path):
    """F06. Keep the history task and unfinished page alive after a transport key failure.

    :param tmp_path: Private SQLite directory.
    """
    attempted = asyncio.Event()

    def interrupted(*args,**kwargs):
        """Simulate a connection losing its key before the first page arrives.

        :param args: Native history peer.
        :param kwargs: Window and page bounds.
        :raises errors.AuthKeyNotFound: The transport cannot open the page.
        """
        attempted.set()
        raise errors.AuthKeyNotFound()

    with closing(connect(tmp_path/"history.db")) as db:
        migrate(db)
        job = register(db,"-10")
        monitor = Monitor(None,db)
        monitor.clients["a"] = SimpleNamespace(iter_messages=interrupted)
        task = asyncio.create_task(monitor.scan_account("a"))
        try:
            await asyncio.wait_for(attempted.wait(),2)
            await asyncio.sleep(0)
            assert not task.done()
            assert tuple(db.execute("SELECT scanned,failure,cursor FROM jobs WHERE id=?",(job,)).fetchone())==(0,None,0)
        finally:
            task.cancel()
            result, = await asyncio.gather(task,return_exceptions=True)
            assert isinstance(result,asyncio.CancelledError)


@pytest.mark.parametrize("bad",["0","-0","1_000","001","１２３",str(2**63),str(-(2**63)-1)])
def test_source_validation(bad):
    """Reject unsafe CLI input before a row or job can be created.

    :param bad: Malformed or out-of-range source ID.
    """
    with pytest.raises(SystemExit) as failure:
        parser().parse_args(["source-add","a",bad,"bad"])
    assert failure.value.code == 2
    assert parser().parse_args(["source-add","a","-1000000000007","ok"]).source == -1000000000007


@pytest.mark.asyncio
async def test_bad_legacy_jobs(tmp_path):
    """Keep scanning healthy jobs after both validation and serialization failures.

    :param tmp_path: Disposable SQLite state.
    """
    async def history(source,**kwargs):
        """Simulate an entity lookup which cannot encode the ID.

        :param source: Signed native source.
        :param kwargs: Pagination arguments.
        :yields: No results for the healthy empty source.
        """
        if source == -10:
            raise struct.error("fixture")
        if source == -11:
            raise OverflowError("fixture")
        assert source == -12
        for item in ():
            yield item

    with closing(connect(tmp_path/"state.db")) as db:
        migrate(db)
        jobs = [register(db,s) for s in (str(2**84),"-10","-11","-12")]
        monitor = Monitor(None,db)
        monitor.clients["a"] = SimpleNamespace(iter_messages=history)
        task = asyncio.create_task(monitor.history())
        try:
            async with asyncio.timeout(2):
                while job_status(db,"c",jobs[-1])["state"] != "completed":
                    await asyncio.sleep(0)
            assert not task.done()
            assert all(job_status(db,"c",job)["error"]=="invalid_source" for job in jobs[:-1])
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("stop,total",[(19,83),(64,64),(64,128),(64,65)])
async def test_page_resume(tmp_path,stop,total):
    """Reopen the database mid-page or on a full page and verify exact snapshots and offsets.

    :param tmp_path: Private database parent.
    :param stop: Count of messages committed before interruption.
    :param total: Available records in the frozen interval.
    """
    path = tmp_path/"ledger.db"
    offsets = []
    instant = datetime.fromtimestamp(time.time()-60,timezone.utc)

    async def history(source,offset_id,offset_date,limit):
        """Honor exclusive offsets and raise after the requested partial first page.

        :param source: Native peer ID.
        :param offset_id: Last persisted post, zero for a new scan.
        :param offset_date: Initial inclusive search bound only on a new scan.
        :param limit: Maximum page length.
        :yields: Synthetic descending messages.
        """
        assert source == -10 and limit == 64
        assert (offset_date is None) == bool(offset_id)
        offsets.append(offset_id)
        first = offset_id-1 if offset_id else total
        for index in range(min(first,limit)):
            if not offset_id and index == stop:
                raise ConnectionError("interrupted")
            yield types.Message(id=first-index,peer_id=types.PeerChat(10),date=instant,message="post")

    with closing(connect(path)) as db:
        migrate(db)
        register(db,"-10")
        monitor = Monitor(None,db)
        monitor.clients["a"] = SimpleNamespace(iter_messages=history)
        page = monitor.scan(db.execute("SELECT * FROM jobs").fetchone())
        if stop < 64:
            with pytest.raises(ConnectionError):
                await page
        else:
            await page
        assert tuple(db.execute("SELECT cursor,scanned FROM jobs").fetchone()) == (total-stop+1,0)
        assert db.execute("SELECT last_sequence FROM source_sequences").fetchone()[0] == stop
    with closing(connect(path)) as db:
        monitor = Monitor(None,db)
        monitor.clients["a"] = SimpleNamespace(iter_messages=history)
        for _ in range(3):
            job = db.execute("SELECT * FROM jobs").fetchone()
            if job["scanned"]:
                break
            await monitor.scan(job)
        assert db.execute("SELECT scanned FROM jobs").fetchone()[0]
        assert offsets[1] == total-stop+1
        assert [int(row[0]) for row in db.execute("SELECT json_extract(body,'$.post_id') FROM deliveries ORDER BY rowid")] == list(range(total,0,-1))
        assert [row[0] for row in db.execute("SELECT source_sequence FROM deliveries ORDER BY rowid")] == list(range(1,total+1))
