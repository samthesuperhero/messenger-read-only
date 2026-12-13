"""Probe current attachment coalescing and the two proposed Phase B concurrency ceilings."""

import asyncio
from contextlib import closing

import pytest

from messenger_read_only.db import connect, migrate
from messenger_read_only.media import MediaCache
from messenger_read_only.monitor import Monitor


class LimitExceeded(AssertionError):
    """An observed peak exceeds a proposed Phase B limit."""


@pytest.mark.asyncio
@pytest.mark.parametrize("accounts,files,ceiling",[
    (1,1,1),
    pytest.param(1,6,2,marks=pytest.mark.xfail(strict=True,raises=LimitExceeded,reason="Phase B per-account quota pending")),
    pytest.param(12,12,8,marks=pytest.mark.xfail(strict=True,raises=LimitExceeded,reason="Phase B global quota pending")),
])
async def test_download_peak(tmp_path,accounts,files,ceiling):
    """Measure concurrent upstream reads for simultaneous cache misses.

    :param tmp_path: Isolated state and cache parent.
    :param accounts: Number of independent account clients.
    :param files: Count of distinct attachments shared by twelve readers.
    :param ceiling: Expected maximum in-flight reads for the scenario.
    """
    from types import SimpleNamespace

    active = peak = 0
    release = asyncio.Event()

    async def message(source,ids):
        """Resolve a synthetic document for the authorized request.

        :param source: Numeric source ID.
        :param ids: Requested post ID.
        :returns: Synthetic native post with a document.
        """
        return SimpleNamespace(photo=None,document=SimpleNamespace(id=ids))

    async def fetch_media(msg,file,thumb):
        """Hold requests until all readers have had a chance to start.

        :param msg: Source post selected by the monitor.
        :param file: Open partial byte sink.
        :param thumb: Unused document rendition.
        """
        nonlocal active,peak
        active += 1
        peak = max(active,peak)
        try:
            await release.wait()
            file.write(b"x")
        finally:
            active -= 1

    with closing(connect(tmp_path/"db")) as db:
        migrate(db)
        monitor = Monitor(None,db)
        for i in range(accounts):
            monitor.clients[str(i)] = SimpleNamespace(get_messages=message,fetch_media=fetch_media)
        cache = MediaCache(tmp_path/"cache",db,60,monitor.fetch)

        async def read(index):
            """Lease one authorized attachment and check the resulting bytes.

            :param index: Zero-based request number determining file and owner.
            """
            number = index % files + 1
            row = dict(account=str((number-1)%accounts),id=str(number),post=number,source="10",native=f"SimpleNamespace:{number}",size=1)
            async with cache.open(row) as stream:
                assert stream.read() == b"x"

        async with asyncio.timeout(3),asyncio.TaskGroup() as group:
            for i in range(12):
                group.create_task(read(i))
            await asyncio.sleep(0)
            release.set()
        assert peak and not active and not cache.locks and not cache.users
        if peak > ceiling:
            raise LimitExceeded(f"observed {peak} upstream reads, expected at most {ceiling}")
