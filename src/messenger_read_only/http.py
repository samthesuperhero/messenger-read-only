"""Authenticated loopback HTTP API and independent durable webhook dispatch."""

import asyncio
import hashlib
import re
import sqlite3
import time
from importlib.metadata import version
from pathlib import Path

import aiohttp
from aiohttp import web
from telethon import errors

from .config import secret
from .events import job_status, request_job
from .media import MediaCache
from .upstream import PolicyDenied


# Typed key carrying only the authenticated consumer label through one request.
CONSUMER = web.RequestKey("consumer", str)


def problem(status: int, code: str) -> web.Response:
    """Return a sanitized public error with stable machine-readable code.

    :param status: HTTP status code.
    :param code: Stable public error identifier.
    """
    return web.json_response({"error":{"code":code,"message":code.replace("_"," ")}},status=status)


def application(db: sqlite3.Connection, cache: MediaCache) -> web.Application:
    """Construct a loopback app with per-request identity and subscription checks.

    :param db: Event-loop-owned durable state.
    :param cache: Shared manager of scoped byte downloads.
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
        except (ValueError, TypeError):
            return problem(400,"invalid_request")
        except sqlite3.Error:
            return problem(503,"storage_unavailable")

    app = web.Application(middlewares=[guard],client_max_size=16384)

    async def health(request: web.Request) -> web.Response:
        """Return inexpensive liveness, storage readiness or installed version metadata.

        :param request: Incoming aiohttp request carrying the route and, for protected endpoints, validated consumer identity.
        """
        if request.path == "/version":
            return web.json_response(dict(service="messenger-read-only",version=version("messenger-read-only"),revision=Path("REVISION").read_text().strip() if Path("REVISION").is_file() else "development"))
        if request.path == "/ready":
            db.execute("SELECT 1 FROM migrations WHERE version=1").fetchone()
        return web.json_response({"status":"ready" if request.path == "/ready" else "alive"})

    async def submit(request: web.Request) -> web.Response:
        """Accept a scoped and idempotent history request after durable commit.

        :param request: Incoming aiohttp request carrying the route and, for protected endpoints, validated consumer identity.
        """
        data = await request.json()
        if not isinstance(data,dict) or set(data) != {"account_id","source_id","depth_days"} or not all(isinstance(data[k],str) for k in ("account_id","source_id")):
            return problem(400,"invalid_request")
        if type(data["depth_days"]) is not int or not 1 <= data["depth_days"] <= 3652058:
            return problem(400,"invalid_depth")
        job = request_job(db,request[CONSUMER],data["account_id"],data["source_id"],data["depth_days"],request.headers.get("Idempotency-Key",""))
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
        row = db.execute("SELECT m.* FROM media m JOIN routes r USING(account,source) WHERE m.id=? AND r.consumer=?", (request.match_info["file"],request[CONSUMER])).fetchone()
        if not row:
            return problem(404,"not_found")
        response = None
        try:
            async with cache.open(row) as reader:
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
    app.router.add_post("/v1/backfills",submit)
    app.router.add_get("/v1/backfills/{job}",progress)
    app.router.add_get("/v1/attachments/{file}",download,allow_head=False)
    return app


async def deliver(db: sqlite3.Connection, consumer: str) -> None:
    """Retry unacknowledged webhook work independently for one consumer.

    :param db: Shared backend connection. Transactions never span network I/O.
    :param consumer: Registered destination. Re-read current credentials on each attempt.
    """
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30,connect=5,sock_read=20),cookie_jar=aiohttp.DummyCookieJar()) as client:
        while True:
            row = db.execute("SELECT d.*,c.live,c.history,c.secret_path FROM deliveries d JOIN consumers c ON c.id=d.consumer WHERE d.consumer=? AND done=0 AND due<=? ORDER BY d.rowid LIMIT 1", (consumer,time.time())).fetchone()
            if not row:
                await asyncio.sleep(0.5)
                continue
            delay = min(300,2 ** min(row["attempts"],8))
            ok = False
            reason = "transport_unavailable"
            try:
                headers = {"Authorization":"Bearer " + secret(Path(row["secret_path"])),"Content-Type":"application/json"}
                async with client.post(row["history"] if row["job"] else row["live"],data=row["body"].encode(),headers=headers,allow_redirects=False) as result:
                    ok = 200 <= result.status < 300
                    reason = f"http_{result.status}"
                    after = result.headers.get("Retry-After","")
                    if after.isdecimal() and len(after) < 10:
                        delay = max(delay,int(after))
                    if result.status in (401,403):
                        delay = max(delay,300)
            except (OSError, aiohttp.ClientError, ValueError):
                pass
            with db:
                db.execute("UPDATE deliveries SET done=?,attempts=attempts+1,due=?,last_error=? WHERE event=? AND consumer=?", (ok,time.time()+delay,None if ok else reason,row["event"],consumer))


async def dispatch(db: sqlite3.Connection) -> None:
    """Start one isolated callback session per registered consumer and cancel all on shutdown.

    :param db: Open SQLite connection owned by the caller; short transactions finish before network waits.
    """
    async with asyncio.TaskGroup() as group:
        workers = {}
        while True:
            for (consumer,) in db.execute("SELECT id FROM consumers"):
                if consumer not in workers:
                    workers[consumer] = group.create_task(deliver(db,consumer))
            await asyncio.sleep(1)

