"""Authenticated loopback HTTP API and independent durable webhook dispatch."""

import asyncio
import hashlib
import re
import sqlite3
import time
from contextlib import AsyncExitStack
from importlib.metadata import version
from pathlib import Path

import aiohttp
from aiohttp import web
from telethon import errors

from .config import Policy, label, secret, source_id, stamp
from .events import JobLimit, job_status, request_job
from .media import MediaCache
from .logs import debug
from .profiles import details
from .profile_limits import ProfileLimit
from .upstream import PolicyDenied, ReadClient


# Typed key carrying only the authenticated consumer label through one request.
CONSUMER = web.RequestKey("consumer", str)


def problem(status: int, code: str) -> web.Response:
    """Return a sanitized public error with stable machine-readable code.

    :param status: HTTP status code.
    :param code: Stable public error identifier.
    """
    return web.json_response({"error":{"code":code,"message":code.replace("_"," ")}},status=status)


def application(db: sqlite3.Connection, cache: MediaCache, policy: Policy = Policy(), clients: dict[str, ReadClient] | None = None) -> web.Application:
    """Construct a loopback app with per-request identity and subscription checks.

    :param db: Event-loop-owned durable state.
    :param cache: Shared manager of scoped byte downloads.
    :param policy: Shared admission limits for history requests.
    :param clients: Live monitor registry. Missing accounts cannot serve profiles.
    :returns: Unbound application; caller owns runner lifecycle.
    """
    @web.middleware
    async def guard(request: web.Request, handler):
        """Reject missing credentials and map known errors before headers are committed.

        :param request: Incoming aiohttp request carrying the route and, for protected endpoints, validated consumer identity.
        :param handler: Next request handler to await after admission checks.
        """
        try:
            if request.path.startswith("/v1/"):
                scheme, _, token = request.headers.get("Authorization","").partition(" ")
                if scheme.lower() != "bearer" or not token:
                    return problem(401,"invalid_credentials")
                digest = hashlib.sha256(token.encode()).hexdigest()
                row = db.execute("SELECT id FROM consumers WHERE token_hash=?", (digest,)).fetchone()
                if not row:
                    return problem(401,"invalid_credentials")
                request[CONSUMER] = row[0]
            return await handler(request)
        except web.HTTPException as exc:
            return problem(exc.status,{404:"not_found",405:"method_not_allowed",413:"request_too_large",415:"unsupported_media_type"}.get(exc.status,"invalid_request"))
        except KeyError:
            return problem(404,"not_found")
        except FileExistsError:
            return problem(409,"idempotency_conflict")
        except JobLimit:
            return problem(429,"pending_job_limit")
        except (ValueError, TypeError):
            return problem(400,"invalid_request")
        except sqlite3.Error:
            return problem(503,"storage_unavailable")

    app = web.Application(middlewares=[guard],client_max_size=16384)
    # Only authorized accounts acquire gates. All consumers share the same registry.
    limits: dict[str,ProfileLimit] = {}

    async def cooldowns(app: web.Application):
        """Restore persisted waits before listening and detach timers before closing SQLite.

        :param app: Application owning this cleanup context.
        :yields: Control for the lifetime of the HTTP server.
        """
        try:
            for account, expires in db.execute("SELECT account,expires FROM profile_cooldowns").fetchall():
                limits[account] = ProfileLimit(db,account)
                limits[account].pause(expires-time.time(),restored=True)
            yield
        finally:
            for limit in limits.values():
                if limit.timer is not None:
                    limit.timer.cancel()

    app.cleanup_ctx.append(cooldowns)

    async def health(request: web.Request) -> web.Response:
        """Return inexpensive liveness, storage readiness or installed version metadata.

        :param request: Incoming aiohttp request carrying the route and, for protected endpoints, validated consumer identity.
        """
        if request.path == "/version":
            return web.json_response(dict(service="messenger-read-only",version=version("messenger-read-only"),revision=Path("REVISION").read_text().strip() if Path("REVISION").is_file() else "development"))
        if request.path == "/ready":
            db.execute("SELECT 1 FROM migrations WHERE version=1").fetchone()
        return web.json_response({"status":"ready" if request.path == "/ready" else "alive"})

    async def visible_sources(request: web.Request) -> web.Response:
        """List enabled grants for filtering consumer views and exports, even during outages.

        :param request: Authenticated consumer request with no required arguments.
        :returns: Uncached account and source ID pairs. Omitted pairs must stay hidden.
        """
        rows = db.execute("""SELECT account AS account_id,source AS source_id FROM enabled_routes
                             WHERE consumer=? ORDER BY account,source""",(request[CONSUMER],))
        return web.json_response({"sources":[dict(row) for row in rows]},headers={"Cache-Control":"no-store"})

    async def profile(request: web.Request) -> web.Response:
        """Read a subscribed profile with bounded latency and recheck access after I/O.

        :param request: Authenticated GET with exact account and source path segments.
        :returns: Uncached details, opaque absence or a sanitized transient error.
        """
        account = label(request.match_info["account"])
        source = request.match_info["source"]
        signed = source_id(source)

        def scope():
            """Return kind and directory timestamp only for the caller's active grant."""
            row = db.execute("""SELECT kind,checked FROM routes JOIN active_sources USING(account,source)
                                JOIN directory USING(account,source) JOIN directory_state USING(account)
                                WHERE consumer=? AND account=? AND source=?""",(request[CONSUMER],account,source)).fetchone()
            if not row or row["checked"] is None:
                raise KeyError
            return row["kind"],stamp(row["checked"])

        kind, checked = scope()
        started = time.monotonic()

        def trace(status: int, reason: str, **metrics: int) -> None:
            """Record one granted lookup without raw request, response or exception text.

            :param status: Returned HTTP status.
            :param reason: Fixed outcome or exception class.
            :param metrics: Optional provider wait in seconds or OS error number.
            """
            debug("http","source_profile",consumer=request[CONSUMER],account=account,source=source,
                  kind=kind,status=status,reason=reason,elapsed_ms=int((time.monotonic()-started)*1000),**metrics)

        def deferred(reason: str, seconds: int) -> web.Response:
            """Return the existing temporary error with a positive HTTP delay.

            :param reason: Internal classification for the operator journal.
            :param seconds: Rounded-up wait until another attempt is permitted.
            """
            trace(503,reason,retry_after_seconds=seconds)
            response = problem(503,"source_temporarily_unavailable")
            response.headers["Retry-After"] = str(seconds)
            return response

        if account not in limits:
            limits[account] = ProfileLimit(db,account)
        limit = limits[account]
        reading = False
        try:
            async with asyncio.timeout(15), limit.lock:
                if wait := limit.remaining():
                    scope()
                    return deferred("profile_cooldown",wait)
                await limit.pace()
                # The grant or session may have changed while another request ran.
                kind, checked = scope()
                client = clients.get(account) if clients else None
                if client is None:
                    trace(503,"client_unavailable")
                    return problem(503,"source_temporarily_unavailable")
                reading = True
                limit.started()
                try:
                    data = await details(client,signed,kind)
                except (errors.FloodWaitError,errors.FloodPremiumWaitError) as exc:
                    wait = max(1,exc.seconds)
                    limit.pause(wait)
                    return deferred(type(exc).__name__,wait)
        except (errors.ChannelPrivateError,errors.ChatIdInvalidError,errors.ChannelInvalidError,errors.UserIdInvalidError,KeyError) as exc:
            trace(404,type(exc).__name__)
            return problem(404,"not_found")
        except (errors.AuthKeyNotFound,errors.RPCError,OSError,ValueError,TypeError) as exc:
            metrics = {}
            if isinstance(exc,TimeoutError) and not reading:
                scope()
                return deferred("profile_queue_timeout",limit.remaining() or 1)
            if isinstance(exc,OSError) and isinstance(exc.errno,int):
                metrics["errno"] = exc.errno
            trace(503,type(exc).__name__,**metrics)
            return problem(503,"source_temporarily_unavailable")
        try:
            current_kind, _ = scope()
        except KeyError:
            trace(404,"grant_lost")
            raise
        if current_kind != kind:
            trace(404,"kind_changed")
            return problem(404,"not_found")
        if clients.get(account) is not client:
            trace(503,"client_changed")
            return problem(503,"source_temporarily_unavailable")
        data.update(account_id=account,source_id=source,kind=kind,directory_checked_at=checked)
        trace(200,"success")
        return web.json_response(data,headers={"Cache-Control":"no-store"})

    async def submit(request: web.Request) -> web.Response:
        """Accept a scoped and idempotent history request after durable commit.

        :param request: Incoming aiohttp request carrying the route and, for protected endpoints, validated consumer identity.
        """
        data = await request.json()
        if not isinstance(data,dict) or set(data) != {"account_id","source_id","depth_days"} or not all(isinstance(data[k],str) for k in ("account_id","source_id")):
            return problem(400,"invalid_request")
        if type(data["depth_days"]) is not int or not 1 <= data["depth_days"] <= 3652058:
            return problem(400,"invalid_depth")
        job = request_job(db,request[CONSUMER],data["account_id"],data["source_id"],data["depth_days"],request.headers.get("Idempotency-Key",""),policy)
        return web.json_response(job_status(db,request[CONSUMER],job),status=202)

    async def progress(request: web.Request) -> web.Response:
        """Expose only the requesting consumer's acknowledged history progress.

        :param request: Incoming aiohttp request carrying the route and, for protected endpoints, validated consumer identity.
        """
        return web.json_response(job_status(db,request[CONSUMER],request.match_info["job"]))

    async def download(request: web.Request) -> web.StreamResponse:
        """Authorize even warm hits, then stream bounded chunks while retaining a cache lease.

        :param request: Incoming aiohttp request carrying the route and, for protected endpoints, validated consumer identity.
        """
        identifier = request.match_info["file"]
        consumer = request[CONSUMER]
        # Old URLs address a single private key. Native IDs can have several granted copies.
        copies = db.execute("""SELECT m.id FROM media m JOIN enabled_routes r USING(account,source)
                               WHERE (m.native=? OR m.id=?) AND r.consumer=?
                               ORDER BY m.access DESC, m.rowid DESC""",(identifier,identifier,consumer)).fetchall()
        response = None
        try:
            async with AsyncExitStack() as leases:
                missing = unavailable = False
                for copy in copies:
                    # A previous network wait may have outlived a grant.
                    row = db.execute("SELECT m.* FROM media m JOIN enabled_routes r USING(account,source) WHERE m.id=? AND r.consumer=?", (copy["id"],consumer)).fetchone()
                    if row is None:
                        continue
                    try:
                        reader = await leases.enter_async_context(cache.open(row))
                    except FileNotFoundError:
                        missing = True
                        continue
                    except (ConnectionError,errors.AuthKeyNotFound):
                        unavailable = True
                        continue
                    break
                else:
                    if unavailable:
                        return problem(503,"attachment_temporarily_unavailable")
                    if missing:
                        return problem(410,"attachment_unavailable")
                    return problem(404,"not_found")
                if not db.execute("SELECT 1 FROM enabled_routes WHERE consumer=? AND account=? AND source=?",(consumer,row["account"],row["source"])).fetchone():
                    return problem(404,"not_found")
                media_type = row["mime"] or ""
                if not re.fullmatch(r"[a-zA-Z0-9!#$&^_.+-]+/[a-zA-Z0-9!#$&^_.+-]+",media_type):
                    media_type = "application/octet-stream"
                response = web.StreamResponse(headers={"Content-Type":media_type,"Content-Disposition":"attachment","Cache-Control":"private, no-store","X-Content-Type-Options":"nosniff"})
                response.content_length = reader.seek(0,2)
                reader.seek(0)
                await response.prepare(request)
                async with asyncio.timeout(600):
                    while chunk := reader.read(131072):
                        await response.write(chunk)
                    await response.write_eof()
                return response
        except PolicyDenied:
            return problem(403,"attachment_transfer_denied")
        except FileNotFoundError:
            return problem(410,"attachment_unavailable")
        except (OSError,errors.RPCError):
            if response is not None and response.prepared:
                raise
            return problem(503,"attachment_temporarily_unavailable")

    for path in ("/health","/ready","/version"):
        app.router.add_get(path,health)
    app.router.add_get("/v1/sources",visible_sources,allow_head=False)
    app.router.add_get("/v1/accounts/{account}/sources/{source}",profile,allow_head=False)
    app.router.add_post("/v1/backfills",submit)
    app.router.add_get("/v1/backfills/{job}",progress)
    app.router.add_get("/v1/attachments/{file}",download,allow_head=False)
    return app


async def attempt(db: sqlite3.Connection, client: aiohttp.ClientSession, row: sqlite3.Row, policy: Policy) -> None:
    """Attempt one callback and persist only the sanitized result after network I/O.

    :param db: Event-loop-owned connection without an active transaction.
    :param client: Destination-specific HTTP pool.
    :param row: Work snapshot including credentials path and stable body.
    :param policy: Blocking threshold and local retry ceiling in seconds.
    """
    # A separate operator process may have paused this source since task creation.
    if not db.execute("SELECT 1 FROM dispatchable_deliveries WHERE consumer=? AND event=?",(row["consumer"],row["event"])).fetchone():
        return
    delay = min(policy.retry_max_seconds,2 ** min(row["attempts"],31))
    success = permanent = False
    reason = "transport_unavailable"
    try:
        headers = {"Authorization":"Bearer "+secret(Path(row["secret_path"])),"Content-Type":"application/json"}
        async with client.post(row["history"] if row["job"] else row["live"],data=row["body"].encode(),headers=headers,allow_redirects=False) as result:
            success = 200 <= result.status < 300
            permanent = 300 <= result.status < 500 and result.status not in (408,425,429)
            reason = f"http_{result.status}"
            if result.status in (401,403):
                delay = min(300,policy.retry_max_seconds)
            after = result.headers.get("Retry-After","")
            if after.isdecimal() and len(after) < 10:
                delay = max(delay,int(after))
    except (OSError,aiohttp.ClientError,ValueError) as exc:
        debug("delivery","transport_error",consumer=row["consumer"],reason=type(exc).__name__)
    now = time.time()
    blocked = not success and (permanent or bool(row["blocked"]) or row["attempts"]+1 >= policy.block_after)
    with db:
        db.execute("""UPDATE deliveries SET done=?,attempts=attempts+1,due=?,last_error=?,attempted_at=?,settled_at=?,blocked=?
                      WHERE event=? AND consumer=? AND done=0 AND abandoned=0""",
                   (success,now+delay,None if success else reason,now,now if success else None,blocked,row["event"],row["consumer"]))
    debug("delivery","callback",consumer=row["consumer"],attempt=row["attempts"]+1,
          reason=reason,retry_seconds=0 if success else delay,blocked=int(blocked))


async def deliver(db: sqlite3.Connection, consumer: str, policy: Policy = Policy()) -> None:
    """Schedule independent retries with at most one active request per event and consumer.

    :param db: Shared backend connection. Transactions never span network I/O.
    :param consumer: Registered destination. Re-read current credentials on each attempt.
    :param policy: Concurrency and retry settings for this destination.
    """
    limit = policy.callbacks_per_consumer
    active = {}
    timeout = aiohttp.ClientTimeout(total=30,connect=5,sock_read=20)
    async with aiohttp.ClientSession(timeout=timeout,cookie_jar=aiohttp.DummyCookieJar()) as client, asyncio.TaskGroup() as group:
        while True:
            active = {event:task for event,task in active.items() if not task.done()}
            if len(active) < limit:
                rows = db.execute("""SELECT d.*,c.live,c.history,c.secret_path FROM dispatchable_deliveries d JOIN consumers c ON c.id=d.consumer
                                     WHERE d.consumer=? AND due<=?
                                     ORDER BY due,d.queue_position LIMIT ?""",(consumer,time.time(),limit)).fetchall()
                for row in rows:
                    if row["event"] not in active:
                        active[row["event"]] = group.create_task(attempt(db,client,row,policy))
            if active:
                await asyncio.wait(active.values(),timeout=0.5 if len(active)<limit else None,return_when=asyncio.FIRST_COMPLETED)
            else:
                await asyncio.sleep(0.5)


async def dispatch(db: sqlite3.Connection, policy: Policy = Policy()) -> None:
    """Start one isolated callback session per registered consumer and cancel all on shutdown.

    :param db: Open SQLite connection owned by the caller.
    :param policy: Validated concurrency and retry configuration.
    """
    async with asyncio.TaskGroup() as group:
        workers = {}
        while True:
            for (consumer,) in db.execute("SELECT id FROM consumers"):
                if consumer not in workers:
                    workers[consumer] = group.create_task(deliver(db,consumer,policy))
            await asyncio.sleep(1)

