"""Exercise one-time imports through native Telegram filter objects and real SQLite state."""

import asyncio
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from telethon import errors, functions, types

from messenger_read_only import cli, directory, folder_cli
from messenger_read_only.db import connect, migrate
from messenger_read_only.monitor import Monitor
from messenger_read_only.upstream import PolicyDenied, ReadClient


class Account:
    """Supply overlapping peer IDs, shared pins and dynamic filters without a network."""

    def __init__(self):
        """Initialize ordered entities, editable native filters and a notification read counter."""
        photo = types.ChatPhotoEmpty()
        self.entities = [
            types.User(7,first_name="Alice",contact=True,access_hash=4),
            types.User(8,first_name="Bob",access_hash=5),
            types.User(9,first_name="Bot",bot=True,access_hash=6),
            types.Chat(7,"Group",photo,2,None,1),
            types.Channel(7,"News",photo,None,broadcast=True),
            types.Channel(8,"Forum",photo,None,megagroup=True),
            types.User(10,is_self=True,access_hash=2)]
        title = types.TextWithEntities("Новости 📰",[])
        self.rules = [
            types.DialogFilterDefault(),
            types.DialogFilter(2,title,[types.InputPeerChannel(7,1)],[types.InputPeerUser(7,4)],
                               [types.InputPeerUser(8,5)],groups=True,non_contacts=True,bots=True),
            types.DialogFilterChatlist(3,title,[],[types.InputPeerChat(7),types.InputPeerChannel(7,1)]),
            types.DialogFilter(4,types.TextWithEntities("Dynamic",[]),[],[],[],contacts=True,non_contacts=True,
                               groups=True,broadcasts=True,bots=True,exclude_read=True,exclude_archived=True,exclude_muted=True)]
        self.calls = []

    async def __call__(self,request):
        """Return the native filter list or muted category defaults.

        :param request: Exactly one allowed folder-related RPC.
        """
        self.calls.append(type(request))
        if isinstance(request,functions.messages.GetDialogFiltersRequest):
            return types.messages.DialogFilters(self.rules)
        assert isinstance(request,functions.account.GetNotifySettingsRequest)
        return types.PeerNotifySettings(mute_until=datetime(2037,1,1,tzinfo=timezone.utc))

    async def iter_dialogs(self,folder):
        """Yield eligible and self peers with varied archive, read and override states.

        :param folder: Must include active and archived dialogs.
        """
        assert folder is None
        for i,entity in enumerate(self.entities):
            override = datetime(1970,1,1,tzinfo=timezone.utc) if i==0 else None
            yield SimpleNamespace(entity=entity,dialog=SimpleNamespace(
                folder_id=1 if i==4 else None,unread_count=int(i not in (0,2)),
                unread_mark=i==0,unread_mentions_count=int(i in (3,4)),
                notify_settings=types.PeerNotifySettings(mute_until=override)))


@pytest.fixture
def account(tmp_path):
    """Publish an isolated snapshot and make preview and commit use independent database connections.

    :param tmp_path: Temporary CLI configuration and ledger root.
    :yields: Daemon ledger, editable client and CLI invocation helper.
    """
    config = tmp_path/"settings.ini"
    state = tmp_path/"state"
    state.mkdir()
    config.write_text(f"[storage]\nstate={state}\ncache={tmp_path/'cache'}\n[account]\napi_hash_file={tmp_path/'secret'}\n")
    with closing(connect(state/"state.sqlite3")) as db:
        migrate(db)
        with db:
            db.execute("UPDATE runtime SET heartbeat=unixepoch()")
            db.execute("INSERT INTO accounts(id,identity,state) VALUES ('a',42,'online'),('b',43,'online')")
        client = Account()
        asyncio.run(directory.refresh(db,"a",client))

        def invoke(*args):
            """Run the real CLI with arguments following the test configuration path.

            :param args: Command name followed by operands and flags.
            :returns: Process exit code.
            """
            with patch("sys.argv",["mro","--config",str(config),*args]):
                return cli.main()
        yield db,client,invoke


def test_membership(account,capsys):
    """Verify pinned ordering, scopes, dynamic defaults, offline warnings and duplicate titles.

    :param account: Published daemon fixture.
    :param capsys: CLI output capture.
    """
    db,client,invoke = account
    assert client.calls.count(functions.account.GetNotifySettingsRequest)==2
    assert [r["source_id"] for r in directory.folder_matches(db,"a","2")[2]]==["-1000000000007","7","9","-7","-1000000000008"]
    assert [r["source_id"] for r in directory.folder_matches(db,"a","dynamic")[2]]==["7","-7"]
    assert invoke("folder-list","a")==0
    assert "Новости 📰" in capsys.readouterr().out
    assert invoke("source-find","a","--folder","Новости 📰")==1
    assert "Ambiguous" in capsys.readouterr().err
    assert invoke("source-find","a","News","--folder","3")==0
    output = capsys.readouterr().out
    assert "News" in output and "Group" not in output
    assert invoke("folder-list","b")==1
    with db:
        db.execute("UPDATE accounts SET state='offline'")
    assert invoke("source-find","a","--folder","3")==0
    assert "WARNING" in capsys.readouterr().err
    assert invoke("source-add","a","--folder","3","--expect-title","Новости 📰","--all","--yes")==1


def test_import(account):
    """Confirm selected and all imports preserve labels, pauses, scope and grants.

    :param account: CLI fixture with a separate daemon connection.
    """
    db,client,invoke = account
    with db:
        db.execute("INSERT INTO sources VALUES ('a','7','custom'),('a','9','paused'),('b','-7','other')")
        db.execute("INSERT INTO disabled_sources VALUES ('a','9')")

    def publish(connection,label):
        """Publish the fresh snapshot while CLI waits without holding locks.

        :param connection: Separate idle CLI connection.
        :param label: Requested account.
        """
        assert not connection.in_transaction
        asyncio.run(directory.refresh(db,label,client))

    with patch.object(directory,"request_refresh",side_effect=publish) as refresh, patch("sys.stdin.isatty",return_value=True):
        with patch("builtins.input",side_effect=["1,1-3","n"]):
            assert invoke("source-add","a","--folder","2")==1
        refresh.assert_not_called()
        with patch("builtins.input",side_effect=["1,1-3","yes"]):
            assert invoke("source-add","a","--folder","2")==0
        assert db.execute("SELECT count(*) FROM sources").fetchone()[0]==4
        assert invoke("source-add","a","--folder","2","--expect-title","Новости 📰","--all","--yes")==0
        assert invoke("source-add","a","--folder","3","--expect-title","Новости 📰","--all","--yes")==0
        assert refresh.call_count==3
    assert db.execute("SELECT count(*) FROM sources").fetchone()[0]==6
    assert db.execute("SELECT label FROM sources WHERE source='7'").fetchone()[0]=="custom"
    assert db.execute("SELECT source FROM disabled_sources").fetchone()[0]=="9"
    assert not db.execute("SELECT * FROM routes").fetchall()
    client.rules = []
    asyncio.run(directory.refresh(db,"a",client))
    assert db.execute("SELECT count(*) FROM sources").fetchone()[0]==6


def test_race_and_rollback(account):
    """Reject stale previews, ignore arrivals and roll back an interrupted write.

    :param account: CLI fixture with mutable upstream state.
    """
    db,client,invoke = account
    selected = directory.folder_matches(db,"a","3")[2]
    client.rules[2].include_peers.pop()
    asyncio.run(directory.refresh(db,"a",client))
    with patch.object(directory,"request_refresh"):
        with pytest.raises(directory.DirectoryError):
            directory.register_folder(db,"a",3,selected)
        client.rules[2].include_peers.extend([types.InputPeerChannel(7,1),types.InputPeerUser(8,5)])
        asyncio.run(directory.refresh(db,"a",client))
        with db:
            db.execute("CREATE TRIGGER fail BEFORE INSERT ON sources WHEN NEW.source='-1000000000007' BEGIN SELECT RAISE(ABORT,'stop'); END")
        with pytest.raises(sqlite3.IntegrityError):
            directory.register_folder(db,"a",3,selected)
        assert not db.execute("SELECT * FROM sources").fetchall()
        with db:
            db.execute("DROP TRIGGER fail")
        assert directory.register_folder(db,"a",3,selected)==(2,0,0,0)
        assert not db.execute("SELECT * FROM sources WHERE source='8'").fetchall()
        assert invoke("source-add","a","--folder","3","--yes")==1
        assert invoke("source-add","a","--folder","3","--consumer","reader")==1


def test_incomplete(account):
    """Refuse incomplete filters without losing eligible dialogs or other healthy folders.

    :param account: CLI fixture with mutable upstream state.
    """
    db,client,invoke = account
    client.rules[1].include_peers.append(types.InputPeerEmpty())
    asyncio.run(directory.refresh(db,"a",client))
    assert invoke("source-find","a","--folder","2")==1
    assert invoke("source-find","a","--folder","3")==0
    with patch.object(Account,"__call__",side_effect=ConnectionError):
        asyncio.run(directory.refresh(db,"a",client))
    assert invoke("folder-list","a")==1
    assert len(directory.search(db,"a",None))==6


def test_selection():
    """Reject malformed or oversized ranges before expansion and collapse overlapping choices."""
    for value in ("","0","-1","1,","3-2","1-999999999","4","x"):
        with pytest.raises(directory.DirectoryError):
            folder_cli.selection(value,3)
    assert folder_cli.selection("1,2-3,2",3)==folder_cli.selection("all",3)=={1,2,3}


@pytest.mark.asyncio
async def test_guard():
    """Accept metadata reads only and deny peer notification reads and folder mutations."""
    guard = SimpleNamespace(_exports={},_login_methods=set())
    ReadClient._check(guard,functions.messages.GetDialogFiltersRequest())
    for scope in (types.InputNotifyUsers,types.InputNotifyChats,types.InputNotifyBroadcasts):
        ReadClient._check(guard,functions.account.GetNotifySettingsRequest(scope()))
    with pytest.raises(PolicyDenied):
        ReadClient._check(guard,functions.account.GetNotifySettingsRequest(types.InputNotifyPeer(types.InputPeerSelf())))
    with pytest.raises(PolicyDenied):
        ReadClient._check(guard,functions.messages.UpdateDialogFilterRequest(2))


@pytest.mark.parametrize("change",["reused","ambiguous","missing","numeric"])
@pytest.mark.parametrize("interactive",[False,True])
def test_folder_identity(account,change,interactive):
    """F01. Bind a title to its previewed ID while allowing ID-based imports across renames.

    :param account: Separate CLI and daemon ledger connections.
    :param change: Title reassignment, collision, disappearance or explicit ID selector.
    :param interactive: Whether to confirm a visible selection instead of unattended import.
    """
    db,client,invoke = account
    other,target = client.rules[1:3]
    other.title = types.TextWithEntities("Other",[])
    target.title = types.TextWithEntities("Target",[])
    asyncio.run(directory.refresh(db,"a",client))
    if change!="ambiguous":
        target.title = types.TextWithEntities("Personal",[])
    if change in ("reused","ambiguous"):
        other.title = types.TextWithEntities("TARGET",[])
    selector = "3" if change=="numeric" else "target"
    flags = ["--all"] if interactive else ["--all","--yes"]
    if not interactive and change=="numeric":
        flags.extend(["--expect-title","Target"])
    with (patch.object(directory,"request_refresh",side_effect=lambda *_: asyncio.run(directory.refresh(db,"a",client))),
          patch("sys.stdin.isatty",return_value=True),patch("builtins.input",return_value="y")):
        code = invoke("source-add","a","--folder",selector,*flags)
    accepted = interactive and change=="numeric"
    assert code==(0 if accepted else 1)
    assert db.execute("SELECT count(*) FROM sources").fetchone()[0]==(2 if accepted else 0)


@pytest.mark.parametrize("notification",[False,True])
@pytest.mark.parametrize("failure",[errors.AuthKeyUnregisteredError,errors.AuthKeyDuplicatedError,PolicyDenied,
                                    errors.FloodWaitError,errors.FloodPremiumWaitError])
def test_supervised_errors(account,notification,failure):
    """F02 and F08. Fail the ticket and distinguish local policy denials from authentication failures.

    :param account: Published directory and guarded CLI fixture.
    :param notification: Fail the inherited setting read or the initial folder RPC.
    :param failure: Exception type handled by the account supervisor.
    """
    db,client,_ = account
    with db:
        db.execute("UPDATE directory_state SET requested=requested+1")
    before = tuple(db.execute("SELECT * FROM directory_state").fetchone())
    replies = [types.messages.DialogFilters(client.rules)] if notification else []
    request = functions.messages.GetDialogFiltersRequest()
    limited = issubclass(failure,errors.FloodError)
    error = failure(request,capture=37) if limited else failure(request)
    replies.append(error)
    with patch.object(Account,"__call__",side_effect=replies),pytest.raises(failure):
        asyncio.run(directory.refresh(db,"a",client))
    assert tuple(db.execute("SELECT * FROM directory_state").fetchone())==before
    assert directory.folder_matches(db,"a","3")[2]
    monitor = Monitor(None,db)
    with (patch.object(monitor,"account",side_effect=error),
          patch("asyncio.sleep",side_effect=asyncio.CancelledError) as sleep,
          pytest.raises(asyncio.CancelledError)):
        asyncio.run(monitor.supervise("a"))
    sleep.assert_awaited_once_with(37 if limited else 300)
    expected = "policy_denied" if failure is PolicyDenied else "rate_limited" if limited else "reauthorization_required"
    assert db.execute("SELECT state FROM accounts WHERE id='a'").fetchone()[0]==expected


@pytest.mark.parametrize("cached",["empty","registered","partial"])
@pytest.mark.parametrize("interactive",[False,True])
def test_new_arrivals(account,cached,interactive):
    """F03. Check apparent no-ops and unattended imports, preserving interactive preview boundaries.

    :param account: Published directory and CLI.
    :param cached: Initial folder content and local registration state.
    :param interactive: Whether a human must confirm the displayed batch.
    """
    db,client,invoke = account
    peers = client.rules[2].include_peers
    if cached=="empty":
        peers.clear()
        asyncio.run(directory.refresh(db,"a",client))
    elif cached=="registered":
        with db:
            db.execute("INSERT INTO sources VALUES ('a','-7','custom'),('a','-1000000000007','other')")
    peers.append(types.InputPeerUser(8,5))
    flags = ["--all"] if interactive else ["--all","--yes","--expect-title","Новости 📰"]
    with (patch.object(directory,"request_refresh",side_effect=lambda *_: asyncio.run(directory.refresh(db,"a",client))) as refresh,
          patch("sys.stdin.isatty",return_value=True),patch("builtins.input",return_value="y")):
        assert invoke("source-add","a","--folder","3",*flags)==0
        assert refresh.call_count==(2 if interactive and cached!="partial" else 1)
    added = db.execute("SELECT 1 FROM sources WHERE source='8'").fetchone()
    assert bool(added)==(not interactive or cached!="partial")


def test_slow_defaults(account):
    """F04. A stalled category cannot erase independent folders before or after it.

    :param account: Synthetic mixed rules with an inherited notification lookup.
    """
    db,client,invoke = account
    original = Account.__call__
    client.rules.insert(2,client.rules.pop())

    async def delayed(self,request):
        """Hang only notification reads until the resolver cancels them.

        :param self: Synthetic account.
        :param request: Native filter or notification RPC.
        :returns: Unmodified folder list for metadata requests.
        """
        if isinstance(request,functions.account.GetNotifySettingsRequest):
            await asyncio.Event().wait()
        return await original(self,request)

    with patch.object(Account,"__call__",delayed):
        asyncio.run(asyncio.wait_for(directory.refresh(db,"a",client),timeout=10))
    assert invoke("source-find","a","--folder","2")==0
    assert invoke("source-find","a","--folder","4")==1
    assert invoke("source-find","a","--folder","3")==0


def test_recycled_id(account,capsys):
    """F05. Reject a reused ID despite a successful refresh, including subsequent cached retries.

    :param account: Isolated account and CLI.
    :param capsys: Captured operator diagnostics.
    """
    db,client,invoke = account
    client.rules[2] = types.DialogFilterChatlist(3,types.TextWithEntities("Personal",[]),[],[types.InputPeerUser(8,5)])
    command = ("source-add","a","--folder","3","--all","--yes")
    with patch.object(directory,"request_refresh",side_effect=lambda *_: asyncio.run(directory.refresh(db,"a",client))) as refresh:
        assert invoke(*command)==1
        assert "--expect-title" in capsys.readouterr().err
        refresh.assert_not_called()
        for _ in range(2):
            assert invoke(*command,"--expect-title","Новости 📰")==1
        assert not db.execute("SELECT * FROM sources").fetchall()
        assert invoke(*command,"--expect-title","Personal")==0
        assert db.execute("SELECT source FROM sources").fetchone()[0]=="8"


def test_title_changes_during_commit(account):
    """F05. Check the unattended title again inside the writer transaction.

    :param account: Published synthetic directory.
    """
    db,client,_ = account
    items = directory.folder_matches(db,"a","3")[2]
    client.rules[2].title = types.TextWithEntities("Renamed",[])
    asyncio.run(directory.refresh(db,"a",client))
    with pytest.raises(directory.DirectoryError):
        directory.register_folder(db,"a",3,items,refreshed=True,expected_title="Новости 📰")
    assert not db.execute("SELECT * FROM sources").fetchall()


@pytest.mark.parametrize("condition",["absent","unavailable","incomplete","reassigned","ambiguous","persistent"])
def test_recover_folder_cache(account,condition):
    """F07. Retry transient cache failures once, preserving known IDs and refusing ambiguity.

    :param account: Temporary database and mock daemon.
    :param condition: Initial cache state or upstream change during the retry.
    """
    db,client,invoke = account
    target = client.rules[2]
    title = types.TextWithEntities("Work",[])
    if condition!="absent":
        target.title = title
    if condition=="ambiguous":
        client.rules[1].title = title
    if condition in ("incomplete","reassigned"):
        target.include_peers.append(types.InputPeerEmpty())
    asyncio.run(directory.refresh(db,"a",client))
    if condition=="unavailable":
        with patch.object(Account,"__call__",side_effect=ConnectionError):
            asyncio.run(directory.refresh(db,"a",client))
    if condition in ("incomplete","reassigned"):
        target.include_peers.pop()
    if condition=="absent":
        target.title = title
    if condition=="reassigned":
        client.rules[1].title,target.title = title,types.TextWithEntities("Other",[])
    if condition=="persistent":
        client.rules.remove(target)
    with patch.object(directory,"request_refresh",side_effect=lambda *_: asyncio.run(directory.refresh(db,"a",client))) as refresh:
        code = invoke("source-add","a","--folder","Work","--all","--yes")
    success = condition in ("absent","unavailable","incomplete")
    assert code==(0 if success else 1)
    assert refresh.call_count==(0 if condition=="ambiguous" else 1)
    assert db.execute("SELECT count(*) FROM sources").fetchone()[0]==(2 if success else 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("during_refresh",[False,True])
async def test_missing_key_isolation(account,during_refresh):
    """F06. A missing session key cannot take down the other supervised account.

    :param account: Online account pair and synthetic dialogs.
    :param during_refresh: Raise from the folder transport or directly during connection setup.
    """
    db,client,_ = account
    monitor = Monitor(None,db)
    healthy = asyncio.Event()
    started = asyncio.Event()

    async def worker(label):
        """Hold one worker online while the other loses its authorization key.

        :param label: Local account name.
        """
        if label=="b":
            healthy.set()
            try:
                await asyncio.Event().wait()
            finally:
                healthy.clear()
        await healthy.wait()
        started.set()
        if during_refresh:
            await directory.refresh(db,label,client)
        raise errors.AuthKeyNotFound()

    with patch.object(monitor,"account",side_effect=worker),patch.object(Account,"__call__",side_effect=errors.AuthKeyNotFound()):
        task = asyncio.create_task(monitor.run())
        try:
            await asyncio.wait_for(started.wait(),2)
            async with asyncio.timeout(2):
                while not task.done() and db.execute("SELECT state FROM accounts WHERE id='a'").fetchone()[0]=="online":
                    await asyncio.sleep(0)
            assert not task.done() and healthy.is_set()
            assert db.execute("SELECT state FROM accounts WHERE id='a'").fetchone()[0]=="auth_key_unavailable"
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)


def test_key_retry_delay(account):
    """F06. Retry temporary key loss after 30 seconds without replacing the session generation.

    :param account: Two-account test ledger.
    """
    db,_,_ = account
    monitor = Monitor(None,db)
    with (patch.object(monitor,"account",side_effect=errors.AuthKeyNotFound()),
          patch("asyncio.sleep",side_effect=asyncio.CancelledError) as sleep,
          pytest.raises(asyncio.CancelledError)):
        asyncio.run(monitor.supervise("a"))
    sleep.assert_awaited_once_with(30)
    assert tuple(db.execute("SELECT state,session_generation FROM accounts WHERE id='a'").fetchone())==("auth_key_unavailable",None)


def test_decline_numeric_rename(account):
    """F05. A second prompt for a changed title permits cancellation without writes.

    :param account: Cached folder and independently editable upstream result.
    """
    db,client,invoke = account
    client.rules[2].title = types.TextWithEntities("Changed",[])
    with (patch.object(directory,"request_refresh",side_effect=lambda *_: asyncio.run(directory.refresh(db,"a",client))),
          patch("sys.stdin.isatty",return_value=True),patch("builtins.input",side_effect=["yes","n"]) as prompt):
        assert invoke("source-add","a","--folder","3","--all")==1
        assert prompt.call_count==2
    assert not db.execute("SELECT * FROM sources").fetchall()


@pytest.fixture
def recipients(account):
    """Seed two consumers, an existing grant, a pause and a second account with overlapping IDs.

    :param account: Independent operator and daemon fixture.
    :yields: Ledger, editable Telegram client, CLI caller and observed refresh requests.
    """
    db,client,invoke = account
    client.rules[1].title = types.TextWithEntities("News",[])
    asyncio.run(directory.refresh(db,"a",client))
    asyncio.run(directory.refresh(db,"b",client))
    with db:
        db.execute("INSERT INTO consumers VALUES ('reader','one','live','history','secret'),('other','two','live','history','secret')")
        db.execute("INSERT INTO sources VALUES ('a','7','custom'),('a','9','paused'),('a','-7','group'),('a','-1000000000008','forum'),('b','7','separate')")
        db.execute("INSERT INTO disabled_sources VALUES ('a','9')")
        db.execute("INSERT INTO routes VALUES ('reader','a','-7'),('other','a','7'),('reader','b','7')")

    def publish(connection,label):
        """Refresh from another connection to catch locks held across network waits.

        :param connection: Idle CLI connection.
        :param label: Requested account only.
        """
        assert not connection.in_transaction
        asyncio.run(directory.refresh(db,label,client))

    with patch.object(directory,"request_refresh",side_effect=publish) as calls:
        yield db,client,invoke,calls


def reader_sources(db):
    """Collect the reader's durable grants on the first account.

    :param db: Test ledger.
    :returns: Set of signed source ID strings.
    """
    return {row[0] for row in db.execute("SELECT source FROM routes WHERE account='a' AND consumer='reader'")}


@pytest.mark.parametrize("combined",[False,True])
@pytest.mark.parametrize("mode",["selected","all","unattended"])
def test_folder_grants(recipients,combined,mode,capsys):
    """Verify scope, precise selection, duplicates, existing grants and labels in both workflows.

    :param recipients: Mixed registration and consumer fixture.
    :param combined: Register missing sources as part of the grant.
    :param mode: Interactive range, confirmed all or explicit unattended selection.
    :param capsys: Capture table and confirmation output.
    """
    db,_,invoke,calls = recipients
    command = ["source-add","a","--consumer","reader"] if combined else ["subscribe","reader","a"]
    if mode=="unattended":
        command += ["--folder","2","--expect-title","News","--all","--yes"]
    else:
        command += ["--folder","news"]
        if mode=="all":
            command.append("--all")
    answers = ["1-3,2,4","y"] if mode=="selected" else ["y"] if mode=="all" else []
    with patch("sys.stdin.isatty",return_value=mode!="unattended"),patch("builtins.input",side_effect=answers) as prompts:
        assert invoke(*command)==0
        if mode!="unattended":
            assert "reader" in prompts.call_args.args[0]
    assert calls.call_count==1
    output = capsys.readouterr().out
    assert all(word in output for word in ("SUBSCRIBED","DISABLED","REGISTERED","NEW","reader"))
    expected = {"7","-7"}
    if combined:
        expected.add("-1000000000007")
    if mode!="selected":
        expected.add("-1000000000008")
    assert reader_sources(db)==expected
    assert db.execute("SELECT label FROM sources WHERE account='a' AND source='7'").fetchone()[0]=="custom"
    assert db.execute("SELECT count(*) FROM sources").fetchone()[0]==5+int(combined)
    assert {tuple(row) for row in db.execute("SELECT * FROM routes WHERE account!='a' OR consumer!='reader'")}=={("reader","b","7"),("other","a","7")}
    assert tuple(db.execute("SELECT * FROM disabled_sources").fetchone())==("a","9")
    assert not db.execute("SELECT * FROM jobs").fetchall()
    if mode=="unattended":
        assert invoke(*command)==0
        assert calls.call_count==2 and reader_sources(db)==expected


@pytest.mark.parametrize("combined",[False,True])
def test_grant_cancel_and_rollback(recipients,combined):
    """Rollback the entire batch on grant failure, including newly inserted sources.

    :param recipients: Existing grants must survive each attempt.
    :param combined: Also exercise registration in the transaction.
    """
    db,_,invoke,calls = recipients
    command = ["source-add","a","--consumer","reader"] if combined else ["subscribe","reader","a"]
    command += ["--folder","2","--all"]
    with patch("sys.stdin.isatty",return_value=True),patch("builtins.input",return_value="n"):
        assert invoke(*command)==1
    calls.assert_not_called()
    with db:
        db.execute("CREATE TRIGGER stop_grant BEFORE INSERT ON routes WHEN NEW.source='-1000000000008' BEGIN SELECT RAISE(ABORT,'stop'); END")
    assert invoke(*command,"--yes","--expect-title","News")==1
    assert calls.call_count==1
    assert reader_sources(db)=={"-7"}
    assert db.execute("SELECT count(*) FROM sources").fetchone()[0]==5


@pytest.mark.parametrize("change",["pause","already_granted","departure","consumer_removed"])
def test_grant_races(recipients,change):
    """Recheck eligibility and the recipient under the writer lock after selection.

    :param recipients: Separate CLI and daemon with mixed membership.
    :param change: Concurrent pause, grant, departure or removal of an initially valid recipient.
    """
    db,client,invoke,calls = recipients
    with db:
        db.execute("INSERT INTO consumers VALUES ('third','three','live','history','secret')")
    publish = calls.side_effect

    def race(connection,label):
        """Change state immediately before the confirmed batch reads the refreshed directory.

        :param connection: Unlocked CLI connection.
        :param label: Selected account.
        """
        with db:
            if change=="pause":
                db.execute("INSERT INTO disabled_sources VALUES ('a','7')")
            elif change=="already_granted":
                db.execute("INSERT INTO routes VALUES ('third','a','7')")
            elif change=="departure":
                client.entities[0].deleted = True
            else:
                db.execute("DELETE FROM consumers WHERE id='third'")
        publish(connection,label)

    calls.side_effect = race
    with patch("sys.stdin.isatty",return_value=True),patch("builtins.input",return_value="y"):
        code = invoke("source-add","a","--folder","News","--all","--consumer","third")
    granted = {row[0] for row in db.execute("SELECT source FROM routes WHERE consumer='third'")}
    if change in ("departure","consumer_removed"):
        assert code==1 and not granted
        assert db.execute("SELECT count(*) FROM sources").fetchone()[0]==5
    else:
        assert code==0 and len(granted)==(3 if change=="pause" else 4)
        assert ("7" in granted)==(change=="already_granted")


def test_subscription_guards(recipients):
    """Reject unsafe selectors and retain legacy single-source subscription.

    :param recipients: CLI fixture with one known registered consumer.
    """
    db,client,invoke,calls = recipients
    for args in ((),("7","--folder","News"),("--folder","2","--all","--yes"),
                 ("--folder","News","--yes"),("7","--all")):
        assert invoke("subscribe","reader","a",*args)==1
    assert invoke("subscribe","missing","a","--folder","2","--expect-title","News","--all","--yes")==1
    calls.assert_not_called()
    assert invoke("subscribe","reader","a","--folder","2","--expect-title","Wrong","--all","--yes")==1
    assert reader_sources(db)=={"-7"}
    assert invoke("subscribe","reader","a","7")==0
    assert reader_sources(db)=={"-7","7"}
    client.rules = []
    asyncio.run(directory.refresh(db,"a",client))
    assert reader_sources(db)=={"-7","7"}


def test_recovered_identity_and_display(recipients,capsys):
    """Reject reassigned names across failed folder discovery and ambiguous terminal titles.

    :param recipients: Scoped operator fixture.
    :param capsys: Captured safe terminal text.
    """
    db,client,invoke,calls = recipients
    with patch.object(Account,"__call__",side_effect=ConnectionError):
        asyncio.run(directory.refresh(db,"a",client))
    assert invoke("folder-list","a")==1
    assert not db.execute("SELECT 1 FROM directory_folder_members WHERE account='a'").fetchone()
    client.rules[1].title,client.rules[2].title = client.rules[2].title,client.rules[1].title
    with patch("sys.stdin.isatty",return_value=True),patch("builtins.input",return_value="y"):
        assert invoke("subscribe","reader","a","--folder","News","--all")==1
    assert calls.call_count==1
    client.rules[1].title = types.TextWithEntities("X\u202e",[])
    client.rules[2].title = types.TextWithEntities("X?",[])
    client.rules[3].title = types.TextWithEntities("Team 👩‍💻",[])
    asyncio.run(directory.refresh(db,"a",client))
    assert invoke("folder-list","a")==0
    output = capsys.readouterr().out
    assert "Team 👩‍💻" in output and "\u202e" not in output
    assert invoke("source-find","a","--folder","X?")==1
    assert "Ambiguous" in capsys.readouterr().err
    assert reader_sources(db)=={"-7"}


@pytest.mark.parametrize("combined",[False,True])
def test_unattended_grant_retries(recipients,combined):
    """F09. Never follow a reassigned name across failed discovery or successive invocations.

    :param recipients: Existing reader grant on the original account.
    :param combined: Exercise source creation as well as subscription.
    """
    db,client,invoke,calls = recipients
    command = ["source-add","a","--consumer","reader"] if combined else ["subscribe","reader","a"]
    with patch.object(Account,"__call__",side_effect=ConnectionError):
        asyncio.run(directory.refresh(db,"a",client))
    client.rules[1].title,client.rules[2].title = client.rules[2].title,client.rules[1].title
    client.rules[2].include_peers = [types.InputPeerUser(7,4),types.InputPeerUser(8,5)]
    for _ in range(2):
        assert invoke(*command,"--folder","News","--all","--yes")==1
    calls.assert_not_called()
    for _ in range(2):
        assert invoke(*command,"--folder","2","--expect-title","News","--all","--yes")==1
    assert calls.call_count==2
    assert reader_sources(db)=={"-7"}
    assert db.execute("SELECT count(*) FROM sources").fetchone()[0]==5
    with pytest.raises(directory.DirectoryError,match="Unattended"):
        directory.register_folder(db,"a",3,directory.folder_matches(db,"a","3")[2],
                                  consumer="reader",refreshed=True,allow_new=combined)


def test_unambiguous_emoji_and_normalized_name(recipients):
    """F11. Accept unique canonical names and distinguish joined emoji from literal question marks.

    :param recipients: Independent directory publisher and reader.
    """
    db,client,_,_ = recipients
    names = ("Team 👩‍💻","Team 👩?💻","Cafe\u0301")
    for rule,title in zip(client.rules[1:],names,strict=True):
        rule.title = types.TextWithEntities(title,[])
    asyncio.run(directory.refresh(db,"a",client))
    for identifier,name in enumerate((*names[:2],"CAFÉ"),2):
        assert directory.folder_matches(db,"a",name)[1]["folder_id"]==identifier
    with pytest.raises(directory.DirectoryError):
        directory.folder_matches(db,"a","Team 👩💻")


@pytest.mark.parametrize("first,second",[
    pytest.param("N\u180bews","News",id="mongolian-U180B"),
    pytest.param("N\u180cews","News",id="mongolian-U180C"),
    pytest.param("N\u180dews","News",id="mongolian-U180D"),
    pytest.param("N\u180fews","News",id="mongolian-U180F"),
    ("Cafe\u0301","Café"),("N\u200dews","News"),("N\u200bews","News"),
    ("N\ufe0fews","News"),("N\u2060ews","News"),("N\u200cews","News")])
def test_unicode_folder_collision(recipients,first,second,capsys):
    """F11. Reject both spellings of ambiguous titles but permit exact pinned identities.

    :param recipients: Two folders sharing one operator account.
    :param first: Decomposed or invisibly modified spelling.
    :param second: Visually equivalent spelling.
    :param capsys: Captured diagnostics.
    """
    db,client,invoke,calls = recipients
    client.rules[1].title = types.TextWithEntities(first,[])
    client.rules[2].title = types.TextWithEntities(second,[])
    asyncio.run(directory.refresh(db,"a",client))
    with patch("sys.stdin.isatty",return_value=True),patch("builtins.input",return_value="y") as prompt:
        for title in (first,second):
            assert invoke("subscribe","reader","a","--folder",title,"--all")==1
            assert "Ambiguous" in capsys.readouterr().err
        prompt.assert_not_called()
    calls.assert_not_called()
    assert reader_sources(db)=={"-7"}
    assert invoke("subscribe","reader","a","--folder","2","--expect-title",second,"--all","--yes")==1
    assert invoke("subscribe","reader","a","--folder","2","--expect-title",first,"--all","--yes")==0


@pytest.mark.parametrize("args",[
    ["source-add","a","--folder","2","--consumer","reader","--consumer=other","--expect-title","News"],
    ["source-add","a","--folder","3","--folder=2","--expect-title","News"],
    ["subscribe","reader","a","--folder=3","--folder","2","--expect-title","News"],
    ["subscribe","reader","a","--folder","2","--expect-title=Other","--expect-title","News"],
    ["source-add","a","--folder","2","--expect-title","News","--expect-title","News"],
    ["source-find","a","--folder","3","--folder","2"]])
def test_duplicate_selectors(recipients,args,capsys):
    """F12. Reject repeated selectors at parse time before CLI execution or refresh.

    :param recipients: Instrumented operator fixture.
    :param args: Conflicting or repeated options, including equals syntax.
    :param capsys: Captured parser diagnostic.
    """
    _,_,invoke,calls = recipients
    flags = [] if args[0]=="source-find" else ["--all","--yes"]
    with patch.object(cli,"run") as run,pytest.raises(SystemExit) as exc:
        invoke(*args,*flags)
    assert exc.value.code==2 and "once" in capsys.readouterr().err
    run.assert_not_called()
    calls.assert_not_called()
