"""Phase B retention, CLI intervention, quota and concurrent callback regressions."""

import asyncio
import hashlib
import json
import time
from contextlib import closing
from unittest.mock import patch

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from telethon import types

from messenger_read_only.cli import main, report
from messenger_read_only.config import Policy, Settings
from messenger_read_only.db import connect, migrate
from messenger_read_only.events import enqueue, job_status, request_job
from messenger_read_only.http import application, deliver
from messenger_read_only.locks import exclusive
from messenger_read_only.maintenance import failures, prune
from messenger_read_only.monitor import Monitor


@pytest.fixture
def site(tmp_path):
    """Provide two independent consumers and the matching operator configuration.

    :param tmp_path: Private test directory.
    :yields: Database, configuration file and synthetic credential.
    """
    config = tmp_path/"app.ini"
    state = tmp_path/"state"
    state.mkdir()
    config.write_text(f"[storage]\nstate={state}\ncache={tmp_path/'cache'}\n[account]\napi_hash_file={tmp_path/'application.secret'}\n[limits]\njobs_per_consumer=1\n")
    secret = tmp_path/"token"
    secret.write_text("private-key")
    secret.chmod(0o600)
    with closing(connect(state/"state.sqlite3")) as db:
        migrate(db)
        with db:
            db.execute("INSERT INTO accounts(id,identity) VALUES ('a',1)")
            db.execute("INSERT INTO sources VALUES ('a','10','sample')")
            for consumer in ("c","d"):
                db.execute("INSERT INTO consumers VALUES (?,?,?,?,?)",(consumer,hashlib.sha256(consumer.encode()).hexdigest(),"live","history",str(secret)))
                db.execute("INSERT INTO routes VALUES (?,'a','10')",(consumer,))
        yield db,config,secret


def operator(config,*args):
    """Run the actual CLI and return its exit code.

    :param config: INI file for this fixture.
    :param args: Command and operands supplied to the public parser.
    """
    with patch("sys.argv",["messenger-read-only","--config",str(config),*args]):
        return main()


def snapshot(db,token):
    """Enqueue a scanned historical job for one destination.

    :param db: Migrated ledger.
    :param token: Consumer-scoped key.
    :returns: Job and event IDs.
    """
    job = request_job(db,"c","a","10",1,token)
    with db:
        enqueue(db,"a","10",7,"post.snapshot",types.Message(id=7,peer_id=types.PeerUser(10),message="sample"),job,"c")
        db.execute("UPDATE jobs SET scanned=1 WHERE id=?",(job,))
    return job,db.execute("SELECT event FROM deliveries WHERE job=?",(job,)).fetchone()[0]


def test_retention_and_dedup(site):
    """Preserve pending bodies, media and job counts while expiring old data in stages.

    :param site: Local database and settings.
    """
    db,config,_ = site
    policy = Settings(config).policy
    job,event = snapshot(db,"old")
    blocked,other = snapshot(db,"pending")
    now = time.time()
    with db:
        enqueue(db,"a","10",8,"post.deleted")
        db.execute("INSERT INTO media(id,account,source,post,native) VALUES ('m','a','10',7,'x')")
        db.execute("UPDATE deliveries SET done=1,settled_at=? WHERE event=? OR (consumer='c' AND job IS NULL)",(now,event))
        db.execute("UPDATE deliveries SET blocked=1,attempts=2,last_error='http_422' WHERE event=?",(other,))
    pending = [tuple(row) for row in db.execute("SELECT event,consumer,body FROM deliveries WHERE done=0 ORDER BY event")]
    day = 86400
    assert prune(db,policy,now+7*day) == 0
    assert prune(db,policy,now+7*day+1) == 2
    assert db.execute("SELECT body FROM deliveries WHERE event=?",(event,)).fetchone()[0] == ""
    assert job_status(db,"c",job) == dict(job_id=job,state="completed",delivered_count=1)
    assert job_status(db,"c",blocked)["state"] == "blocked"
    assert request_job(db,"c","a","10",1,"old") == job
    prune(db,policy,now+31*day)
    with pytest.raises(KeyError):
        job_status(db,"c",job)
    with db:
        enqueue(db,"a","10",8,"post.deleted")
    assert db.execute("SELECT count(*) FROM deliveries WHERE done=1").fetchone()[0] == 2
    prune(db,policy,now+91*day)
    assert prune(db,policy,now+91*day) == 0
    assert [tuple(row) for row in db.execute("SELECT event,consumer,body FROM deliveries ORDER BY event")] == pending
    assert db.execute("SELECT count(*) FROM posts").fetchone()[0] == 2
    assert db.execute("SELECT count(*) FROM media").fetchone()[0] == 1
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    with db:
        enqueue(db,"a","10",8,"post.deleted")
    assert db.execute("SELECT count(*) FROM deliveries").fetchone()[0] == 3


def test_operator_control(site,capsys):
    """Enforce exact scope, confirmation and exclusion, with payload-free reporting.

    :param site: Operator configuration and private ledger.
    :param capsys: Captured output of the real CLI.
    """
    db,config,_ = site
    job,event = snapshot(db,"blocked")
    with db:
        db.execute("UPDATE deliveries SET blocked=1,attempts=3,attempted_at=?,due=?,last_error='http_404',body='sensitive'",(time.time(),time.time()+600))
    assert operator(config,"delivery-list","c") == 0
    listing = capsys.readouterr().out
    assert "sensitive" not in listing and "private-key" not in listing
    assert json.loads(listing)[0]["event_id"] == event
    assert failures(db,"c",event) == []
    assert operator(config,"status") == 0
    status = json.loads(capsys.readouterr().out)
    assert status["blocked_deliveries"] == 1
    assert status["storage"]["pending_payload_bytes"] == len("sensitive")
    assert status["storage"]["free_bytes"] > 0 and status["storage"]["database_bytes"] > 0
    assert status["storage"]["oldest_pending"]
    assert operator(config,"delivery-retry","d",event) == 1
    assert operator(config,"delivery-retry","c",event) == 0
    assert db.execute("SELECT due FROM deliveries").fetchone()[0] == 0
    with pytest.raises(SystemExit):
        operator(config,"delivery-abandon","c",event)
    with exclusive(Settings(config).state/"service.lock"):
        assert operator(config,"delivery-abandon","c",event,"--confirm") == 1
    assert operator(config,"delivery-abandon","d",event,"--confirm") == 1
    assert operator(config,"delivery-abandon","c",event,"--confirm") == 0
    assert job_status(db,"c",job) == dict(job_id=job,state="failed",error="delivery_abandoned",delivered_count=0)
    assert operator(config,"delivery-retry","c",event) == 1
    assert report(db)["pending_deliveries"] == 0 and report(db)["abandoned_deliveries"] == 1
    assert db.execute("SELECT body FROM deliveries").fetchone()[0] == ""


@pytest.mark.asyncio
async def test_quota(site):
    """Use the same limit in HTTP and CLI and preserve safe retries at capacity.

    :param site: Isolated ledger with job capacity one per consumer.
    """
    db,config,_ = site
    async with TestClient(TestServer(application(db,None,Settings(config).policy))) as client:
        async def submit(key,consumer="c",depth=1):
            """Request a scan with an explicit idempotency key.

            :param key: Idempotency token.
            :param consumer: Registered local client.
            :param depth: History window in days.
            :returns: HTTP response.
            """
            return await client.post("/v1/backfills",headers={"Authorization":"Bearer "+consumer,"Idempotency-Key":key},
                                     json=dict(account_id="a",source_id="10",depth_days=depth))

        job = (await (await submit("first")).json())["job_id"]
        assert (await (await submit("first")).json())["job_id"] == job
        assert (await submit("first",depth=2)).status == 409
        denied = await submit("second")
        assert denied.status == 429 and (await denied.json())["error"]["code"] == "pending_job_limit"
        assert (await submit("first","d")).status == 202
        assert operator(config,"backfill","c","a","10","1","--key","second") == 1
        with db:
            db.execute("UPDATE jobs SET scanned=1 WHERE id=?",(job,))
        assert operator(config,"backfill","c","a","10","1","--key","second") == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("code,threshold",[(422,5),(503,1),(401,5)])
async def test_blocked_recovery(site,code,threshold):
    """Persist blocked state through worker restart and replay identical bytes on retry.

    :param site: Local ledger.
    :param code: Initial callback failure.
    :param threshold: Attempt count needed for transient failures to become blocked.
    """
    db,config,_ = site
    job,event = snapshot(db,"retry")
    seen = []

    async def sink(request):
        """Reject the first callback with an explicit delay and acknowledge the second.

        :param request: Actual loopback HTTP request.
        :returns: Controlled HTTP result.
        """
        seen.append(await request.read())
        return web.Response(status=code if len(seen)==1 else 204,headers={"Retry-After":"600"})

    app = web.Application()
    app.router.add_post("/history",sink)
    async with TestServer(app) as server:
        with db:
            db.execute("UPDATE consumers SET history=? WHERE id='c'",(str(server.make_url("/history")),))
        for expected in (1,2):
            worker = asyncio.create_task(deliver(db,"c",Policy(block_after=threshold,retry_max_seconds=10)))
            try:
                async with asyncio.timeout(3):
                    while db.execute("SELECT attempts FROM deliveries").fetchone()[0] < expected:
                        await asyncio.sleep(0.01)
            finally:
                worker.cancel()
                await asyncio.gather(worker,return_exceptions=True)
            if expected == 1:
                assert job_status(db,"c",job)["state"] == "blocked"
                assert db.execute("SELECT due FROM deliveries").fetchone()[0] > time.time()+590
                assert failures(db,"c")[0]["last_attempt"]
                assert operator(config,"delivery-retry","c",event) == 0
    assert seen[0] == seen[1] and len(seen) == 2
    assert job_status(db,"c",job)["state"] == "completed"
    assert not failures(db,"c") and not report(db)["blocked_deliveries"]


@pytest.mark.asyncio
async def test_automatic_unblock(site):
    """Recover from a rejected callback without manual intervention or premature cleanup.

    :param site: Private application database with two destinations.
    """
    db,_,_ = site
    job,event = snapshot(db,"auto")
    received = []

    async def sink(request):
        """Reject a schema once, then simulate a repaired consumer.

        :param request: Actual HTTP callback.
        :returns: Client error followed by successful acknowledgment.
        """
        received.append((await request.json())["event_id"])
        return web.Response(status=400 if len(received)==1 else 204)

    app = web.Application()
    app.router.add_post("/",sink)
    async with TestServer(app) as server:
        with db:
            db.execute("UPDATE consumers SET history=? WHERE id='c'",(str(server.make_url("/")),))
        task = asyncio.create_task(deliver(db,"c"))
        try:
            async with asyncio.timeout(5):
                while job_status(db,"c",job)["state"] != "blocked":
                    await asyncio.sleep(0.01)
                assert prune(db,Policy(),time.time()+365*86400)==0
                while job_status(db,"c",job)["state"] != "completed":
                    await asyncio.sleep(0.01)
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
    assert received == [event,event]
    assert job_status(db,"c",job)["delivered_count"] == 1


def test_ack_before_scan_end(site):
    """Preserve counts and keys when a long scan outlives both retention periods.

    :param site: Migrated ledger and configuration.
    """
    db,_,_ = site
    job = request_job(db,"c","a","10",1,"ongoing")
    with db:
        enqueue(db,"a","10",1,"post.snapshot",types.Message(id=1,peer_id=types.PeerUser(10),message="sample"),job,"c")
        db.execute("UPDATE deliveries SET done=1,settled_at=?",(time.time()-180*86400,))
    prune(db,Policy(),time.time())
    assert job_status(db,"c",job) == dict(job_id=job,state="running",delivered_count=1)
    assert db.execute("SELECT finished_at FROM jobs").fetchone()[0] is None
    with db:
        db.execute("UPDATE jobs SET scanned=1 WHERE id=?",(job,))
    finished = db.execute("SELECT finished_at FROM jobs").fetchone()[0]
    assert finished and prune(db,Policy(),finished+30*86400)==0
    assert job_status(db,"c",job)["delivered_count"] == 1
    prune(db,Policy(),finished+30*86400+1)
    assert not db.execute("SELECT 1 FROM jobs").fetchone()
    assert not db.execute("SELECT 1 FROM deliveries").fetchone()


@pytest.mark.asyncio
async def test_callbacks_parallel(site):
    """Keep four requests active without dispatching any event twice.

    :param site: Local SQLite state.
    """
    db,_,_ = site
    seen = []
    release = asyncio.Event()

    async def sink(request):
        """Hold concurrent callbacks at the server until the limit is measured.

        :param request: Loopback callback.
        :returns: Successful response after release.
        """
        seen.append((await request.json())["event_id"])
        await release.wait()
        return web.Response(status=204)

    app = web.Application()
    app.router.add_post("/",sink)
    async with TestServer(app) as server:
        with db:
            db.execute("UPDATE consumers SET live=? WHERE id='c'",(str(server.make_url("/")),))
            for i in range(10):
                enqueue(db,"a","10",i,"post.deleted")
        task = asyncio.create_task(deliver(db,"c"))
        try:
            async with asyncio.timeout(5):
                while len(seen)<4:
                    await asyncio.sleep(0.01)
                await asyncio.sleep(0.05)
                assert len(seen) == 4
                release.set()
                while db.execute("SELECT count(*) FROM deliveries WHERE consumer='c' AND done=0").fetchone()[0]:
                    await asyncio.sleep(0.01)
        finally:
            release.set()
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
    assert len(seen) == len(set(seen)) == 10


@pytest.mark.asyncio
async def test_page_parallelism(site):
    """Exercise configurable per-account page slots without double-consuming jobs.

    :param site: Local job ledger.
    """
    db,config,_ = site
    cfg = Settings(config)
    cfg.policy = Policy(scans_per_account=2)
    monitor = Monitor(cfg,db)
    for key in ("a","b","c"):
        request_job(db,"c","a","10",1,key)
    started = []
    release = asyncio.Event()

    async def page(job):
        """Hold each selected page to measure active concurrency.

        :param job: Durable job selected by the scheduler.
        """
        started.append(job["id"])
        await release.wait()
        with db:
            db.execute("UPDATE jobs SET scanned=1 WHERE id=?",(job["id"],))

    monitor.scan = page
    worker = asyncio.create_task(monitor.scan_account("a"))
    try:
        async with asyncio.timeout(2):
            while len(started)<2:
                await asyncio.sleep(0)
            assert len(started)==2
            release.set()
            while len(started)<3:
                await asyncio.sleep(0)
    finally:
        worker.cancel()
        await asyncio.gather(worker,return_exceptions=True)
    assert len(set(started))==3


@pytest.mark.parametrize("bad",["[limits]\nupdates_per_account=0","[delivery]\nblock_after=-1","[retention]\npayload_days=91"])
def test_invalid_policy(site,bad):
    """Reject invalid limits before activating any component.

    :param site: Disposable configuration path.
    :param bad: Invalid section and option values.
    """
    _,config,_ = site
    config.write_text(bad)
    with pytest.raises(ValueError,match="operating limit|deduplication"):
        Settings(config)
