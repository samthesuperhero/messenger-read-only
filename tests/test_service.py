"""Local HTTP integration coverage with synthetic identities, history and media."""

import asyncio
import hashlib
import json
import tempfile
import time
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from telethon import errors, types

from messenger_read_only.config import Policy
from messenger_read_only.db import connect, migrate
from messenger_read_only.directory import DirectoryError, set_enabled
from messenger_read_only.events import enqueue, request_job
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
            self.db.execute("INSERT INTO directory VALUES ('a','-10','sample','group','[]')")
            self.db.execute("INSERT INTO sources VALUES ('a','-10','sample')")
            for consumer in ("alice","bob"):
                self.db.execute("INSERT INTO consumers VALUES (?,?,?,?,?)",(consumer,hashlib.sha256(consumer.encode()).hexdigest(),"http://127.0.0.1/live","http://127.0.0.1/history",str(self.token_file)))
            self.db.execute("INSERT INTO routes VALUES ('alice','a','-10')")
            self.db.execute("INSERT INTO media(id,account,source,post,native,mime) VALUES ('f','a','-10',1,'photo:1','image/jpeg')")

    async def test_profile_spacing(self):
        """Serialize overlapping reads and space starts even for a different consumer."""
        with self.db:
            self.db.execute("INSERT INTO directory_state(account,checked) VALUES ('a',0)")
            self.db.execute("INSERT INTO routes VALUES ('bob','a','-10')")
        starts = []
        finished = []

        async def read(client,signed,kind):
            """Measure upstream concurrency with a synthetic slow profile.

            :param client: Registered dummy session.
            :param signed: Granted peer number.
            :param kind: Cached peer classification.
            """
            starts.append(time.monotonic())
            await asyncio.sleep(0.05)
            finished.append(time.monotonic())
            return {}

        app = application(self.db,None,clients={"a":object()})
        with patch("messenger_read_only.http.details",side_effect=read):
            async with TestClient(TestServer(app)) as client:
                results = await asyncio.gather(*(client.get("/v1/accounts/a/sources/-10",
                    headers={"Authorization":"Bearer "+name}) for name in ("alice","bob")))
                self.assertEqual([r.status for r in results],[200,200])
                self.assertGreaterEqual(starts[1]-starts[0],0.98)
                self.assertGreaterEqual(starts[1],finished[0])

    async def test_profile_cooldown(self):
        """Cover simultaneous requests, opaque denial, independent accounts, recovery and idle expiry."""
        with self.db:
            self.db.execute("INSERT INTO accounts(id,identity) VALUES ('b',2)")
            self.db.execute("INSERT INTO directory_state(account,checked) VALUES ('a',0),('b',0)")
            for account in ("a","b"):
                self.db.execute("INSERT INTO directory VALUES (?,'-11','sample','group','[]')",(account,))
                self.db.execute("INSERT INTO sources VALUES (?,'-11','sample')",(account,))
                self.db.execute("INSERT INTO routes VALUES ('bob',?,'-11')",(account,))
        sessions = {"a":object(),"b":object()}
        path = "/v1/accounts/a/sources/-10"
        other = "/v1/accounts/a/sources/-11"
        alice = {"Authorization":"Bearer alice"}
        bob = {"Authorization":"Bearer bob"}
        replies = [errors.FloodWaitError(None,capture=29),{},errors.FloodPremiumWaitError(None,capture=1),{}]
        with patch("messenger_read_only.http.details",side_effect=replies) as read, patch("messenger_read_only.profile_limits.log") as journal:
            async with TestClient(TestServer(application(self.db,None,clients=sessions))) as client:
                responses = await asyncio.gather(client.get(path,headers=alice),client.get(other,headers=bob))
                for response in responses:
                    self.assertEqual(response.status,503)
                    self.assertEqual(response.headers["Retry-After"],"29")
                    self.assertEqual((await response.json())["error"]["code"],"source_temporarily_unavailable")
                denied = await client.get(path,headers=bob)
                self.assertEqual(denied.status,404)
                self.assertNotIn("Retry-After",denied.headers)
                self.assertEqual(read.await_count,1)
                self.assertEqual((await client.get("/v1/accounts/b/sources/-11",headers=bob)).status,200)
            # Simulate elapsed downtime without waiting out the original 29 seconds.
            with self.db:
                self.assertEqual(self.db.execute("SELECT account FROM profile_cooldowns").fetchone()[0],"a")
                self.db.execute("UPDATE profile_cooldowns SET expires=?",(time.time()+0.4,))
            async with TestClient(TestServer(application(self.db,None,clients=sessions))) as client:
                self.assertEqual((await client.get(path,headers=alice)).headers["Retry-After"],"1")
                self.assertEqual(read.await_count,2)
                await asyncio.sleep(0.5)
                self.assertIsNone(self.db.execute("SELECT * FROM profile_cooldowns").fetchone())
                self.assertEqual((await client.get(path,headers=alice)).headers["Retry-After"],"1")
                await asyncio.sleep(1.1)
                self.assertEqual((await client.get(path,headers=alice)).status,200)
                self.assertEqual([call.args[1] for call in journal.call_args_list],
                    ["profile_cooldown_started","profile_cooldown_restored","profile_cooldown_expired",
                     "profile_cooldown_started","profile_cooldown_expired"])

    async def test_missing_key_http(self):
        """F10. Map temporary key loss to the contracted JSON responses for authorized requests only."""
        with self.db:
            self.db.execute("INSERT INTO directory_state(account,checked) VALUES ('a',unixepoch())")
        self.cache.fetch = AsyncMock(side_effect=errors.AuthKeyNotFound())
        app = application(self.db,self.cache,clients={"a":object()})
        with patch("messenger_read_only.http.details",side_effect=errors.AuthKeyNotFound()) as details:
            async with TestClient(TestServer(app)) as client:
                for path,code in (("/v1/accounts/a/sources/-10","source_temporarily_unavailable"),
                                  ("/v1/attachments/photo:1","attachment_temporarily_unavailable")):
                    with self.subTest(path=path):
                        denied = await client.get(path,headers={"Authorization":"Bearer bob"})
                        self.assertEqual(denied.status,404)
                        result = await client.get(path,headers={"Authorization":"Bearer alice"})
                        self.assertEqual(result.status,503)
                        self.assertEqual(await result.json(),{"error":{"code":code,"message":code.replace("_"," ")}})
        details.assert_awaited_once()
        self.cache.fetch.assert_awaited_once()
        self.assertFalse(list(self.cache.root.iterdir()))

    async def test_missing_key_copy_fallback(self):
        """F10. Skip a failing copy and an ungranted copy before serving another granted source."""
        with self.db:
            self.db.execute("INSERT INTO accounts(id,identity) VALUES ('b',2),('c',3)")
            self.db.execute("INSERT INTO sources VALUES ('b','-10','second'),('c','-10','third')")
            self.db.execute("INSERT INTO routes VALUES ('alice','c','-10')")
            self.db.execute("INSERT INTO media(id,account,source,post,native,mime,access) VALUES ('g','b','-10',1,'photo:1','image/jpeg',1),('h','c','-10',1,'photo:1','image/jpeg',2)")
        original = self.cache.fetch
        seen = []

        async def fetch(row,writer):
            """Fail the preferred account and allow the older authorized copy to complete.

            :param row: One authorized media row.
            :param writer: Temporary cache output owned by MediaCache.
            """
            seen.append(row["account"])
            if row["account"]=="c":
                raise errors.AuthKeyNotFound()
            await original(row,writer)

        self.cache.fetch = fetch
        result = await self.client.get("/v1/attachments/photo:1",headers={"Authorization":"Bearer alice"})
        self.assertEqual(result.status,200)
        self.assertEqual(await result.read(),b"example")
        self.assertEqual(seen,["c","a"])

    async def test_source_switch(self):
        """Hide paused pairs, retain grants and data, reject ambiguous labels and resume work."""
        db = self.db
        headers = {"Authorization":"Bearer alice"}
        with db:
            db.execute("INSERT INTO sources VALUES ('a','42','sample')")
            db.execute("INSERT INTO sources VALUES ('a','43','42')")
            db.execute("INSERT INTO accounts(id,identity) VALUES ('b',2)")
            db.execute("INSERT INTO sources VALUES ('b','-10','sample')")
            db.execute("INSERT INTO routes VALUES ('alice','b','-10')")
            enqueue(db,"a","-10",1,"post.deleted")
        with self.assertRaises(DirectoryError):
            set_enabled(db,"a","sample",False)
        self.assertEqual(set_enabled(db,"a","42",False,True),"43")
        job = request_job(db,"alice","a","-10",1,"initial")
        monitor = Monitor(None,db)
        monitor.clients["a"] = object()
        self.assertTrue(monitor.member("a","-10"))
        set_enabled(db,"a","-10",False)
        self.assertFalse(monitor.member("a","-10"))
        await monitor.scan(db.execute("SELECT * FROM jobs").fetchone())
        self.assertEqual(tuple(db.execute("SELECT scanned,failure FROM jobs").fetchone()),(0,None))
        with self.assertRaises(KeyError):
            request_job(db,"alice","a","-10",1,"other")
        with db:
            enqueue(db,"a","-10",2,"post.deleted")
        self.assertEqual([r[0] for r in db.execute("SELECT post FROM posts")],[1])
        self.assertEqual((await self.client.get("/v1/sources")).status,401)
        result = await self.client.get("/v1/sources",headers=headers)
        self.assertEqual(await result.json(),{"sources":[{"account_id":"b","source_id":"-10"}]})
        other = await self.client.get("/v1/sources",headers={"Authorization":"Bearer bob"})
        self.assertEqual(await other.json(),{"sources":[]})
        for path in ("/v1/attachments/f","/v1/accounts/a/sources/-10"):
            self.assertEqual((await self.client.get(path,headers=headers)).status,404)
        self.assertEqual(db.execute("SELECT count(*) FROM deliveries").fetchone()[0],1)
        set_enabled(db,"a","-10",True)
        self.assertTrue(monitor.member("a","-10"))
        self.assertEqual(request_job(db,"alice","a","-10",1,"initial"),job)
        self.assertEqual(len((await (await self.client.get("/v1/sources",headers=headers)).json())["sources"]),2)
        self.assertEqual((await self.client.get("/v1/attachments/f",headers=headers)).status,200)

    async def test_shared_download_id(self):
        """Deduplicate live and snapshot objects across accounts without mixing types or bypassing grants."""
        number = 9007199254741993
        msg = types.Message(id=5,peer_id=types.PeerChat(10),message="file",date=datetime.now(timezone.utc))
        with self.db:
            self.db.execute("INSERT INTO accounts(id,identity) VALUES ('b',2)")
            self.db.execute("INSERT INTO directory VALUES ('b','-10','sample','group','[]')")
            self.db.execute("INSERT INTO sources VALUES ('b','-10','sample')")
            self.db.execute("INSERT INTO routes VALUES ('alice','b','-10')")
            for account,post in (("a",5),("b",6)):
                msg.id = post
                msg.media = types.MessageMediaPhoto(photo=types.Photo(number,post,b"ref",msg.date,[types.PhotoSize("x",4,4,7)],1))
                enqueue(self.db,account,"-10",post,"post.created",msg)
            msg.media = types.MessageMediaDocument(document=types.Document(number,42,b"ref",msg.date,"audio/ogg",7,1,[]))
            enqueue(self.db,"b","-10",6,"post.edited",msg)
        job = request_job(self.db,"alice","b","-10",2,"snapshot")
        with self.db:
            enqueue(self.db,"b","-10",6,"post.snapshot",msg,job,"alice")
        descriptors = [json.loads(r[0])["attachments"][0] for r in self.db.execute("SELECT body FROM deliveries ORDER BY rowid")]
        self.assertEqual([d["id"] for d in descriptors],[f"Photo:{number}"]*2+[f"Document:{number}"]*2)
        for item in descriptors:
            self.assertEqual(item["download_path"],"/v1/attachments/"+item["id"])
        attempts = []

        async def fetch(row,writer):
            """Record authorized account attempts and simulate a replaced photo on the newest post.

            :param row: Scoped media record selected by the HTTP handler.
            :param writer: Temporary cache stream for the selected object.
            """
            attempts.append(row["account"])
            if row["account"]=="b" and row["native"].startswith("Photo:"):
                raise FileNotFoundError
            writer.write(row["native"].encode())

        self.cache.fetch = fetch
        alice = {"Authorization":"Bearer alice"}
        url = descriptors[0]["download_path"]
        self.assertEqual(await (await self.client.get(url,headers=alice)).text(),f"Photo:{number}")
        self.assertEqual(attempts,["b","a"])
        self.assertEqual((await self.client.get(url,headers={"Authorization":"Bearer bob"})).status,404)
        self.assertEqual(await (await self.client.get(descriptors[-1]["download_path"],headers=alice)).text(),f"Document:{number}")
        with self.db:
            self.db.execute("DELETE FROM routes WHERE account='a'")
        self.assertEqual((await self.client.get(url,headers=alice)).status,410)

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
        data = {"account_id":"a","source_id":"-10","depth_days":2}
        res = await self.client.post("/v1/backfills",headers=headers,json=data)
        self.assertEqual(res.status,202)
        job = (await res.json())["job_id"]
        again = await self.client.post("/v1/backfills",headers=headers,json=data)
        self.assertEqual((await again.json())["job_id"],job)
        conflict = await self.client.post("/v1/backfills",headers=headers,json={**data,"depth_days":3})
        self.assertEqual(conflict.status,409)
        self.assertEqual((await self.client.get("/v1/backfills/"+job,headers={"Authorization":"Bearer bob"})).status,404)
        msg = types.Message(id=3,peer_id=types.PeerChat(10),message="fixture",date=datetime.fromtimestamp(time.time()-60,timezone.utc))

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
            enqueue(self.db,"a","-10",3,"post.created",msg)
            enqueue(self.db,"a","-10",3,"post.edited",msg)
            enqueue(self.db,"a","-10",3,"post.deleted")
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
            set_enabled(self.db,"a","sample",False)
            task = asyncio.create_task(deliver(self.db,"alice"))
            try:
                await asyncio.sleep(0.1)
                self.assertFalse(received)
                set_enabled(self.db,"a","sample",True)
                async with asyncio.timeout(5):
                    while self.db.execute("SELECT count(*) FROM deliveries WHERE done=0").fetchone()[0]:
                        await asyncio.sleep(0.01)
            finally:
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)
        self.assertCountEqual([(path,body["kind"]) for path,body in received],
                              [("/history","post.snapshot"),("/live","post.created"),("/live","post.edited"),("/live","post.deleted")])
        self.assertEqual(next(body for path,body in received if path=="/history")["payload"]["message"],"fixture")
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

    async def test_overtaken_delivery(self) -> None:
        """Let live edits, deletion and an older snapshot overtake a rejected creation."""
        received = []

        async def accept(request):
            """Reject the first callback and track retry IDs across both endpoints.

            :param request: Local consumer request carrying one envelope.
            :returns: Temporary failure once, then acknowledgments.
            """
            received.append((request.path,await request.json()))
            return web.Response(status=503 if len(received)==1 else 204)

        sink = web.Application()
        sink.router.add_post("/{route}",accept)
        async with TestServer(sink) as server:
            job = request_job(self.db,"alice","a","-10",1,"overlap")
            original = types.Message(id=5,peer_id=types.PeerChat(10),message="original",date=datetime.now(timezone.utc))
            edited = types.Message(id=5,peer_id=types.PeerChat(10),message="edited",date=original.date)
            with self.db:
                self.db.execute("UPDATE consumers SET live=?,history=? WHERE id='alice'",(str(server.make_url("/live")),str(server.make_url("/history"))))
                enqueue(self.db,"a","-10",5,"post.created",original)
                enqueue(self.db,"a","-10",5,"post.edited",edited)
                enqueue(self.db,"a","-10",5,"post.deleted")
                enqueue(self.db,"a","-10",5,"post.snapshot",original,job,"alice")
            worker = asyncio.create_task(deliver(self.db,"alice",Policy(callbacks_per_consumer=1)))
            try:
                async with asyncio.timeout(6):
                    while self.db.execute("SELECT count(*) FROM deliveries WHERE done=0").fetchone()[0]:
                        await asyncio.sleep(0.01)
            finally:
                worker.cancel()
                await asyncio.gather(worker,return_exceptions=True)
        self.assertEqual([body["kind"] for _,body in received],["post.created","post.edited","post.deleted","post.snapshot","post.created"])
        self.assertEqual(received[0],received[-1])
        self.assertEqual([body["source_sequence"] for _,body in received],[1,2,3,4,1])
        self.assertEqual([body["delivery_mode"] for _,body in received],["live","live","live","backfill","live"])
        self.assertIsNone(received[2][1]["message_created_at"])
        self.assertIsNone(received[2][1]["message_edited_at"])
        self.assertEqual(received[1][1]["payload"]["message"],"edited")
        self.assertIsNone(received[2][1]["payload"])
        self.assertEqual(received[3][0],"/history")
        self.assertEqual(received[3][1]["job_id"],job)
        self.assertEqual(received[3][1]["payload"]["message"],"original")
        self.assertEqual(len({body["event_id"] for _,body in received}),4)

    async def test_retention_preserves_undelivered(self) -> None:
        """Expire attachment bytes while preserving pending live and historical references."""
        job = request_job(self.db,"alice","a","-10",1,"retention")
        message = types.Message(id=5,peer_id=types.PeerChat(10),message="media",date=datetime.now(timezone.utc))
        message.media = types.MessageMediaPhoto(photo=types.Photo(7,123,b"ref",message.date,[types.PhotoSize("x",4,4,7)],1))
        with self.db:
            enqueue(self.db,"a","-10",5,"post.created",message)
            enqueue(self.db,"a","-10",5,"post.snapshot",message,job,"alice")
        row = self.db.execute("SELECT * FROM media WHERE post=5").fetchone()
        async with self.cache.open(row) as reader:
            self.assertEqual(reader.read(),b"example")
        pending = list(self.db.execute("SELECT event,body FROM deliveries WHERE done=0 ORDER BY event"))
        self.assertEqual(len(pending),2)
        self.cache.sweep(time.time()+365*86400)
        self.assertFalse(list(self.cache.root.iterdir()))
        self.assertEqual(list(self.db.execute("SELECT event,body FROM deliveries WHERE done=0 ORDER BY event")),pending)
        for delivery in pending:
            self.assertEqual(json.loads(delivery["body"])["attachments"][0]["id"],row["native"])
        async with self.cache.open(row) as reader:
            self.assertEqual(reader.read(),b"example")
        self.assertEqual(self.fetch_count,2)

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
                enqueue(self.db,"a","-10",42,"post.deleted")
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


