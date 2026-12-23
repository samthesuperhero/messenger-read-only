"""Drive pinned client connection, ordered updates, catch-up and photo downloads without network I/O."""

import asyncio
import io
import json
from contextlib import asynccontextmanager, closing
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import pytest
from telethon import errors, functions as rpc, types
from telethon._updates.session import Entity, EntityType
from telethon.crypto import AuthKey
from telethon.network.mtprotosender import MTProtoSender
from telethon.sessions import SQLiteSession

from messenger_read_only.cli import login, report
from messenger_read_only.config import Policy, Settings
from messenger_read_only.db import connect, migrate
from messenger_read_only.events import request_job
from messenger_read_only.ingestion import Inbox, IngestionError
from messenger_read_only.senders import resolve
from messenger_read_only.monitor import Monitor
from messenger_read_only.upstream import ProvisioningClient, ReadClient


@pytest.fixture
def deployment(tmp_path):
    """Supply a registered account, an initial checkpoint and a group subscription.

    :param tmp_path: Disposable test storage.
    :yields: Monitor and app database with one destination.
    """
    secret = tmp_path/"hash.secret"
    secret.write_text("synthetic")
    secret.chmod(0o600)
    ini = tmp_path/"test.ini"
    ini.write_text(f"[storage]\nstate={tmp_path/'state'}\ncache={tmp_path/'cache'}\n[account]\napi_id=1\napi_hash_file={secret}\n")
    cfg = Settings(ini)
    path = cfg.session("a")
    path.parent.mkdir(parents=True)
    with closing(SQLiteSession(str(path))) as session:
        session.set_update_state(0,state(10))
        session.save()
    with closing(connect(tmp_path/"app.db")) as db:
        migrate(db)
        with db:
            db.execute("INSERT INTO accounts(id,identity) VALUES ('a',42)")
            db.execute("INSERT INTO consumers VALUES ('c','fake','live','history','secret')")
            db.execute("INSERT INTO sources VALUES ('a','-10','sample')")
            db.execute("INSERT INTO directory VALUES ('a','-10','sample','group','[]')")
            db.execute("INSERT INTO routes VALUES ('c','a','-10')")
        yield Monitor(cfg,db)


def state(pts):
    """Construct a synthetic account state.

    :param pts: Highest received persistent timestamp.
    :returns: Native checkpoint with no secret chat activity.
    """
    return types.updates.State(pts,0,datetime.now(timezone.utc),0,0)


def post(number, text="fixture"):
    """Build a real serializable message from a monitored group.

    :param number: Post ID.
    :param text: Synthetic message body.
    :returns: Native message instance.
    """
    return types.Message(id=number,peer_id=types.PeerChat(10),date=state(1).date,message=text)


@asynccontextmanager
async def online(monitor, *, replies=None, requests=None, dialog_pts=None, private_history=None):
    """Use the real update loop and replace only the socket and request responses.

    :param monitor: Isolated account supervisor.
    :param replies: Optional ordered native difference responses or error classes.
    :param requests: Optional list recording the native difference requests.
    :param dialog_pts: Optional mutable one-element list supplying a channel's current dialog PTS.
    :param private_history: Optional mapping of positive peer IDs to synthetic message history.
    :yields: Verified live client and response queue for subsequent recovery attempts.
    """
    if replies is None:
        replies = [types.updates.DifferenceEmpty(state(10).date,0)]

    async def open_socket(sender,connection):
        """Open a local sender lifetime without establishing a network connection.

        :param sender: Pinned primary sender.
        :param connection: Unused network adapter.
        :returns: True to run normal client initialization.
        """
        sender._connection = AsyncMock()
        sender._user_connected = True
        sender._MTProtoSender__disconnected = asyncio.get_running_loop().create_future()
        return True

    async def respond(sender,request,ordered=False):
        """Serve identity, handshake and test-controlled difference results only.

        :param sender: Pinned sender after the application's policy check.
        :param request: Native request to inspect.
        :param ordered: Unused ordering flag.
        :returns: Simulated native result.
        """
        if type(request) is rpc.InvokeWithLayerRequest:
            return None
        if type(request) is rpc.users.GetUsersRequest:
            return [types.User(id=42,access_hash=100,bot=False,is_self=True,first_name='Owner')]
        if type(request) is rpc.messages.GetDialogFiltersRequest:
            return types.messages.DialogFilters([types.DialogFilter(2,types.TextWithEntities("Groups",[]),[],[],[],groups=True,exclude_muted=True)])
        if type(request) is rpc.account.GetNotifySettingsRequest:
            assert type(request.peer) is types.InputNotifyChats
            return types.PeerNotifySettings()
        if type(request) is rpc.messages.GetDialogsRequest:
            assert request.folder_id is None
            chat = types.Chat(10,"archive",types.ChatPhotoEmpty(),3,state(1).date,1)
            channel = types.Channel(7,"news",types.ChatPhotoEmpty(),state(1).date,broadcast=True,access_hash=123)
            dialogs = [types.Dialog(peer,1,0,0,0,0,0,0,types.PeerNotifySettings(),folder_id=1)
                       for peer in (types.PeerChat(10),types.PeerChannel(7))]
            if dialog_pts:
                dialogs[1].pts = dialog_pts[0]
            people = []
            if private_history is not None:
                people = [types.User(7,first_name="Person",username="person7",access_hash=107),
                          types.User(8,first_name="Bot",bot=True,access_hash=108),
                          types.User(9,first_name="Unsubscribed",access_hash=109)]
                dialogs.extend(types.Dialog(types.PeerUser(user.id),1,0,0,0,0,0,0,types.PeerNotifySettings(),folder_id=1)
                               for user in people)
            return types.messages.Dialogs(dialogs,[],[chat,channel],people)
        if type(request) is rpc.messages.GetHistoryRequest and private_history is not None:
            peer = request.peer
            assert type(peer) is types.InputPeerUser and peer.access_hash == 100+peer.user_id
            return types.messages.Messages(private_history[peer.user_id],[],[],[])
        if type(request) in (rpc.updates.GetDifferenceRequest,rpc.updates.GetChannelDifferenceRequest):
            if requests is not None:
                requests.append(request)
            reply = replies.pop(0)
            if isinstance(reply,type):
                raise reply(request)
            return reply
        raise AssertionError(type(request))

    with patch.object(MTProtoSender,"connect",open_socket),patch.object(MTProtoSender,"send",respond):
        task = asyncio.create_task(monitor.account("a"))
        try:
            async with asyncio.timeout(3):
                while replies:
                    if task.done():
                        await task
                        pytest.fail("account disconnected before startup catch-up")
                    await asyncio.sleep(0)
            yield monitor.clients["a"],replies
        finally:
            if not task.done() and ("a" not in monitor.clients or monitor.clients["a"].disconnected.done()):
                await asyncio.wait_for(task,3)
            elif not task.done():
                task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


@pytest.mark.asyncio
async def test_private_dialog_live_and_backfill(deployment):
    """Deliver only subscribed direct chats through native updates, recovery and history reads.

    :param deployment: Real monitor and temporary ledger with an account checkpoint at PTS 10.
    """
    db = deployment.db
    with db:
        db.execute("INSERT INTO sources VALUES ('a','7','person'),('a','8','bot')")
        db.execute("INSERT INTO routes VALUES ('c','a','7'),('c','a','8')")
    past = datetime.fromtimestamp(state(10).date.timestamp()-60,timezone.utc)
    private_history = {
        peer: [types.Message(id=peer,peer_id=types.PeerUser(peer),date=past,message="history")]
        for peer in (7,8)
    }
    missed = types.Message(id=11,peer_id=types.PeerUser(7),date=past,message="recovered")
    first = [types.updates.Difference([missed],[],[],[],[],state(11))]
    async with online(deployment,replies=first,private_history=private_history) as (client,_):
        assert [row[0] for row in db.execute("SELECT source FROM directory_folder_members")]==["-10"]
        # A channel in the dialog list shares raw ID 7 with the private peer.
        assert type(await client.get_input_entity(-1000000000007)) is types.InputPeerChannel
        for number,peer,out in ((12,7,True),(13,8,False),(14,9,False)):
            client._updates_queue.put_nowait(types.UpdateShortMessage(number,peer,"live",number,1,state(number).date,out=out))
        bot_edit = types.Message(id=13,peer_id=types.PeerUser(8),date=past,message="edited")
        client._updates_queue.put_nowait(types.Updates([
            types.UpdateEditMessage(bot_edit,15,1),types.UpdateDeleteMessages([12,14],16,1)],[],[],state(16).date,0))
        async with asyncio.timeout(2):
            while db.execute("SELECT count(*) FROM deliveries").fetchone()[0] < 5:
                await asyncio.sleep(0)
        assert [tuple(row) for row in db.execute("""SELECT json_extract(body,'$.source_id'),json_extract(body,'$.kind'),
            json_extract(body,'$.post_id') FROM deliveries ORDER BY rowid""")] == [
            ("7","post.created","11"),("7","post.created","12"),("8","post.created","13"),
            ("8","post.edited","13"),("7","post.deleted","12")]
        assert [tuple(row) for row in db.execute("""SELECT json_extract(body,'$.sender_id'),json_extract(body,'$.sender_username'),
            json_extract(body,'$.sender_display_name') FROM deliveries ORDER BY rowid""")] == [
            ("7","person7","Person"),("42",None,"Owner"),("8",None,"Bot"),("8",None,"Bot"),(None,None,None)]
        for peer in ("7","8"):
            job = request_job(db,"c","a",peer,1,"history-"+peer)
            await deployment.scan(db.execute("SELECT * FROM jobs WHERE id=?",(job,)).fetchone())
            assert tuple(db.execute("""SELECT json_extract(body,'$.source_id'),json_extract(body,'$.kind')
                                      FROM deliveries WHERE job=?""",(job,)).fetchone()) == (peer,"post.snapshot")
            body = json.loads(db.execute("SELECT body FROM deliveries WHERE job=?",(job,)).fetchone()[0])
            assert (body["sender_id"],body["sender_display_name"]) == (peer,"Person" if peer=="7" else "Bot")
        assert not db.execute("SELECT 1 FROM posts WHERE source='9'").fetchone()


@pytest.mark.asyncio
async def test_sender_replay(deployment):
    """Replay a group post and service action with colliding peer numbers after restart.

    :param deployment: Temporary monitored group with no directory entry for either actor.
    """
    db = deployment.db
    user = types.User(7,first_name="Ada",last_name="Li",username="ada_li",phone="secret",access_hash=1234)
    channel = types.Channel(7,"News",types.ChatPhotoEmpty(),state(1).date,broadcast=True,
                            usernames=[types.Username("old"),types.Username("news7",active=True)])
    message = types.Message(id=11,peer_id=types.PeerChat(10),from_id=types.PeerUser(7),date=state(11).date,message="hi")
    service = types.MessageService(id=12,peer_id=types.PeerChat(10),from_id=types.PeerChannel(7),date=state(12).date,action=types.MessageActionPinMessage())
    updates = [types.UpdateNewMessage(message,11,1),types.UpdateNewMessage(service,12,1)]
    assert Inbox(db,"a").stage(updates,[user],[channel])
    assert db.execute("SELECT count(*) FROM inbox_senders").fetchone()[0]==2
    async with online(deployment):
        rows = [json.loads(row[0]) for row in db.execute("SELECT body FROM deliveries ORDER BY rowid")]
        assert [(e["sender_id"],e["sender_username"],e["sender_display_name"]) for e in rows]==[
            ("7","ada_li","Ada Li"),("-1000000000007","news7","News")]
        assert "secret" not in json.dumps(rows) and "access_hash" not in json.dumps(rows)
        assert not db.execute("SELECT * FROM inbox_senders").fetchall()


def test_sender_boundaries(deployment):
    """Keep unknown actors anonymous and use only matching account and peer data.

    :param deployment: Isolated directory and account identity.
    """
    db = deployment.db
    with db:
        db.execute("INSERT INTO accounts(id,identity) VALUES ('b',44)")
        db.execute("INSERT INTO directory VALUES ('b','7','Other','private','[]')")
    assert resolve(db,"a",post(1)) is None
    assert resolve(db,"a",types.UpdateShortChatMessage(11,7,10,"hi",11,1,state(11).date))==("7",None,None)
    assert resolve(db,"a",types.Message(id=1,peer_id=types.PeerUser(7),out=True))==("42",None,None)
    broadcast = types.Message(id=2,peer_id=types.PeerChannel(7),post=True,post_author="Signature")
    assert resolve(db,"a",broadcast)==("-1000000000007",None,None)
    broadcast._sender = types.Channel(7,"Feed",types.ChatPhotoEmpty(),state(1).date)
    assert resolve(db,"a",broadcast)==("-1000000000007",None,"Feed")


@pytest.mark.asyncio
async def test_reauthorization_recovers_saved_positions(deployment):
    """Publish a same-identity replacement whose higher login baseline cannot skip missed updates.

    :param deployment: Account with a stored account position and a registered channel.
    """
    db = deployment.db
    with db:
        db.execute("INSERT INTO sources VALUES ('a','-1000000000007','channel')")
        db.execute("INSERT INTO routes VALUES ('c','a','-1000000000007')")
    prior = deployment.cfg.session("a")
    with closing(SQLiteSession(str(prior))) as session:
        session.auth_key = AuthKey(b"a"*256)
        session.set_update_state(7,state(15))
        session.set_update_state(8,state(80))
        session.process_entities(types.contacts.ResolvedPeer(types.PeerChannel(7),[],[
            types.Channel(7,"news",types.ChatPhotoEmpty(),state(1).date,broadcast=True,access_hash=123)]))
        session.save()

    async def authorize(client,phone):
        """Populate only the replacement's new authorization and current login position.

        :param client: Isolated candidate session for the previously verified user.
        :param phone: Synthetic operator-supplied phone.
        :returns: Confirmed user ID for the candidate.
        """
        client.session.auth_key = AuthKey(b"b"*256)
        client._message_box.set_state(state(90))
        return 42

    with (patch("messenger_read_only.upstream.prompt_phone",return_value="15555550101"),
          patch.object(ProvisioningClient,"authorize",authorize)):
        await login(deployment.cfg,db,"a",True)
    generation = db.execute("SELECT session_generation FROM accounts").fetchone()[0]
    with closing(SQLiteSession(str(deployment.cfg.session("a",generation)))) as session:
        assert session.auth_key.key == b"b"*256
        assert session.get_update_state(8) is None
        assert session.get_input_entity(types.PeerChannel(7)).access_hash == 123
    requests = []
    message = types.Message(id=16,peer_id=types.PeerChannel(7),date=state(1).date,message="recovered")
    replies = [types.updates.Difference([post(11)],[],[],[],[],state(11)),
               types.updates.ChannelDifference(16,[message],[],[],[],final=True)]
    async with online(deployment,replies=replies,requests=requests,dialog_pts=[90]):
        assert [request.pts for request in requests] == [10,15]
        assert [row[0] for row in db.execute("SELECT post FROM posts ORDER BY post")] == [11,16]
        assert report(db)["accounts"][0]["last_possible_gap"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("error",[errors.ChannelPrivateError,errors.ChannelInvalidError])
@pytest.mark.parametrize("phase",["startup","reconnect"])
async def test_channel_access_gap_and_membership_recovery(deployment,error,phase):
    """Record both native access errors and recover from the old position after directory verification.

    :param deployment: Isolated monitor and ledger.
    :param error: Native channel-difference access error to inject.
    :param phase: Whether the failing difference runs on startup or a verified reconnect.
    """
    db = deployment.db
    source = "-1000000000007"
    with db:
        db.execute("INSERT INTO sources VALUES ('a',?,'channel')",(source,))
        db.execute("INSERT INTO routes VALUES ('c','a',?)",(source,))
    if phase == "startup":
        with closing(SQLiteSession(str(deployment.cfg.session("a")))) as session:
            session.set_update_state(7,state(15))
            session.save()
    requests = []
    baseline = types.updates.DifferenceEmpty(state(10).date,0)
    first = [baseline,error] if phase == "startup" else [baseline]
    dialog_pts = []
    async with online(deployment,replies=first,requests=requests,dialog_pts=dialog_pts) as (client,replies):
        if phase == "reconnect":
            client._message_box.try_set_channel_state(7,15)
            replies.extend([baseline,error])
            await client._handle_auto_reconnect()
        async with asyncio.timeout(2):
            while replies:
                await asyncio.sleep(0)
        assert report(db)["accounts"][0]["last_possible_gap"]
        assert not db.execute("SELECT 1 FROM active_sources WHERE source=?",(source,)).fetchone()
        assert requests[-1].pts == 15
        assert db.execute("SELECT requested>completed FROM directory_state").fetchone()[0]
        await client._save_states_and_entities()
        assert client.session.get_update_state(7).pts == 15
        dialog_pts.append(90)
        message = types.Message(id=16,peer_id=types.PeerChannel(7),date=state(1).date,message="after recovery")
        replies.extend([baseline,types.updates.ChannelDifference(16,[message],[],[],[],final=True)])
        async with asyncio.timeout(3):
            while replies:
                await asyncio.sleep(0)
        assert requests[-1].pts == 15
        assert db.execute("SELECT post FROM posts WHERE source=?",(source,)).fetchone()[0] == 16
        assert report(db)["accounts"][0]["last_possible_gap"]
        await client._save_states_and_entities()
        assert client.session.get_update_state(7).pts == 16


@pytest.mark.asyncio
async def test_queue_saturation(deployment):
    """Verify saturation freezes the durable checkpoint and the next login requests recovery.

    :param deployment: Account with a known initial session checkpoint.
    """
    deployment.cfg.policy = Policy(updates_per_account=1)
    with pytest.raises(IngestionError):
        async with online(deployment) as (client,_):
            queue = client._sender._updates_queue
            assert queue is client._updates_queue
            for i in (11,12,13):
                queue.put_nowait(types.UpdateShortMessage(i,10,"sample",i,1,state(i).date))
            assert queue.qsize() == 1 and queue.overflow.is_set()
            await asyncio.wait_for(client.disconnected,2)
    assert report(deployment.db)["accounts"][0]["last_possible_gap"]
    async with online(deployment) as (client,_):
        assert client._message_box.session_state()[0]["pts"] == 10


@pytest.mark.asyncio
async def test_failed_batch_restart(deployment):
    """Fail the second fan-out write, then replay the entire batch and deduplicate the first.

    :param deployment: Isolated account with checkpoint 10.
    """
    db = deployment.db
    db.execute("""CREATE TRIGGER fail_write BEFORE INSERT ON deliveries
                  WHEN json_extract(NEW.body,'$.post_id')='12'
                  BEGIN SELECT RAISE(ABORT,'synthetic storage failure'); END""")
    with pytest.raises(IngestionError):
        async with online(deployment) as (client,_):
            await client._updates_queue.put(types.Updates(
                [types.UpdateNewMessage(post(i),i,1) for i in (11,12,13)],[],[],state(13).date,0))
            await asyncio.wait_for(client.disconnected,3)
            assert client._message_box.session_state()[0]["pts"] == 13
            await client._save_states_and_entities()
    assert report(db)["accounts"][0]["pending_updates"] == 3
    assert db.execute("SELECT last_sequence FROM source_sequences").fetchone()[0] == 1
    assert db.execute("SELECT count(*) FROM deliveries").fetchone()[0] == 1
    with closing(SQLiteSession(str(deployment.cfg.session("a")))) as session:
        assert session.get_update_state(0).pts == 10
    db.execute("DROP TRIGGER fail_write")
    with closing(connect(db.execute("PRAGMA database_list").fetchone()[2])) as reopened:
        async with online(Monitor(deployment.cfg,reopened)):
            assert report(reopened)["accounts"][0]["pending_updates"] == 0
            assert [r[0] for r in reopened.execute("SELECT json_extract(body,'$.post_id') FROM deliveries ORDER BY rowid")] == ["11","12","13"]
            assert [r[0] for r in reopened.execute("SELECT json_extract(body,'$.source_sequence') FROM deliveries ORDER BY rowid")] == [1,2,3]


@pytest.mark.asyncio
async def test_stage_failure_then_recover(deployment):
    """Force staging rollback and recover from the unchanged account checkpoint.

    :param deployment: Isolated supervisor and private state.
    """
    db = deployment.db
    db.execute("""CREATE TRIGGER refuse_inbox BEFORE INSERT ON inbox
                  BEGIN SELECT RAISE(ABORT,'temporary outage'); END""")
    with pytest.raises(IngestionError):
        async with online(deployment) as (client,_):
            await client._updates_queue.put(types.UpdateShortChatMessage(11,42,10,"test",11,1,state(11).date))
            await asyncio.wait_for(client.disconnected,2)
    assert report(db)["accounts"][0]["last_possible_gap"]
    assert not db.execute("SELECT 1 FROM inbox").fetchone()
    db.execute("DROP TRIGGER refuse_inbox")
    async with online(deployment) as (client,replies):
        assert client._message_box.session_state()[0]["pts"] == 10
        service = types.MessageService(id=12,peer_id=types.PeerChat(10),date=state(12).date,action=types.MessageActionPinMessage())
        ignored = types.Message(id=13,peer_id=types.PeerUser(99),date=state(13).date,message="unmonitored")
        recovered = types.Message(id=11,peer_id=types.PeerChat(10),from_id=types.PeerUser(77),date=state(11).date,message="post")
        replies.append(types.updates.Difference([recovered,service,ignored],[],[],[],[types.User(77,first_name="Writer")],state(13)))
        await client._handle_auto_reconnect()
        async with asyncio.timeout(2):
            while replies:
                await asyncio.sleep(0)
        assert [r[0] for r in db.execute("SELECT post FROM posts ORDER BY post")] == [11,12]
        assert db.execute("SELECT json_extract(body,'$.sender_display_name') FROM deliveries ORDER BY rowid").fetchone()[0]=="Writer"


@pytest.mark.asyncio
async def test_ingestion_health(deployment):
    """Report a failed ingest before the supervisor's reconnect delay.

    :param deployment: Isolated account registration.
    """
    with patch.object(deployment,"account",side_effect=IngestionError("synthetic")):
        worker = asyncio.create_task(deployment.supervise("a"))
        try:
            await asyncio.sleep(0)
            assert report(deployment.db)["accounts"][0]["state"] == "ingestion_failed"
        finally:
            worker.cancel()
            await asyncio.gather(worker,return_exceptions=True)


@pytest.mark.asyncio
async def test_reconnect_difference(deployment):
    """Recover creations, edits and deletions without another live socket update.

    :param deployment: Registered account starting at pts 10.
    """
    async with online(deployment) as (client,replies):
        replies.append(types.updates.Difference([post(11)],[],[
            types.UpdateEditMessage(post(11,"changed"),12,1),
            types.UpdateDeleteMessages([11],13,1)],[],[],state(13)))
        await client._handle_auto_reconnect()
        async with asyncio.timeout(2):
            while replies:
                await asyncio.sleep(0)
        assert [r[0] for r in deployment.db.execute("SELECT json_extract(body,'$.kind') FROM deliveries ORDER BY rowid")] == ["post.created","post.edited","post.deleted"]
        await client._save_states_and_entities()
        assert client.session.get_update_state(0).pts == 13
        replies.append(types.updates.DifferenceTooLong(99))
        await client._handle_auto_reconnect()
        async with asyncio.timeout(2):
            while replies:
                await asyncio.sleep(0)
        assert report(deployment.db)["accounts"][0]["last_possible_gap"]


@pytest.mark.asyncio
async def test_channel_recovery(deployment):
    """Trigger channel and account differences immediately on a verified reconnect.

    :param deployment: Account with an additional channel route.
    """
    with deployment.db as db:
        db.execute("INSERT INTO sources VALUES ('a','-1000000000007','channel')")
        db.execute("INSERT INTO routes VALUES ('c','a','-1000000000007')")
    async with online(deployment) as (client,replies):
        client._message_box.try_set_channel_state(7,15)
        client._mb_entity_cache.put(Entity(EntityType.CHANNEL,7,123))
        msg = types.Message(id=16,peer_id=types.PeerChannel(7),date=state(1).date,message="channel")
        replies.extend([types.updates.DifferenceEmpty(state(10).date,0),
                        types.updates.ChannelDifference(17,[msg],[types.UpdateDeleteChannelMessages(7,[16],17,1)],[],[],final=True)])
        await client._handle_auto_reconnect()
        async with asyncio.timeout(2):
            while replies:
                await asyncio.sleep(0)
        assert [row[0] for row in db.execute("SELECT json_extract(body,'$.kind') FROM deliveries ORDER BY rowid")] == ["post.created","post.deleted"]
        await client._save_states_and_entities()
        assert client.session.get_update_state(7).pts == 17
    dialog = ReadClient(deployment.cfg,deployment.cfg.session("a"),42)
    with patch.object(dialog,"get_me",return_value=types.User(42,bot=False)):
        await dialog.verify()
    dialog._message_box.set_state(state(300))
    dialog._message_box.try_set_channel_state(7,500)
    dialog._message_box.try_set_channel_state(8,22)
    await dialog.disconnect()
    with closing(SQLiteSession(str(deployment.cfg.session("a")))) as session:
        assert [session.get_update_state(i).pts for i in (0,7,8)] == [10,17,22]


@pytest.mark.asyncio
@pytest.mark.parametrize("size",[types.PhotoSizeProgressive("y",4,4,[2,4]),types.PhotoSize("x",4,4,4),types.PhotoCachedSize("c",4,4,b"data")])
async def test_real_photo_selection(deployment,size):
    """Exercise actual rendition selection and chunk iteration, mocking the final file RPC.

    :param deployment: Verified account fixture.
    :param size: Native progressive, ordinary or embedded still size.
    """
    client = ReadClient(deployment.cfg,deployment.cfg.session("a"),42,monitor=True)
    deployment.clients["a"] = client
    msg = post(11)
    msg.media = types.MessageMediaPhoto(photo=types.Photo(7,123,b"ref",msg.date,[size],1,
                                           video_sizes=[types.VideoSize("v",8,8,100)]))
    client._transport_send = AsyncMock(return_value=types.upload.File(types.storage.FileJpeg(),0,b"data"))
    try:
        with patch.object(client,"get_me",return_value=types.User(42,bot=False)):
            await client.verify()
        client.admit_updates()
        with patch.object(client,"get_messages",return_value=msg):
            row = dict(account="a",source="-10",post=11,native="Photo:7",size=4)
            output = io.BytesIO()
            await deployment.fetch(row,output)
            assert output.getvalue() == b"data"
            if isinstance(size,types.PhotoCachedSize):
                client._transport_send.assert_not_called()
            else:
                request = client._transport_send.call_args.args[0]
                assert type(request) is rpc.upload.GetFileRequest and request.location.thumb_size == size.type
            with patch.object(client,"download_media",return_value=None),pytest.raises(ConnectionError):
                await deployment.fetch(dict(row,size=None),io.BytesIO())
    finally:
        await client.disconnect()
