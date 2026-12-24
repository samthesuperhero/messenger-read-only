"""Enforce the upstream policy offline against the actual pinned client and SQLite sessions."""

import asyncio
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from telethon import TelegramClient, errors, functions as rpc, types
from telethon.network.mtprotosender import MTProtoSender
from telethon.network.requeststate import RequestState

from messenger_read_only.cli import login
from messenger_read_only.config import Settings
from messenger_read_only.db import connect, migrate
from messenger_read_only.monitor import Monitor
from messenger_read_only.upstream import FileSender, PolicyDenied, ProvisioningClient, ReadClient


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Create an isolated configuration and synthetic application credential.

    :param tmp_path: Private pytest directory for the duration of a test.
    :returns: Validated settings without any real identity.
    """
    secret = tmp_path/"app.secret"
    secret.write_text("synthetic")
    secret.chmod(0o600)
    config = tmp_path/"config.ini"
    config.write_text(f"[storage]\nstate={tmp_path/'state'}\ncache={tmp_path/'cache'}\n[account]\napi_id=1\napi_hash_file={secret}\n")
    return Settings(config)


@pytest.mark.asyncio
async def test_service_logging(settings,tmp_path,monkeypatch,capsys):
    """Check threshold precedence, task inheritance and reset after shutdown.

    :param settings: Legacy configuration without a logging section.
    :param tmp_path: Directory holding the synthetic INI file.
    :param monkeypatch: Temporary service worker and environment overrides.
    :param capsys: Captured JSON output from simulated workers.
    """
    import json
    from messenger_read_only import service
    from messenger_read_only.logs import debug, log

    async def worker():
        """Emit both severities from a child task like a service worker."""
        log("http","ready")
        debug("account","retry")

    async def run(cfg,db):
        """Run a single child without binding a port.

        :param cfg: Effective service settings.
        :param db: Unused connection placeholder.
        """
        await asyncio.create_task(worker())

    monkeypatch.setattr(service,"_run",run)
    assert settings.log_level=="INFO"
    await service.serve(settings,None)
    assert json.loads(capsys.readouterr().out)["level"]=="INFO"
    config = tmp_path/"config.ini"
    config.write_text(config.read_text()+"[logging]\nlevel = debug\n")
    await service.serve(Settings(config),None)
    debug("account","after_shutdown")
    assert [json.loads(line)["level"] for line in capsys.readouterr().out.splitlines()]==["INFO","DEBUG"]
    monkeypatch.setenv("MESSENGER_READ_ONLY_LOGGING__LEVEL","INFO")
    assert Settings(config).log_level=="INFO"
    monkeypatch.setenv("MESSENGER_READ_ONLY_LOGGING__LEVEL","TRACE")
    with pytest.raises(ValueError,match="logging.level"):
        Settings(config)


@pytest.fixture
def ledger(tmp_path: Path):
    """Supply a migrated local registration database.

    :param tmp_path: Disposable state directory.
    :yields: Connection closed even on failed assertions.
    """
    with closing(connect(tmp_path/"ledger.db")) as db:
        migrate(db)
        yield db


@pytest.mark.asyncio
@pytest.mark.parametrize("phone",["1234:synthetic-token","+1234567:token","123456789","","+123abc45","+１２３４５６７"])
async def test_reject_before_client(settings,ledger,phone):
    """Reject invalid input before creating a session or connecting.

    :param settings: Temporary application configuration.
    :param ledger: Empty database.
    :param phone: Invalid terminal input.
    """
    with patch("sys.stdin.isatty",return_value=True), patch("getpass.getpass",return_value=phone), patch.object(ProvisioningClient,"__init__",return_value=None) as create:
        with pytest.raises(ValueError):
            await login(settings,ledger,"label",False)
        create.assert_not_called()
        assert not settings.state.exists()


@pytest.mark.asyncio
async def test_deny_unreviewed_and_mutating_calls(settings,tmp_path):
    """Check direct, nested, implicit, unknown and mixed-batch RPC paths before transport.

    :param settings: Temporary application configuration.
    :param tmp_path: Test session parent.
    """
    client = ReadClient(settings,tmp_path/"read.session",42,monitor=True)
    transport = client._transport_send = Mock()
    try:
        methods = (
            rpc.messages.SendMessageRequest,rpc.messages.SendMediaRequest,rpc.messages.EditMessageRequest,
            rpc.messages.ForwardMessagesRequest,rpc.messages.DeleteMessagesRequest,rpc.channels.DeleteMessagesRequest,
            rpc.messages.ReadHistoryRequest,rpc.channels.ReadHistoryRequest,rpc.messages.ReadMessageContentsRequest,
            rpc.messages.ReadMentionsRequest,rpc.messages.ReadReactionsRequest,rpc.messages.SendReactionRequest,
            rpc.messages.SetTypingRequest,rpc.channels.JoinChannelRequest,rpc.channels.LeaveChannelRequest,
            rpc.account.UpdateStatusRequest,rpc.account.UpdateProfileRequest,rpc.auth.LogOutRequest,
            rpc.auth.ResetAuthorizationsRequest,rpc.auth.ImportBotAuthorizationRequest,rpc.auth.SignUpRequest,
            rpc.auth.ExportAuthorizationRequest,rpc.auth.ImportAuthorizationRequest,rpc.auth.SendCodeRequest,
            rpc.auth.SignInRequest,rpc.auth.CheckPasswordRequest,rpc.upload.ReuploadCdnFileRequest,
            rpc.messages.GetMessagesViewsRequest,rpc.account.GetAuthorizationsRequest,
        )
        for method in methods:
            # No field access or entity resolution is permissible for an unapproved type.
            request = object.__new__(method)
            with pytest.raises(PolicyDenied):
                await client(request)
            with pytest.raises(PolicyDenied):
                client._sender.send([rpc.updates.GetStateRequest(),rpc.InvokeWithoutUpdatesRequest(request)])
        with pytest.raises(PolicyDenied):
            await client.send_read_acknowledge(types.InputPeerSelf(),max_id=7)
        with pytest.raises(PolicyDenied):
            await client.send_message(types.InputPeerSelf(),"synthetic")
        with pytest.raises(PolicyDenied):
            await client(rpc.auth.ImportBotAuthorizationRequest(0,1,"fake","1234:fake"))
        with pytest.raises(PolicyDenied):
            await client._get_cdn_client(None)
        with pytest.raises(PolicyDenied):
            await client._create_exported_sender(2)
        transport.assert_not_called()
        client._init_request.query = rpc.help.GetConfigRequest()
        client._sender.send(rpc.InvokeWithLayerRequest(1,client._init_request))
        transport.assert_called_once()
    finally:
        await client.disconnect()


@pytest.mark.asyncio
async def test_native_phone_flow(settings,tmp_path):
    """Drive the pinned library's actual code and sign-in helpers without network access.

    :param settings: Isolated application configuration.
    :param tmp_path: Disposable candidate session directory.
    """
    client = ProvisioningClient(settings,tmp_path/"phone.session",42)
    phone = "15555550101"
    user = types.User(id=42,access_hash=123,phone=phone,bot=False,is_self=True)
    now = datetime.now(timezone.utc)
    replies = {
        rpc.auth.SendCodeRequest: types.auth.SentCode(types.auth.SentCodeTypeApp(5),"hash"),
        rpc.auth.SignInRequest: types.auth.Authorization(user),
        rpc.updates.GetStateRequest: types.updates.State(1,0,now,0,0),
        rpc.updates.GetDifferenceRequest: types.updates.DifferenceEmpty(now,0),
    }
    seen = []

    async def transport(request,ordered=False):
        """Respond to the expected wrapped requests in the offline phone flow.

        :param request: Native update-suppressed RPC.
        :param ordered: Telethon transport ordering flag.
        :returns: Synthetic server response matching the RPC.
        """
        assert type(request) is rpc.InvokeWithoutUpdatesRequest
        seen.append(type(request.query))
        return replies[type(request.query)]

    client._transport_send = transport
    try:
        with (patch.object(client,"connect"),patch.object(client,"get_me",side_effect=[None,None,user]),
              patch("sys.stdin.isatty",return_value=True),patch("getpass.getpass",return_value="01234")):
            assert await client.authorize(phone) == 42
            assert seen == list(replies)
    finally:
        await client.disconnect()


@pytest.mark.asyncio
async def test_auth_scope_and_2fa(settings,tmp_path):
    """Bind each authentication step to one task, phone and attempt; reject bot fallback.

    :param settings: Temporary application configuration.
    :param tmp_path: Candidate session parent.
    """
    client = ProvisioningClient(settings,tmp_path/"candidate.session",42)
    identity = SimpleNamespace(id=42,phone="15555550101",bot=False)
    client._transport_send = Mock()

    async def send_code(phone):
        """Probe foreground, wrong-phone, concurrent and bot requests during the code step.

        :param phone: Validated digits supplied to Telethon.
        """
        request = rpc.auth.SendCodeRequest(phone,1,"fixture",types.CodeSettings())
        client._sender.send(request)
        with pytest.raises(PolicyDenied):
            client._sender.send(rpc.auth.SendCodeRequest("15555550102",1,"fixture",types.CodeSettings()))
        with pytest.raises(PolicyDenied):
            client._sender.send(rpc.auth.ImportBotAuthorizationRequest(0,1,"fixture","1:bot"))
        with pytest.raises(PolicyDenied):
            await asyncio.create_task(client(request))

    async def sign_in(**kwargs):
        """Emulate a password challenge after the phone code.

        :param kwargs: Foreground code or password supplied by the operator.
        """
        if "code" in kwargs:
            client._sender.send(rpc.auth.SignInRequest(kwargs["phone"],"fixture",kwargs["code"]))
            raise errors.SessionPasswordNeededError(None)
        client._sender.send(rpc.account.GetPasswordRequest())
        client._sender.send(rpc.auth.CheckPasswordRequest(types.InputCheckPasswordEmpty()))

    try:
        with (patch.object(client,"connect"),patch.object(client,"get_me",side_effect=[None,identity]),
              patch("sys.stdin.isatty",return_value=True),patch("getpass.getpass",side_effect=["01234","test"]),
              patch.object(client,"send_code_request",send_code),patch.object(client,"sign_in",sign_in)):
            assert await client.authorize(identity.phone) == 42
            assert client._transport_send.call_count == 4
            with pytest.raises(PolicyDenied):
                client._sender.send(rpc.auth.SignInRequest(identity.phone,"fixture","01234"))
    finally:
        await client.disconnect()


@pytest.mark.asyncio
@pytest.mark.parametrize("identity", [None,SimpleNamespace(id=42,bot=True),SimpleNamespace(id=43,bot=False),SimpleNamespace(id=42,bot=False,deleted=True)])
async def test_untrusted_session_never_admitted(settings,ledger,identity):
    """Keep unauthorized, bot and mismatched sessions out of dialogs and monitoring.

    :param settings: Temporary application configuration.
    :param ledger: Registration database.
    :param identity: Untrusted response to identity lookup.
    """
    path = settings.session("owner")
    path.parent.mkdir(parents=True)
    path.touch()
    with ledger:
        ledger.execute("INSERT INTO accounts(id,identity) VALUES ('owner',42)")
    monitor = Monitor(settings,ledger)
    with (patch.object(ReadClient,"connect"),patch.object(ReadClient,"get_me",return_value=identity),
          patch.object(ReadClient,"iter_dialogs") as dialogs,patch.object(ReadClient,"add_event_handler") as register,
          patch.object(ReadClient,"admit_updates") as admit):
        with pytest.raises(PermissionError):
            await monitor.account("owner")
        dialogs.assert_not_called()
        register.assert_not_called()
        admit.assert_not_called()
        assert not monitor.clients


@pytest.mark.asyncio
async def test_replacement_rollback(settings,ledger,capsys):
    """Preserve legacy session bytes and sidecars across failures and successful publication.

    :param settings: Isolated configuration.
    :param ledger: Account database with an existing registration.
    :param capsys: Captured sanitized CLI warnings.
    """
    old = settings.session("existing")
    old.parent.mkdir(parents=True)
    old.write_bytes(b"prior")
    prior_wal = Path(str(old)+"-wal")
    prior_wal.write_bytes(b"prior-wal")
    with ledger:
        ledger.execute("INSERT INTO accounts(id,identity) VALUES ('existing',42)")
    with patch("messenger_read_only.upstream.prompt_phone") as prompt:
        with pytest.raises(ValueError):
            await login(settings,ledger,"existing",False)
        with pytest.raises(ValueError):
            await login(settings,ledger,"unknown",True)
        prompt.assert_not_called()
    with (patch("messenger_read_only.upstream.prompt_phone",return_value="15555550101"),
          patch.object(ProvisioningClient,"authorize",side_effect=[PermissionError(),43,42,42]),
          patch.object(TelegramClient,"log_out") as logout):
        for _ in range(2):
            with pytest.raises(PermissionError):
                await login(settings,ledger,"existing",True)
            assert set(old.parent.iterdir()) == {old,prior_wal}
        with pytest.raises(sqlite3.IntegrityError):
            await login(settings,ledger,"duplicate",False)
        warning = capsys.readouterr().err
        assert "WARNING" in warning and "official client" in warning and "15555550101" not in warning
        assert not list(settings.session("duplicate").parent.iterdir())
        assert ledger.execute("SELECT session_generation FROM accounts").fetchone()[0] is None
        await login(settings,ledger,"existing",True)
        assert "last_possible_gap" in capsys.readouterr().err
        assert ledger.execute("SELECT gap_at FROM accounts").fetchone()[0]
        generation = ledger.execute("SELECT session_generation FROM accounts").fetchone()[0]
        assert generation and settings.session("existing",generation).is_file()
        assert old.read_bytes()==b"prior" and prior_wal.read_bytes()==b"prior-wal"
        logout.assert_not_called()


@pytest.mark.asyncio
async def test_scoped_secondary_download(settings,tmp_path):
    """Exercise the pinned secondary sender and ensure transfer rights expire even on failure.

    :param settings: Test configuration with no real upstream credentials.
    :param tmp_path: Private temporary session directory.
    """
    client = ReadClient(settings,tmp_path/"download.session",42,monitor=True)
    with pytest.raises(PolicyDenied):
        client.admit_updates()
    with patch.object(client,"get_me",return_value=SimpleNamespace(id=42,bot=False)):
        await client.verify()
    client.admit_updates()
    client._get_dc = AsyncMock(return_value=SimpleNamespace(id=4,ip_address="127.0.0.1",port=1))
    client._connection = Mock()
    exported = types.auth.ExportedAuthorization(id=42,bytes=b"test")
    client._transport_send = AsyncMock(return_value=exported)

    async def transfer(message,file,thumb):
        """Trigger the real borrowed-sender path and exercise its restricted request set.

        :param message: Synthetic post.
        :param file: Unused synthetic file sink.
        :param thumb: Unused rendition.
        """
        sender = await client._borrow_exported_sender(4)
        try:
            assert isinstance(sender,FileSender)
            await sender._handle_update(SimpleNamespace(obj=types.UpdatesTooLong()))
            assert client._updates_queue.empty()
            with pytest.raises(PolicyDenied):
                await sender.initialize_download(client._init_request,exported)
            with pytest.raises(PolicyDenied):
                sender.send(rpc.auth.LogOutRequest())
            with pytest.raises(PolicyDenied):
                await client._call(sender,rpc.messages.ReadHistoryRequest(types.InputPeerSelf(),1))
            await client._call(sender,rpc.upload.GetFileRequest(types.InputDocumentFileLocation(1,2,b"ref",""),0,4096))
        finally:
            await client._return_exported_sender(sender)

    try:
        with (patch.object(client,"download_media",transfer),patch.object(FileSender,"connect"),
              patch.object(FileSender,"disconnect"),patch.object(MTProtoSender,"send",new_callable=AsyncMock) as send):
            await client.fetch_media(None,None,None)
            assert type(client._transport_send.call_args.args[0]) is rpc.auth.ExportAuthorizationRequest
            assert type(send.call_args_list[0].args[0].query.query) is rpc.auth.ImportAuthorizationRequest
            assert type(send.call_args_list[1].args[0]) is rpc.upload.GetFileRequest
            assert not client._exports and not client._downloads
            with patch.object(client,"download_media",side_effect=ConnectionError):
                with pytest.raises(ConnectionError):
                    await client.fetch_media(None,None,None)
            assert not client._downloads
            with pytest.raises(PolicyDenied):
                await client(rpc.auth.ExportAuthorizationRequest(4))
    finally:
        await client.disconnect()


@pytest.mark.asyncio
@pytest.mark.parametrize("stage",["queued","pending","requeued"])
async def test_canceled_export_is_not_replayed(settings,tmp_path,stage):
    """Cancel an export before packing, after packing, or after requeue and run native reconnect.

    :param settings: Test configuration with no real upstream credentials.
    :param tmp_path: Private temporary session directory.
    :param stage: Position of the native request state when the file task is canceled.
    """
    client = ReadClient(settings,tmp_path/"export.session",42,monitor=True)
    with patch.object(client,"get_me",return_value=SimpleNamespace(id=42,bot=False)):
        await client.verify()
    client.admit_updates()
    client._get_dc = AsyncMock(return_value=SimpleNamespace(id=4,ip_address="127.0.0.1",port=1))
    client._connection = Mock()
    sender = client._sender
    sender._user_connected = True
    sender._auto_reconnect_callback = None
    admitted = asyncio.Event()
    read = RequestState(rpc.updates.GetStateRequest())
    sender._pending_state[10] = read

    async def transfer(message,file,thumb):
        """Start the real file sender authorization handshake.

        :param message: Unused synthetic post.
        :param file: Unused synthetic sink.
        :param thumb: Unused rendition.
        """
        await client._create_exported_sender(4)

    def send(request,ordered=False):
        """Queue an actual export through the pinned sender, then release the test barrier.

        :param request: Validated export from the download task.
        :param ordered: Native request ordering flag.
        :returns: Native result future.
        """
        future = native_send(request,ordered=ordered)
        admitted.set()
        return future

    native_send = client._transport_send
    client._transport_send = send
    try:
        with (patch.object(client,"download_media",transfer),patch.object(FileSender,"connect"),
              patch.object(FileSender,"disconnect"),patch.object(sender,"_connect",new_callable=AsyncMock)):
            task = asyncio.create_task(client.fetch_media(None,None,None))
            try:
                await asyncio.wait_for(admitted.wait(),2)
                export = sender._send_queue._deque[0]
                assert type(export.request) is rpc.auth.ExportAuthorizationRequest
                if stage != "queued":
                    batch,_ = await sender._send_queue.get()
                    assert batch == [export]
                    sender._pending_state[export.msg_id] = export
                if stage == "requeued":
                    await sender._reconnect(None)
                    assert export in sender._send_queue._deque
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                await sender._reconnect(None)
                assert list(sender._send_queue._deque) == [read]
                assert export.future.cancelled()
                assert not read.future.done()
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task,return_exceptions=True)
    finally:
        read.future.cancel()
        await client.disconnect()

@pytest.mark.asyncio
@pytest.mark.parametrize("kind,signed",[("private","7"),("bot","7"),("group","-7"),("supergroup","-1000000000007"),("channel","-1000000000007")])
async def test_source_profile(settings,ledger,tmp_path,kind,signed,capsys):
    """Exercise real request resolution, filtering, active grants and mid-read revocation.

    :param settings: Synthetic client settings.
    :param ledger: Migrated disposable state.
    :param tmp_path: Session parent.
    :param kind: Directory classification under test.
    :param signed: Marked string ID sharing raw peer number seven.
    :param capsys: Captured journal records for redaction and diagnosis checks.
    """
    import hashlib
    import json
    from aiohttp.test_utils import TestClient, TestServer
    from messenger_read_only.http import application
    from messenger_read_only.logs import debug_enabled

    client = ReadClient(settings,tmp_path/"profile.session",42,monitor=True)
    clients = {}
    now = datetime.now(timezone.utc)
    if signed=="7":
        peer = types.User(7,first_name="Example",bot=kind=="bot",phone="secret-number",access_hash=123)
        info = types.BotInfo(description="Help",commands=[types.BotCommand("start","Begin")])
        full = types.UserFull(7,None,None,0,bot_info=info,about="Bio")
        result = types.users.UserFull(full,[],[types.User(8,first_name="Unrelated"),peer])
        method = rpc.users.GetFullUserRequest
    elif signed=="-7":
        peer = types.Chat(7,"Example",types.ChatPhotoEmpty(),5,now,1)
        full = types.ChatFull(7,"Group",None,None,available_reactions=types.ChatReactionsNone())
        result = types.messages.ChatFull(full,[peer],[])
        method = rpc.messages.GetFullChatRequest
    else:
        peer = types.Channel(7,"Example",types.ChatPhotoEmpty(),now,access_hash=123,megagroup=kind=="supergroup",broadcast=kind=="channel",username="example")
        full = types.ChannelFull(7,"News",0,0,0,None,None,[],1,linked_chat_id=9,slowmode_seconds=10,
                                 available_reactions=types.ChatReactionsSome([types.ReactionEmoji("X"),types.ReactionCustomEmoji(9007199254740993)]))
        result = types.messages.ChatFull(full,[peer],[])
        method = rpc.channels.GetFullChannelRequest
    client.session.process_entities(result)
    with ledger:
        ledger.execute("INSERT INTO accounts(id,identity) VALUES ('a',42)")
        ledger.execute("INSERT INTO directory_state(account,checked) VALUES ('a',0)")
        ledger.execute("INSERT INTO directory VALUES ('a',?,'old',?,'[]')",(signed,kind))
        ledger.execute("INSERT INTO sources VALUES ('a',?,'local')",(signed,))
        for consumer in ("one","two"):
            ledger.execute("INSERT INTO consumers VALUES (?,?,'live','history','file')",(consumer,hashlib.sha256(consumer.encode()).hexdigest()))
        ledger.execute("INSERT INTO routes VALUES ('one','a',?)",(signed,))
    calls = []

    async def respond(request,ordered=False):
        """Return the selected profile and revoke access during the fourth read.

        :param request: Guarded and resolved profile call.
        :param ordered: Unused batch flag.
        """
        calls.append(type(request))
        if len(calls)==2:
            raise OSError("private failure")
        if len(calls)==3:
            full.id = 8
        if len(calls)==4:
            full.id = 7
            with ledger:
                ledger.execute("DELETE FROM routes")
        return result

    client._transport_send = respond
    path = "/v1/accounts/a/sources/"+signed
    headers = {"Authorization":"Bearer one"}
    try:
        with debug_enabled.set(True):
            server = TestServer(application(ledger,None,clients=clients))
            await server.start_server()
        async with TestClient(server) as api:
            assert (await api.get(path)).status==401
            assert (await api.get(path,headers=headers)).status==503
            clients["a"] = client
            assert (await api.get(path,headers={"Authorization":"Bearer two"})).status==404
            assert (await api.get(path.replace("/a/","/b/"),headers=headers)).status==404
            for bad in ("0","+7","07","9223372036854775808"):
                assert (await api.get("/v1/accounts/a/sources/"+bad,headers=headers)).status==400
            assert not calls
            response = await api.get(path,headers=headers)
            data = await response.json()
            assert response.status==200 and response.headers["Cache-Control"]=="no-store",data
            assert calls==[method]
            assert data["source_id"]==signed and data["kind"]==kind and data["display_name"]=="Example"
            assert data["directory_checked_at"]=="01.01.1970 03:00:00"
            assert all(private not in json.dumps(data) for private in ("secret-number","Unrelated","access_hash"))
            examples = json.loads((Path(__file__).parents[1]/"contract/source-examples.json").read_text(encoding="utf-8"))
            assert set(data)==set(examples[kind])
            if kind=="bot":
                assert data["commands"]==[{"command":"start","description":"Begin"}]
            if kind=="group":
                assert data["member_count"]==5 and data["available_reactions"]=={"mode":"none"}
            if kind in ("channel","supergroup"):
                assert data["linked_source_id"]=="-1000000000009"
                assert data["available_reactions"]["choices"][1]=={"custom_id":"9007199254740993"}
            failure = await api.get(path,headers=headers)
            assert failure.status==503 and "private failure" not in await failure.text()
            assert (await failure.json())["error"]["code"]=="source_temporarily_unavailable"
            with patch("messenger_read_only.http.details",side_effect=errors.FloodWaitError(None,capture=37)):
                assert (await api.get(path,headers=headers)).status==503
            with patch("messenger_read_only.http.details",side_effect=lambda *_: clients.pop("a")):
                assert (await api.get(path,headers=headers)).status==503
            clients["a"] = client
            output = capsys.readouterr().out
            assert all(value not in output for value in ("private failure","Bearer","Example","secret-number","access_hash"))
            records = [json.loads(line) for line in output.splitlines()]
            assert [r["reason"] for r in records]==["client_unavailable","success","OSError","FloodWaitError","client_changed"]
            assert records[3]["retry_after_seconds"]==37
            assert all(r["level"]=="DEBUG" and r["source"]==signed and r["consumer"]=="one" and r["elapsed_ms"]>=0 for r in records)
            assert (await api.get(path,headers=headers)).status==404
            assert (await api.get(path,headers=headers)).status==404
            assert (await api.get(path,headers=headers)).status==404
            assert calls==[method]*4
    finally:
        client.session.close()
