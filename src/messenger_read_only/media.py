"""Lazy cache for versioned attachments, with synchronized acquisition and idle eviction."""

import asyncio
import os
import sqlite3
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path

from .config import Policy


class MediaCache:
    """Coordinate cache misses and readers within the single service process."""

    def __init__(self, root: Path, db: sqlite3.Connection, days: int, fetch, policy: Policy = Policy()):
        """Bind private storage, access ledger, idle retention and async source fetcher.

        :param root: Private cache directory holding complete and partial files.
        :param db: Open SQLite connection owned by the caller; short transactions finish before network waits.
        :param days: Positive number of elapsed 24-hour periods until eviction.
        :param fetch: Async callback that writes one verified upstream attachment to the supplied open file.
        :param policy: Global and account-specific cache-miss ceilings.
        """
        self.root, self.db, self.days, self.fetch = root, db, days, fetch
        self.users = {}
        self.locks = {}
        # Take the account permit first so one busy account cannot reserve all global slots.
        self.global_slots = asyncio.Semaphore(policy.downloads_global)
        self.account_slots = {}
        self.account_limit = policy.downloads_per_account
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        for partial in root.glob("mro-media-*.partial"):
            partial.unlink()

    @asynccontextmanager
    async def open(self, row: sqlite3.Row):
        """Acquire the complete file for a scoped request and hold a lease until streaming ends.

        :param row: Previously authorized persisted attachment record.
        :yields: Binary reader positioned at the beginning of the immutable file.
        """
        identifier = row["id"]
        path = self.root / ("mro-media-" + identifier)
        self.users[identifier] = self.users.get(identifier,0) + 1
        try:
            async with self.locks.setdefault(identifier,asyncio.Lock()):
                if not path.is_file():
                    slots = self.account_slots.setdefault(row["account"],asyncio.Semaphore(self.account_limit))
                    async with slots,self.global_slots:
                        with tempfile.NamedTemporaryFile(dir=self.root,prefix="mro-media-",suffix=".partial",delete=False) as writer:
                            tmp = Path(writer.name)
                            try:
                                await self.fetch(row, writer)
                                writer.flush()
                                os.fsync(writer.fileno())
                                writer.close()
                                tmp.replace(path)
                            finally:
                                writer.close()
                                tmp.unlink(missing_ok=True)
                with self.db:
                    self.db.execute("UPDATE media SET access=? WHERE id=?", (time.time(),identifier))
            with path.open("rb") as stream:
                yield stream
        finally:
            self.users[identifier] -= 1
            if not self.users[identifier]:
                del self.users[identifier]
                self.locks.pop(identifier,None)

    def sweep(self, now: float) -> None:
        """Erase unleased bytes beyond the idle cutoff while preserving durable references.

        :param now: Current epoch seconds, injectable for deterministic cutoff tests.
        """
        cutoff = now - self.days * 86400
        for path in self.root.glob("mro-media-*"):
            identifier = path.name.removeprefix("mro-media-")
            if identifier in self.users or path.suffix == ".partial" or not path.is_file():
                continue
            row = self.db.execute("SELECT access FROM media WHERE id=?", (identifier,)).fetchone()
            if not row or row[0] is None or row[0] < cutoff:
                path.unlink(missing_ok=True)
                with self.db:
                    self.db.execute("UPDATE media SET access=NULL WHERE id=?", (identifier,))

    async def maintain(self) -> None:
        """Sweep at startup and hourly until service shutdown."""
        while True:
            self.sweep(time.time())
            await asyncio.sleep(3600)
