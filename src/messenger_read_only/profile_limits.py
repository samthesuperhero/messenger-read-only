"""Serialize profile reads per account and restore provider waits after restarts."""

import asyncio
import math
import sqlite3
import time

from .logs import log

# Minimum start-to-start interval in seconds, independent of provider cooldowns.
PROFILE_INTERVAL = 1.0


class ProfileLimit:
    """One account's event-loop-owned admission state for all profile consumers."""

    def __init__(self, db: sqlite3.Connection, account: str):
        """Create an idle gate without accessing storage.

        :param db: Service ledger for mandatory pauses only.
        :param account: Registered label shared across client generations.
        """
        # Ledger and key used for restart recovery and sanitized transitions.
        self.db = db
        self.account = account
        # Serialize admission through receipt of the upstream response.
        self.lock = asyncio.Lock()
        # Earliest ordinary start in event loop clock seconds.
        self.next_start = 0.0
        # Armed only during a mandatory pause. Its deadline uses monotonic seconds.
        self.timer: asyncio.TimerHandle | None = None

    async def pace(self) -> None:
        """Wait for routine spacing under the account lock. Cancellation propagates."""
        delay = self.next_start - asyncio.get_running_loop().time()
        if delay > 0:
            await asyncio.sleep(delay)

    def started(self) -> None:
        """Reserve the next interval immediately before issuing an authorized read."""
        self.next_start = asyncio.get_running_loop().time() + PROFILE_INTERVAL

    def remaining(self) -> int:
        """Return rounded-up mandatory wait seconds, expiring overdue timers synchronously."""
        if self.timer is None:
            return 0
        delay = self.timer.when() - asyncio.get_running_loop().time()
        if delay > 0:
            return math.ceil(delay)
        self.timer.cancel()
        self.timer = None
        log("http","profile_cooldown_expired",account=self.account)
        try:
            with self.db:
                self.db.execute("DELETE FROM profile_cooldowns WHERE account=?",(self.account,))
        except sqlite3.Error:
            log("http","profile_cooldown_cleanup_failed",account=self.account)
        return 0

    def _expire(self) -> None:
        """Expire once without traffic, rescheduling if the loop woke early."""
        if self.remaining():
            self.timer = asyncio.get_running_loop().call_at(self.timer.when(),self._expire)

    def pause(self, seconds: float, *, restored: bool = False) -> None:
        """Arm a mandatory pause under exclusive admission or during startup.

        :param seconds: Provider wait or remaining wall-clock delay in seconds.
        :param restored: Skip persistence for an existing ledger row. A failed new
            write leaves the in-memory gate active and reports the recovery risk.
        """
        loop = asyncio.get_running_loop()
        self.timer = loop.call_later(max(0,seconds),self._expire)
        if restored and not self.remaining():
            return
        log("http","profile_cooldown_restored" if restored else "profile_cooldown_started",
            account=self.account,retry_after_seconds=math.ceil(seconds))
        if not restored:
            try:
                with self.db:
                    self.db.execute("INSERT OR REPLACE INTO profile_cooldowns VALUES (?,?)",
                                    (self.account,time.time()+seconds))
            except sqlite3.Error:
                log("http","profile_cooldown_save_failed",account=self.account)
