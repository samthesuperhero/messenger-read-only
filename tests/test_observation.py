"""Exercise actual account event registrations using two deterministic account transports."""

import asyncio
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from telethon import events, types

from messenger_read_only.config import Settings
from messenger_read_only.db import connect, migrate
from messenger_read_only.monitor import Monitor


@pytest.mark.asyncio
async def test_accounts_and_deletion_scope() -> None:
    """Feed native updates through registered handlers and verify scope across accounts."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        cfgfile = root/"config.ini"
        cfgfile.write_text(f"[storage]\nstate={root/'state'}\ncache={root/'cache'}\n[account]\napi_id=1\napi_hash_file={root/'app.secret'}\n")
        (root/"app.secret").write_text("fixture")
        (root/"app.secret").chmod(0o600)
        cfg = Settings(cfgfile)
        identities = {"first":1,"second":2}

        class ClientFixture:
            """Mock network I/O alone; retain actual handler registration and event dispatch."""

            def __init__(self, cfg, path, *args, **kwargs):
                """Identify the account from its isolated session path and allocate its lifetime future.

                :param cfg: Private fixture settings.
                :param path: Filesystem path owned by this operation.
                :param args: Parsed command options and operands from the public CLI.
                :param kwargs: Keyword arguments forwarded to the underlying command or supplied by the fixture caller.
                """
                self.name = Path(path).parent.name
                self.disconnected = asyncio.get_running_loop().create_future()
                self.handlers = {}

            def add_event_handler(self, handler, builder):
                """Register a handler by its actual event builder type.

                :param handler: Async event callback registered by the backend.
                :param builder: Native event builder identifying which fixture event to dispatch.
                """
                self.handlers[type(builder)] = handler

            async def connect(self):
                """Simulate a ready session without upstream I/O."""

            async def verify(self):
                """Ensure verification precedes registration of every live handler."""
                assert not self.handlers
                return identities[self.name]

            async def iter_dialogs(self,folder):
                """Yield one joined group across all folders.

                :param folder: None includes the archive.
                """
                assert folder is None
                yield SimpleNamespace(entity=types.Chat(10,"group",types.ChatPhotoEmpty(),2,None,1))

            def admit_updates(self):
                """Require all four handlers before starting catch-up."""
                assert len(self.handlers) == 4

            def resume_channel_recovery(self):
                """Keep this basic-group fixture independent of channel position recovery."""

            async def wait_for_disconnect(self):
                """Wait for the synthetic transport lifetime to end."""
                await self.disconnected

            async def disconnect(self):
                """Release the lifetime future if shutdown has not already done so."""
                if not self.disconnected.done():
                    self.disconnected.set_result(None)

        with closing(connect(root/"data.db")) as db, patch("messenger_read_only.monitor.ReadClient",ClientFixture):
            migrate(db)
            mon = Monitor(cfg,db)
            with db:
                db.execute("INSERT INTO consumers VALUES ('c','fake','live','history','secret')")
                for name,identity in identities.items():
                    cfg.session(name).parent.mkdir(parents=True)
                    cfg.session(name).touch()
                    db.execute("INSERT INTO accounts(id,identity) VALUES (?,?)",(name,identity))
                    db.execute("INSERT INTO sources VALUES (?,'-10','fixture')",(name,))
                    db.execute("INSERT INTO routes VALUES ('c',?,'-10')",(name,))
            workers = [asyncio.create_task(mon.account(name)) for name in identities]
            try:
                async with asyncio.timeout(2):
                    while len(mon.clients)<2:
                        await asyncio.sleep(0)
                client = mon.clients["first"]
                date = datetime.now(timezone.utc)
                message = types.Message(id=11,peer_id=types.PeerChat(10),date=date,message="fixture")
                event = SimpleNamespace(chat_id=-10,message=message,id=11)
                await client.handlers[events.NewMessage](event)
                message.message = "edited fixture"
                await client.handlers[events.MessageEdited](event)
                await client.handlers[events.MessageDeleted](SimpleNamespace(chat_id=None,deleted_ids=[11,999]))
                await mon.clients["second"].handlers[events.MessageDeleted](SimpleNamespace(chat_id=None,deleted_ids=[11]))
                service = types.MessageService(id=12,peer_id=types.PeerChat(10),date=date,action=types.MessageActionPinMessage())
                await client.handlers[events.Raw](SimpleNamespace(message=service))
                rows = list(db.execute("SELECT json_extract(body,'$.account_id'),json_extract(body,'$.kind') FROM deliveries ORDER BY rowid"))
                assert [tuple(row) for row in rows] == [("first",kind) for kind in ("post.created","post.edited","post.deleted","post.created")]
            finally:
                for worker in workers:
                    worker.cancel()
                await asyncio.gather(*workers,return_exceptions=True)

