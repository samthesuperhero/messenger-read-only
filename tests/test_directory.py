"""Exercise membership filtering, local discovery and CLI-to-daemon coordination."""

import asyncio
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from telethon import types

from messenger_read_only import directory
from messenger_read_only.cli import parser
from messenger_read_only.config import Settings
from messenger_read_only.db import connect, migrate
from messenger_read_only.events import request_job
from messenger_read_only.ingestion import Inbox
from messenger_read_only.monitor import Monitor


@pytest.fixture
def ledger(tmp_path):
    """Provide two isolated accounts and one registered consumer.

    :param tmp_path: Private database parent.
    :yields: Migrated connection shared by test daemon functions.
    """
    with closing(connect(tmp_path/"db")) as db:
        migrate(db)
        with db:
            db.execute("UPDATE runtime SET heartbeat=unixepoch()")
            db.execute("INSERT INTO accounts(id,identity,state) VALUES ('a',42,'online'),('b',43,'online')")
            db.execute("INSERT INTO consumers VALUES ('reader','digest','live','history','secret')")
        yield db


class Dialogs:
    """Synthetic upstream dialogs, including archive and inaccessible peers."""

    def __init__(self):
        """Seed duplicate titles, public aliases and ineligible dialogs."""
        photo = types.ChatPhotoEmpty()
        self.entities = [
            types.Chat(1,"Новости",photo,2,None,1),
            types.Channel(2,"Новости",photo,None,megagroup=True,username="Moscow",usernames=[
                types.Username("active_alias",active=True),types.Username("expired_alias",active=False)]),
            types.Channel(3,"News",photo,None,broadcast=True,username="other"),
            types.User(4,first_name="Павел",last_name="Фомин",username="pavelafn",access_hash=40),
            types.User(5,bot=True,first_name="Statistics Bot",username="StatsBot",access_hash=50),
            types.Channel(6,"gone",photo,None,broadcast=True,left=True),
            types.Channel(7,"unknown",photo,None,min=True,broadcast=True),
            types.Chat(8,"old",photo,1,None,1,migrated_to=types.InputChannel(2,123)),
            types.ChatForbidden(9,"forbidden"),types.ChannelForbidden(10,123,"hidden"),
            types.Chat(11,"disabled",photo,2,None,1,deactivated=True),
            types.Chat(12,"left",photo,2,None,1,left=True),
            types.User(42,is_self=True,first_name="Saved Messages",access_hash=420),
            types.User(43,deleted=True,first_name="deleted",access_hash=430),
            types.User(44,min=True,first_name="minimal",access_hash=440),
            types.User(45,first_name="unusable"),
            types.UserEmpty(46),
        ]

    async def iter_dialogs(self,folder):
        """Require archive inclusion and optionally fail partway through the scan.

        :param folder: Must be unrestricted.
        :yields: Entity-bearing dialog stubs without message content.
        """
        assert folder is None
        for entity in self.entities:
            if entity is None:
                raise ConnectionError
            yield SimpleNamespace(entity=entity)


@pytest.mark.asyncio
async def test_scoped_search(ledger):
    """Match only the selected account's eligible existing dialogs, including people and bots.

    :param ledger: Test database.
    """
    client = Dialogs()
    await directory.refresh(ledger,"a",client)
    client.entities = []
    await directory.refresh(ledger,"b",client)
    assert directory.search(ledger,"b","Новости")==[]
    assert sorted(item["kind"] for item in directory.search(ledger,"a",None))==["bot","channel","group","private","supergroup"]
    assert len(directory.search(ledger,"a","Вост"))==2
    for query in ("@MOSCOW","Moscow","@ACTIVE_ALIAS","https://t.me/Moscow","t.me/moscow/42?single","https://t.me/c/2/123"):
        assert directory.search(ledger,"a",query)[0]["source_id"]=="-1000000000002"
    for query in ("Павел Фомин","@pavelafn","pavelafn"):
        assert directory.search(ledger,"a",query)[0]["source_id"]=="4"
        assert not directory.search(ledger,"b",query)
    args = parser().parse_args(["source-find","a","@StatsBot"])
    directory.choose(ledger,args.account,args.query,False)
    assert directory.search(ledger,"a","https://t.me/StatsBot")[0]["source_id"]=="5"
    for query in ("@mos","@expired_alias","https://t.me/c/6/11","@unknown"):
        assert not directory.search(ledger,"a",query)
    for query in ("https://t.me/+private","t.me/joinchat/token","https://t.me.evil/name","https://t.me/c/1/0"," "):
        with pytest.raises(directory.DirectoryError):
            directory.search(ledger,"a",query)
    with pytest.raises(SystemExit):
        parser().parse_args(["source-find","--all","test"])
    assert directory.display("title\n\x1b\u202e")=="title???"


@pytest.mark.asyncio
async def test_daemon_registration(ledger,tmp_path):
    """Exercise real ticket polling and signed-ID registration from independent connections.

    :param ledger: Daemon connection.
    :param tmp_path: CLI database parent.
    """
    client = Dialogs()
    await directory.refresh(ledger,"a",client)
    worker = asyncio.create_task(directory.maintain(ledger,"a",client,60))

    def invoke(*args):
        """Run a parsed registration in a separate CLI thread.

        :param args: CLI action and arguments.
        """
        with closing(connect(tmp_path/"db")) as db:
            directory.register(db,parser().parse_args(args))

    try:
        async with asyncio.timeout(14):
            with patch("sys.stdin.isatty",return_value=True),patch("builtins.input",side_effect=["2","yes"]):
                await asyncio.to_thread(invoke,"source-add","a","--find","Новости","--consumer","reader")
            assert tuple(ledger.execute("SELECT * FROM routes").fetchone())==("reader","a","-1000000000002")
            assert directory.search(ledger,"a","@Moscow")[0]["monitored"]
            with patch("sys.stdin.isatty",return_value=True),patch("builtins.input",return_value="yes"):
                await asyncio.to_thread(invoke,"source-add","a","--find","@StatsBot","--consumer","reader")
            await asyncio.to_thread(invoke,"source-add","a","4","Pavel")
            await asyncio.to_thread(invoke,"subscribe","reader","a","4")
            assert {row["source"] for row in ledger.execute("SELECT source FROM routes")}=={"-1000000000002","4","5"}
            await asyncio.to_thread(invoke,"source-add","a","-1","sample")
            client.entities = []
            with pytest.raises(directory.DirectoryError,match="current directory"):
                await asyncio.to_thread(invoke,"subscribe","reader","a","-1")
            assert not ledger.execute("SELECT * FROM active_sources").fetchone()
            assert ledger.execute("SELECT count(*) FROM routes").fetchone()[0]==3
    finally:
        worker.cancel()
        await asyncio.gather(worker,return_exceptions=True)


@pytest.mark.asyncio
async def test_fail_closed(ledger):
    """Reject undiscovered IDs, partial scans, cancelled prompts, stale matches and failed grants.

    :param ledger: Test database.
    """
    client = Dialogs()
    await directory.refresh(ledger,"a",client)
    client.entities = [client.entities[0],None]
    with pytest.raises(ConnectionError):
        await directory.refresh(ledger,"a",client)
    assert len(directory.search(ledger,"a",None))==5
    args = parser().parse_args(["source-add","a","--find","@other","--consumer","missing"])
    with patch("sys.stdin.isatty",return_value=True),patch.object(directory,"request_refresh") as check:
        with patch("builtins.input",return_value=""):
            with pytest.raises(directory.DirectoryError,match="Cancelled"):
                directory.register(ledger,args)
        check.assert_not_called()
        with patch("builtins.input",return_value="y"):
            with pytest.raises(directory.DirectoryError,match="Unknown consumer"):
                directory.register(ledger,args)
            def rename(db,account):
                """Change the selected title between confirmation and validation.

                :param db: CLI ledger.
                :param account: Selected account.
                """
                with db:
                    db.execute("UPDATE directory SET title='changed' WHERE account=?",(account,))

            check.side_effect = rename
            with pytest.raises(directory.DirectoryError,match="changed"):
                directory.register(ledger,args)
        for value in ("45","-1000000000006","-999"):
            with pytest.raises(directory.DirectoryError,match="current directory"):
                directory.register(ledger,parser().parse_args(["source-add","a",value,"label"]))
    assert not ledger.execute("SELECT * FROM sources").fetchone()
    with ledger:
        ledger.execute("UPDATE runtime SET heartbeat=NULL")
    with pytest.raises(directory.DirectoryError,match="unavailable"):
        directory.request_refresh(ledger,"a")


@pytest.mark.asyncio
async def test_departure(ledger):
    """Invalidate a racing refresh and deny live, backfill and cold-media access after departure.

    :param ledger: Test database.
    """
    client = Dialogs()
    await directory.refresh(ledger,"a",client)
    with ledger:
        ledger.execute("INSERT INTO sources VALUES ('a','-1','sample')")
        ledger.execute("INSERT INTO routes VALUES ('reader','a','-1')")
    request_job(ledger,"reader","a","-1",1,"key")
    inbox = Inbox(ledger,"a")
    update = types.UpdateShortChatMessage(1,42,1,"test",1,1,None)
    directory.revoke(ledger,"a",[],[types.UpdateChatParticipantDelete(1,43,1)],42)
    assert inbox.relevant(update)

    async def racing(folder):
        """Simulate removal after a stale dialog was read but before publication.

        :param folder: Unrestricted archive selection.
        :yields: One previously valid dialog.
        """
        yield SimpleNamespace(entity=client.entities[0])
        directory.revoke(ledger,"a",[],[types.UpdateChatParticipantDelete(1,42,1)],42)

    assert not await directory.refresh(ledger,"a",SimpleNamespace(iter_dialogs=racing))
    assert not inbox.relevant(update)
    monitor = Monitor(None,ledger)
    monitor.clients["a"] = object()
    await monitor.scan(ledger.execute("SELECT * FROM jobs").fetchone())
    assert ledger.execute("SELECT failure FROM jobs").fetchone()[0]=="source_unavailable"
    with pytest.raises(FileNotFoundError):
        await monitor.fetch(dict(account="a",source="-1"),None)


def test_interval(tmp_path):
    """Reject nonpositive refresh periods and honor configured minutes.

    :param tmp_path: Disposable operator configuration.
    """
    ini = tmp_path/"settings.ini"
    ini.write_text(f"[storage]\nstate={tmp_path/'state'}\ncache={tmp_path/'cache'}\n[account]\napi_hash_file={tmp_path/'hash.secret'}\n")
    assert Settings(ini).directory_refresh_minutes==60
    ini.write_text(ini.read_text()+"directory_refresh_minutes=3")
    assert Settings(ini).directory_refresh_minutes==3
    ini.write_text(ini.read_text().replace("minutes=3","minutes=0"))
    with pytest.raises(ValueError):
        Settings(ini)
