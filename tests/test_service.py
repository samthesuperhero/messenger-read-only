"""Local HTTP integration coverage with synthetic identities, history and media."""

import asyncio
import hashlib
import tempfile
import time
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from telethon import types

from messenger_read_only.db import connect, migrate
from messenger_read_only.events import enqueue
from messenger_read_only.http import application, deliver
from messenger_read_only.media import MediaCache
from messenger_read_only.monitor import Monitor
from messenger_read_only.upstream import PolicyDenied


class LocalServiceTests(unittest.IsolatedAsyncioTestCase):
    """Run actual loopback requests without upstream accounts or external services."""

    async def asyncSetUp(self) -> None:
        """Prepare disposable state, two independent consumers and a counted byte source."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = connect(self.root/"state.db")
        self.addCleanup(self.db.close)
        migrate(self.db)
        self.token_file = self.root/"callback.secret"
        self.token_file.write_text("callback-fixture")
        self.token_file.chmod(0o600)
        self.fetch_count = 0

        async def fetch(row, writer) -> None:
            """Force overlapping requests to wait on one upstream operation.

            :param row: Attachment record containing the exact source, post and media identity.
            :param writer: Binary temporary cache file supplied by the caller.
            """
            self.fetch_count += 1
            await asyncio.sleep(0.03)
            writer.write(b"example")

        self.cache = MediaCache(self.root/"bytes",self.db,60,fetch)
        self.client = TestClient(TestServer(application(self.db,self.cache)))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        with self.db:
            self.db.execute("INSERT INTO accounts(id,identity) VALUES ('a',1)")
            self.db.execute("INSERT INTO sources VALUES ('a','10','sample')")
            for consumer in ("alice","bob"):
                self.db.execute("INSERT INTO consumers VALUES (?,?,?,?,?)",(consumer,hashlib.sha256(consumer.encode()).hexdigest(),"http://127.0.0.1/live","http://127.0.0.1/history",str(self.token_file)))
            self.db.execute("INSERT INTO routes VALUES ('alice','a','10')")
            self.db.execute("INSERT INTO media(id,account,source,post,native,mime) VALUES ('f','a','10',1,'photo:1','image/jpeg')")

    async def test_transfer_denied(self) -> None:
        """Return a stable neutral error and discard partial bytes on a policy denial."""
        async def denied(row,writer):
            """Simulate a denied redirect after partial delivery.

            :param row: Authorized media metadata.
            :param writer: Temporary cache sink.
            """
            writer.write(b"partial")
            raise PolicyDenied("internal transport details")

        self.cache.fetch = denied
        response = await self.client.get("/v1/attachments/f",headers={"Authorization":"Bearer alice"})
        self.assertEqual(response.status,403)
        self.assertEqual(await response.json(),{"error":{"code":"attachment_transfer_denied","message":"attachment transfer denied"}})
        self.assertFalse(list(self.cache.root.iterdir()))

    async def test_download_lifecycle(self) -> None:
        """Verify authorization on cold and warm caches, concurrent fetch, eviction and refetch."""
        url = "/v1/attachments/f"
        alice = {"Authorization":"Bearer alice"}
        bob = {"Authorization":"Bearer bob"}
        self.assertEqual((await self.client.get(url,headers=bob)).status,404)
        replies = await asyncio.gather(*[self.client.get(url,headers=alice) for _ in range(2)])
        self.assertEqual([await r.read() for r in replies],[b"example"]*2)
        self.assertEqual(self.fetch_count,1)
        self.assertEqual((await self.client.get(url,headers=bob)).status,404)
        row = self.db.execute("SELECT * FROM media").fetchone()
        async with self.cache.open(row):
            self.cache.sweep(time.time()+61*86400)
            self.assertTrue((self.cache.root/"mro-media-f").is_file())
        access = self.db.execute("SELECT access FROM media").fetchone()[0]
        self.cache.sweep(access+60*86400)
        self.assertTrue((self.cache.root/"mro-media-f").is_file())
        self.cache.sweep(access+60*86400+1)
        self.assertFalse((self.cache.root/"mro-media-f").exists())
        self.assertEqual(await (await self.client.get(url,headers=alice)).read(),b"example")
        self.assertEqual(self.fetch_count,2)

    async def test_jobs_and_delivery(self) -> None:
        """Drive scoped job creation, an exact native history snapshot, callback and completion."""
        headers = {"Authorization":"Bearer alice","Idempotency-Key":"example"}
        data = {"account_id":"a","source_id":"10","depth_days":2}
        res = await self.client.post("/v1/backfills",headers=headers,json=data)
        self.assertEqual(res.status,202)
        job = (await res.json())["job_id"]
        again = await self.client.post("/v1/backfills",headers=headers,json=data)
        self.assertEqual((await again.json())["job_id"],job)
        conflict = await self.client.post("/v1/backfills",headers=headers,json={**data,"depth_days":3})
        self.assertEqual(conflict.status,409)
        self.assertEqual((await self.client.get("/v1/backfills/"+job,headers={"Authorization":"Bearer bob"})).status,404)
        msg = types.Message(id=3,peer_id=types.PeerUser(10),message="fixture",date=datetime.fromtimestamp(time.time()-60,timezone.utc))

        async def history(*args,**kwargs):
            """Yield one fixture post in newest-first native format.

            :param args: Parsed command options and operands from the public CLI.
            :param kwargs: Keyword arguments forwarded to the underlying command or supplied by the fixture caller.
            """
            yield msg

        monitor = Monitor(None,self.db)
        monitor.clients["a"] = SimpleNamespace(iter_messages=history)
        await monitor.scan(self.db.execute("SELECT * FROM jobs").fetchone())
        with self.db:
            enqueue(self.db,"a","10",3,"post.created",msg)
            enqueue(self.db,"a","10",3,"post.edited",msg)
            enqueue(self.db,"a","10",3,"post.deleted")
        received = []

        async def accept(request):
            """Receive actual JSON callback bytes and record the scoped destination.

            :param request: Incoming aiohttp request carrying the route and, for protected endpoints, validated consumer identity.
            """
            self.assertEqual(request.headers["Authorization"],"Bearer callback-fixture")
            received.append((request.path, await request.json()))
            return web.Response(status=204)

        sink = web.Application()
        sink.router.add_post("/{route}",accept)
        async with TestServer(sink) as server:
            with self.db:
                self.db.execute("UPDATE consumers SET live=?,history=? WHERE id='alice'", (str(server.make_url("/live")),str(server.make_url("/history"))))
            task = asyncio.create_task(deliver(self.db,"alice"))
            try:
                async with asyncio.timeout(5):
                    while self.db.execute("SELECT count(*) FROM deliveries WHERE done=0").fetchone()[0]:
                        await asyncio.sleep(0.01)
            finally:
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)
        self.assertEqual([path for path,_ in received],["/history","/live","/live","/live"])
        self.assertEqual(received[0][1]["payload"]["message"],"fixture")
        res = await self.client.get("/v1/backfills/"+job,headers=headers)
        self.assertEqual(await res.json(),{"job_id":job,"state":"completed","delivered_count":1})

    async def test_failed_fetch_and_restart(self) -> None:
        """A partial body is never published; orphan files and expired entries recover on startup."""
        async def unavailable(row,writer):
            """Simulate a mid-transfer transport error after partial bytes arrive.

            :param row: Attachment record containing the exact source, post and media identity.
            :param writer: Binary temporary cache file supplied by the caller.
            """
            writer.write(b"incomplete")
            raise ConnectionError("synthetic interruption")

        self.cache.fetch = unavailable
        response = await self.client.get("/v1/attachments/f",headers={"Authorization":"Bearer alice"})
        self.assertEqual(response.status,503)
        self.assertFalse(list(self.cache.root.iterdir()))
        (self.cache.root/"mro-media-abandoned.partial").touch()
        (self.cache.root/"mro-media-f").write_bytes(b"stale")
        with self.db:
            self.db.execute("UPDATE media SET access=?", (time.time()-2*86400,))
        resumed = MediaCache(self.cache.root,self.db,1,unavailable)
        resumed.sweep(time.time())
        self.assertFalse(list(self.cache.root.iterdir()))
        self.assertIsNone(self.db.execute("SELECT access FROM media").fetchone()[0])

    async def test_retry_after_restart(self) -> None:
        """An ambiguous callback remains pending across reconnect and retains its deduplication key."""
        attempts = []

        async def flaky(request):
            """Simulate a first HTTP failure followed by durable consumer acknowledgment.

            :param request: Incoming aiohttp request carrying the route and, for protected endpoints, validated consumer identity.
            """
            attempts.append((await request.json())["event_id"])
            return web.Response(status=503 if len(attempts)==1 else 204)

        sink = web.Application()
        sink.router.add_post("/live",flaky)
        async with TestServer(sink) as server:
            with self.db:
                self.db.execute("UPDATE consumers SET live=? WHERE id='alice'",(str(server.make_url("/live")),))
                enqueue(self.db,"a","10",42,"post.deleted")
            for expected in (1,2):
                with closing(connect(self.root/"state.db")) as db:
                    task = asyncio.create_task(deliver(db,"alice"))
                    try:
                        async with asyncio.timeout(5):
                            while db.execute("SELECT attempts FROM deliveries").fetchone()[0] < expected:
                                await asyncio.sleep(0.01)
                    finally:
                        task.cancel()
                        await asyncio.gather(task,return_exceptions=True)
                    row = db.execute("SELECT done,last_error FROM deliveries").fetchone()
                    self.assertEqual(tuple(row),(0,"http_503") if expected==1 else (1,None))
        self.assertEqual(attempts,[attempts[0]]*2)


