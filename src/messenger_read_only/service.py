"""Service entry point and orderly shutdown for HTTP, delivery, sessions and cleanup."""

import asyncio
import signal
import sqlite3

from aiohttp import web

from .config import Settings
from .http import application, dispatch
from .media import MediaCache
from .maintenance import maintain
from .monitor import Monitor
from .logs import debug_enabled, log


async def serve(cfg: Settings, db: sqlite3.Connection) -> None:
    """Run all selected modules and stop them together on a signal or worker failure.

    :param cfg: Validated settings for a single backend.
    :param db: Migrated connection, closed by the caller after shutdown.
    """
    with debug_enabled.set(cfg.log_level == "DEBUG"):
        await _run(cfg,db)


async def _run(cfg: Settings, db: sqlite3.Connection) -> None:
    """Start workers within the service logging context and propagate worker failures.

    :param cfg: Validated service settings.
    :param db: Caller-owned migrated connection shared by workers.
    """
    monitor = Monitor(cfg,db)
    cache = MediaCache(cfg.cache,db,cfg.days,monitor.fetch,cfg.policy)
    runner = web.AppRunner(application(db,cache,cfg.policy,monitor.clients),access_log=None,shutdown_timeout=10)
    await runner.setup()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT,signal.SIGTERM):
        try:
            loop.add_signal_handler(sig,stop.set)
        except NotImplementedError:
            pass
    try:
        await web.TCPSite(runner,"127.0.0.1",cfg.port).start()
        log("http","ready",port=cfg.port,log_level=cfg.log_level)
        async with asyncio.TaskGroup() as group:
            workers = [group.create_task(work) for work in (monitor.run(),monitor.history(),cache.maintain(),maintain(db,cfg.policy),dispatch(db,cfg.policy))]
            try:
                await stop.wait()
            finally:
                for worker in workers:
                    worker.cancel()
    finally:
        await runner.cleanup()
        with db:
            db.execute("UPDATE accounts SET state='stopped' WHERE state='online'")
            db.execute("UPDATE runtime SET heartbeat=NULL WHERE singleton=1")
        log("service","stopped")
