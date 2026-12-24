"""Supervise independent user sessions and checkpoint paged history scans."""

import asyncio
import math
import sqlite3
import struct
import time
from datetime import datetime, timezone

from telethon import events, errors, utils, types

from .config import Settings, source_id
from .directory import maintain, refresh
from .ingestion import Inbox, IngestionError
from .upstream import PolicyDenied, ReadClient
from .events import enqueue
from .logs import debug, log


class Monitor:
    """Own exactly one client per registered account inside the service process."""

    def __init__(self, cfg: Settings, db: sqlite3.Connection):
        """Retain validated settings and the event-loop-owned database handle.

        :param cfg: Validated configuration shared by this backend instance.
        :param db: Open SQLite connection owned by the caller; short transactions finish before network waits.
        """
        self.cfg = cfg
        self.db = db
        self.clients: dict[str, ReadClient] = {}

    async def account(self, account: str) -> None:
        """Connect and observe one provisioned account until shutdown or disconnect.

        :param account: Existing label with a private, previously authorized session.
        """
        registration = self.db.execute("SELECT identity,session_generation FROM accounts WHERE id=?", (account,)).fetchone()
        if not registration:
            raise PermissionError("unregistered account")
        path = self.cfg.session(account,registration["session_generation"])
        if not path.is_file() or not self.cfg.api_id:
            raise ValueError("missing account session or application credentials")
        client = ReadClient(self.cfg,path,registration["identity"],monitor=True)

        async def observe(event, kind: str) -> None:
            """Commit a post only when its account/source pair is actively monitored.

            :param event: Upstream event passed by the registered account client.
            :param kind: Selected consumer event name for this observation.
            """
            source = str(event.chat_id)
            if self.member(account,source):
                with self.db:
                    enqueue(self.db, account, source, event.id, kind, event.message,
                            sender=getattr(getattr(event,"original_update",None),"_mro_sender",None),owner=getattr(client,"sender_self",None))

        async def created(event) -> None:
            """Persist a new post and its matching consumer deliveries.

            :param event: Upstream event passed by the registered account client.
            """
            await observe(event,"post.created")

        async def service_post(update) -> None:
            """Capture service actions omitted from the ordinary new-message event builder.

            :param update: Native source update which can carry a service message.
            """
            message = update.message
            if isinstance(message, types.MessageService):
                source = str(utils.get_peer_id(message.peer_id))
                if self.member(account,source):
                    with self.db:
                        enqueue(self.db,account,source,message.id,"post.created",message,
                                sender=getattr(update,"_mro_sender",None),owner=getattr(client,"sender_self",None))

        async def edited(event) -> None:
            """Persist the current representation of an edited post.

            :param event: Upstream event passed by the registered account client.
            """
            await observe(event,"post.edited")

        async def deleted(event) -> None:
            """Resolve ambiguous private deletion IDs only against previously seen nonchannel posts.

            :param event: Upstream event passed by the registered account client.
            """
            with self.db:
                for post in event.deleted_ids:
                    if event.chat_id is None:
                        matches = [row[0] for row in self.db.execute("SELECT source FROM posts WHERE account=? AND post=?", (account,post)) if utils.resolve_id(int(row[0]))[1].__name__ != "PeerChannel"]
                    else:
                        matches = [row[0] for row in self.db.execute("SELECT source FROM active_sources WHERE account=? AND source=?", (account,str(event.chat_id)))]
                    if len(matches) == 1 and self.member(account,matches[0]):
                        enqueue(self.db, account, matches[0], post, "post.deleted")

        try:
            async with asyncio.timeout(45):
                await client.connect()
                await client.verify()
            # No live batch can race startup until admit_updates releases the queue.
            await refresh(self.db,account,client)
            inbox = client.inbox = Inbox(self.db,account)
            client.add_event_handler(inbox.guard(created), events.NewMessage())
            client.add_event_handler(inbox.guard(service_post), events.Raw(types=(types.UpdateNewChannelMessage,types.UpdateNewMessage)))
            client.add_event_handler(inbox.guard(edited), events.MessageEdited())
            client.add_event_handler(inbox.guard(deleted), events.MessageDeleted())
            await inbox.dispatch(client)
            client.admit_updates()
            self.clients[account] = client
            self.state(account, "online")
            workers = (asyncio.create_task(client.wait_for_disconnect()),
                        asyncio.create_task(maintain(self.db,account,client,self.cfg.directory_refresh_minutes,
                                                     client.resume_channel_recovery)))
            try:
                done,_ = await asyncio.wait(workers,return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            finally:
                for task in workers:
                    task.cancel()
                await asyncio.gather(*workers,return_exceptions=True)
            if client.unfinished_batch():
                raise IngestionError("unfinished live batch")
        finally:
            self.clients.pop(account,None)
            await client.disconnect()

    def state(self, account: str, value: str) -> None:
        """Commit a sanitized account health description for CLI status reporting.

        :param account: Local account label used to select and report an isolated session.
        :param value: Sanitized account state visible to the operator.
        """
        log("account","state",account=account,state=value)
        try:
            with self.db:
                self.db.execute("UPDATE accounts SET state=?,connected_at=CASE WHEN ?='online' THEN ? ELSE connected_at END WHERE id=?", (value,value,time.time(),account))
        except sqlite3.Error:
            log("account","state_write_failed",account=account)

    async def supervise(self, account: str) -> None:
        """Retry transport failures independently while exposing actionable session states.

        :param account: Local account label used to select and report an isolated session.
        """
        while True:
            delay = 15
            try:
                await self.account(account)
                self.state(account,"disconnected")
            except IngestionError:
                self.state(account,"ingestion_failed")
            except PolicyDenied:
                self.state(account,"policy_denied")
                delay = 300
            except errors.AuthKeyNotFound:
                # A transport-level missing key may be temporary. Keep the session intact.
                self.state(account,"auth_key_unavailable")
                delay = 30
            except (PermissionError, errors.UnauthorizedError, errors.AuthKeyDuplicatedError):
                self.state(account,"reauthorization_required")
                delay = 300
            except (errors.FloodWaitError,errors.FloodPremiumWaitError) as exc:
                delay = max(1,exc.seconds)
                self.state(account,"rate_limited")
            except (ValueError, OSError, errors.RPCError, sqlite3.Error) as exc:
                debug("account","connection_failed",account=account,reason=type(exc).__name__)
                self.state(account,"connection_or_configuration_error")
            debug("account","retry",account=account,retry_seconds=delay)
            await asyncio.sleep(delay)

    async def run(self) -> None:
        """Discover CLI registrations on each poll and own all account task lifetimes."""
        async with asyncio.TaskGroup() as group:
            workers = {}
            next_heartbeat = 0.0
            while True:
                if time.monotonic() >= next_heartbeat:
                    with self.db:
                        self.db.execute("UPDATE runtime SET heartbeat=? WHERE singleton=1",(time.time(),))
                    next_heartbeat = time.monotonic() + 10
                for (account,) in self.db.execute("SELECT id FROM accounts"):
                    if account not in workers:
                        workers[account] = group.create_task(self.supervise(account))
                await asyncio.sleep(2)

    def member(self,account: str,source: str) -> bool:
        """Check the most recent verified account snapshot before upstream reads.

        :param account: Client owner.
        :param source: Signed conversation identifier.
        :returns: Whether registration and current directory entry both exist.
        """
        return bool(self.db.execute("SELECT 1 FROM active_sources WHERE account=? AND source=?",(account,source)).fetchone())

    async def scan(self, job: sqlite3.Row) -> None:
        """Read one descending page and commit each snapshot with its restart cursor.

        :param job: Persisted job row containing source, frozen time window and restart cursor.
        """
        try:
            source = source_id(job["source"])
        except ValueError:
            with self.db:
                self.db.execute("UPDATE jobs SET failure='invalid_source' WHERE id=?", (job["id"],))
            return
        client = self.clients.get(job["account"])
        if client is None:
            return
        if not self.member(job["account"],job["source"]):
            with self.db:
                self.db.execute("UPDATE jobs SET failure='source_unavailable' WHERE id=? AND NOT EXISTS (SELECT 1 FROM disabled_sources x WHERE x.account=jobs.account AND x.source=jobs.source)", (job["id"],))
            return
        count = 0
        lower = job["upper"] - 86400 * job["depth"]
        async with asyncio.timeout(60):
            async for message in client.iter_messages(source, offset_date=datetime.fromtimestamp(math.ceil(job["upper"]),timezone.utc) if not job["cursor"] else None, offset_id=job["cursor"], limit=64):
                if not self.member(job["account"],job["source"]):
                    return
                if message.date.timestamp() < lower:
                    break
                with self.db:
                    if message.date.timestamp() < job["upper"]:
                        enqueue(self.db,job["account"],job["source"],message.id,"post.snapshot",message,job["id"],job["consumer"],owner=getattr(client,"sender_self",None))
                    self.db.execute("UPDATE jobs SET cursor=? WHERE id=?", (message.id,job["id"]))
                count += 1
        if count < 64 and self.member(job["account"],job["source"]):
            with self.db:
                self.db.execute("UPDATE jobs SET scanned=1 WHERE id=?", (job["id"],))

    async def scan_account(self, account: str) -> None:
        """Round-robin one account's jobs with bounded parallel pages and shared flood waits.

        :param account: Local account label. Each round schedules each active job at most once.
        """
        limit = self.cfg.policy.scans_per_account if self.cfg else 1
        clock = asyncio.get_running_loop()
        retry = 0.0

        async def worker(jobs) -> None:
            """Consume the shared iterator without yielding between selecting and claiming a page.

            :param jobs: Snapshot iterator of unfinished jobs for this account.
            """
            nonlocal retry
            for job in jobs:
                if retry > clock.time():
                    return
                try:
                    await self.scan(job)
                except errors.FloodWaitError as exc:
                    retry = max(retry,clock.time()+max(1,exc.seconds))
                except (OverflowError,struct.error):
                    with self.db:
                        self.db.execute("UPDATE jobs SET failure='invalid_source' WHERE id=?", (job["id"],))
                except (errors.ChannelPrivateError,errors.ChatAdminRequiredError,errors.PeerIdInvalidError):
                    with self.db:
                        self.db.execute("UPDATE jobs SET failure='source_unavailable' WHERE id=? AND NOT EXISTS (SELECT 1 FROM disabled_sources x WHERE x.account=jobs.account AND x.source=jobs.source)", (job["id"],))
                except (ValueError,OSError,errors.RPCError,errors.AuthKeyNotFound):
                    retry = max(retry,clock.time()+30)

        while True:
            rows = self.db.execute("SELECT * FROM jobs WHERE account=? AND NOT EXISTS (SELECT 1 FROM disabled_sources x WHERE x.account=jobs.account AND x.source=jobs.source) AND scanned=0 AND failure IS NULL ORDER BY rowid",(account,)).fetchall()
            jobs = iter(rows)
            async with asyncio.TaskGroup() as group:
                for _ in range(min(limit,len(rows))):
                    group.create_task(worker(jobs))
            await asyncio.sleep(max(1,retry-clock.time()))

    async def history(self) -> None:
        """Give each account independent progress even during long waits on other accounts."""
        async with asyncio.TaskGroup() as group:
            workers = {}
            while True:
                for (account,) in self.db.execute("SELECT id FROM accounts"):
                    if account not in workers:
                        workers[account] = group.create_task(self.scan_account(account))
                await asyncio.sleep(1)

    async def fetch(self, row: sqlite3.Row, file) -> None:
        """Fetch the exact media revision through its owning session into an open private file.

        :raises FileNotFoundError: Membership, source post or expected media version disappeared.
        :raises ConnectionError: Account currently unavailable.

        :param row: Attachment record containing the exact source, post and media identity.
        :param file: Caller-owned binary writer for a temporary unpublished cache entry.
        """
        client = self.clients.get(row["account"])
        if client is None:
            raise ConnectionError("account unavailable")
        if not self.member(row["account"],row["source"]):
            raise FileNotFoundError("attachment unavailable")
        async with asyncio.timeout(600):
            msg = await client.get_messages(int(row["source"]), ids=row["post"])
            medium = (msg.photo or msg.document) if msg else None
            if not self.member(row["account"],row["source"]) or not medium or f"{type(medium).__name__}:{medium.id}" != row["native"]:
                raise FileNotFoundError("attachment unavailable")
            # A photo may have both still and video renditions. Request the largest still
            # explicitly so the advertised image size and MIME match the bytes served.
            thumb = max(medium.sizes,key=lambda item: utils._photo_size_byte_count(item) or 0,default=None) if msg.photo else None
            if msg.photo and thumb is None:
                raise FileNotFoundError("attachment unavailable")
            await client.fetch_media(msg, file=file, thumb=thumb.type if thumb else None)
            if not file.tell() or (row["size"] is not None and file.tell() != row["size"]):
                raise ConnectionError("incomplete transfer")
