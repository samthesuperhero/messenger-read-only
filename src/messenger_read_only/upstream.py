"""Fail-closed Telethon 1.46.0 boundary for every application-owned account client."""

import asyncio
import copy
import getpass
import re
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import telethon
from telethon import TelegramClient, errors, functions as rpc, types, utils
from telethon._updates.messagebox import ENTRY_ACCOUNT
from telethon.network.mtprotosender import MTProtoSender
from telethon.tl.alltlobjects import LAYER

from .config import Settings, secret
from .directory import revoke
from .senders import profile
from .ingestion import Inbox
from .logs import log


class PolicyDenied(PermissionError):
    """A request would exceed the permitted read or interactive login scope."""


# These concrete methods cover keepalive, connection discovery, identity, catch-up,
# history, dialog enumeration, peer resolution and existing-session file reads.
READS = frozenset({
    rpc.PingRequest, rpc.help.GetConfigRequest,
    rpc.users.GetUsersRequest, rpc.channels.GetChannelsRequest, rpc.messages.GetChatsRequest,
    rpc.updates.GetStateRequest, rpc.updates.GetDifferenceRequest, rpc.updates.GetChannelDifferenceRequest,
    rpc.users.GetFullUserRequest, rpc.messages.GetFullChatRequest, rpc.channels.GetFullChannelRequest,
    rpc.messages.GetDialogsRequest, rpc.messages.GetDialogFiltersRequest, rpc.messages.GetHistoryRequest,
    rpc.messages.GetMessagesRequest, rpc.channels.GetMessagesRequest, rpc.upload.GetFileRequest,
})
# Only the library's connection and update-suppression wrappers may contain a nested call.
WRAPPERS = (rpc.InvokeWithLayerRequest, rpc.InitConnectionRequest, rpc.InvokeWithoutUpdatesRequest)


def human(identity, expected: int | None) -> int:
    """Check the actual identity returned by the account server.

    :param identity: Current full user object. Missing identity means unauthorized.
    :param expected: Previously registered numeric ID, or None for a new account.
    :returns: Verified human ID.
    :raises PermissionError: Missing, deleted, bot or mismatched account.
    """
    if (getattr(identity,"bot",None) is not False or getattr(identity,"deleted",False)
            or type(getattr(identity,"id",None)) is not int or identity.id <= 0):
        raise PermissionError("human account required")
    if expected is not None and identity.id != expected:
        raise PermissionError("session identity mismatch")
    return identity.id


def prompt_phone() -> str:
    """Collect a non-echoed international number from an interactive operator only.

    :returns: ASCII international digits with the leading plus removed.
    :raises ValueError: Invalid, token-like or noninteractive input, before network access.
    """
    if not sys.stdin.isatty():
        raise ValueError("interactive terminal required")
    phone = getpass.getpass("User phone number (+country code and digits): ")
    if not re.fullmatch(r"\+[1-9][0-9]{6,14}",phone):
        raise ValueError("invalid international number")
    return phone[1:]


class UpdateQueue(asyncio.Queue):
    """Bound native update batches and notify the supervisor when recovery is required."""

    def __init__(self, capacity: int):
        """Initialize a per-session queue.

        :param capacity: Maximum waiting batches before reconnect from the last checkpoint.
        """
        super().__init__(capacity)
        self.overflow = asyncio.Event()

    def put_nowait(self, item) -> None:
        """Latch saturation instead of raising into the sender's suppressed exception path.

        :param item: A decoded socket batch or internal catch-up request.
        """
        if self.full():
            self.overflow.set()
        elif not self.overflow.is_set():
            super().put_nowait(item)


class SecondaryUpdates:
    """Discard secondary copies after transport handling, leaving primary dispatch authoritative."""

    def put_nowait(self, update) -> None:
        """Accept a pushed update without buffering or dispatching it.

        :param update: Decoded update from a file-only connection.
        """


class FileSender(MTProtoSender):
    """Secondary transport for one client, restricted to file reads after a single import."""

    # Consume the import opportunity before awaiting the network, including failed attempts.
    _import_started = False

    def send(self, request, ordered=False):
        """Allow only direct file requests and protocol keepalives on a borrowed connection.

        :param request: Resolved native RPC, never an arbitrary wrapper or batch.
        :param ordered: Native ordering flag.
        :returns: Sender response future.
        """
        if type(request) not in (rpc.upload.GetFileRequest, rpc.PingRequest):
            raise PolicyDenied("secondary transport only permits download reads")
        return super().send(request,ordered=ordered)

    async def initialize_download(self, init, authorization) -> None:
        """Import only the freshly exported account authorization inside a fixed handshake.

        :param init: Primary connection's initialization parameters, copied for concurrency.
        :param authorization: Server response for this file's destination data center.
        """
        if self._import_started or type(init) is not rpc.InitConnectionRequest:
            raise PolicyDenied("invalid download handshake")
        self._import_started = True
        connection = copy.copy(init)
        connection.query = rpc.auth.ImportAuthorizationRequest(id=authorization.id,bytes=authorization.bytes)
        await super().send(rpc.InvokeWithLayerRequest(LAYER,connection))


def carry_checkpoints(previous: Path, candidate: Path, channels: set[int]) -> bool:
    """Seed a verified replacement session with the previous generation's committed positions.

    :param previous: Private session of the previously registered human identity, opened read-only.
    :param candidate: Disconnected, verified session for that same identity, before publication.
    :param channels: Positive native channel IDs for registered sources under this account.
    :returns: Whether a usable account and every requested channel position were available.
        An unreadable old session leaves the candidate baseline intact. A candidate write failure aborts publication.
    """
    try:
        with previous.open("rb") as file:
            if file.read(16) != b"SQLite format 3\x00":
                return False
        with closing(sqlite3.connect(previous.resolve().as_uri()+"?mode=ro",uri=True,timeout=5)) as old:
            positions = old.execute("""SELECT u.id,u.pts,u.qts,u.date,u.seq,e.id,e.hash
                                      FROM update_state u LEFT JOIN entities e ON e.id=-1000000000000-u.id
                                      WHERE typeof(u.pts)='integer' AND u.pts>0 AND u.date>0""").fetchall()
    except (OSError,sqlite3.Error):
        return False
    positions = [row for row in positions if row[0] == 0 or row[0] in channels]
    with closing(sqlite3.connect(candidate.resolve().as_uri()+"?mode=rw",uri=True)) as new, new:
        new.executemany("INSERT OR REPLACE INTO update_state(id,pts,qts,date,seq) VALUES (?,?,?,?,?)",
                        (row[:5] for row in positions))
        new.executemany("INSERT OR IGNORE INTO entities(id,hash) VALUES (?,?)",
                        (row[5:] for row in positions if row[0] and row[5] is not None))
    return {0,*channels} <= {row[0] for row in positions}


class ReadClient(TelegramClient):
    """Check final RPCs immediately before the pinned sender serializes them.

    The update loop starts suspended. The monitor alone releases it after identity
    verification, membership discovery and handler installation. Login clients keep it suspended.
    """

    def __init__(self, cfg: Settings, path: Path, expected: int | None, *, monitor: bool = False):
        """Initialize a guarded session without connecting to the network.

        :param cfg: Validated application credentials and storage paths.
        :param path: Private session database, fresh for interactive provisioning.
        :param expected: Registered user ID or None for first registration.
        :param monitor: Enable catch-up for the daemon's verified sessions.
        """
        if telethon.__version__ != "1.46.0":
            raise PolicyDenied("unreviewed client version")
        self.expected = expected
        # Only a verified daemon client may dispatch events or request file routing.
        self._monitor = monitor
        self._verified = False
        # Only the verified monitor needs the account's own sender fields.
        self.sender_self = None
        # The monitor binds the inbox after verifying the registered human identity.
        self.inbox: Inbox | None = None
        self._batch_pending = False
        # The message box can filter nonzero-pts edits/deletions from difference results.
        self._difference_updates = ()
        # Native channel ID to last safe PTS while membership and difference recovery are unresolved.
        self._channel_recovery: dict[int,int] = {}
        self._admitted = asyncio.Event()
        # Only the foreground login task can issue the particular authentication step.
        self._login_task = None
        self._login_methods = ()
        self._phone_digits = None
        # Track only active, authorized download tasks. No context leaks into child tasks.
        self._downloads = set()
        self._exports = {}
        super().__init__(str(path), cfg.api_id, secret(cfg.hash_file), catch_up=monitor,
                         receive_updates=monitor, sequential_updates=True, request_retries=2,
                         connection_retries=2, flood_sleep_threshold=0)
        # Telethon connect() and its keepalive bypass _call. Guard the actual sender too.
        self._transport_send = self._sender.send
        self._sender.send = self._checked_send
        if monitor:
            self._sender._updates_queue = self._updates_queue = UpdateQueue(cfg.policy.updates_per_account)

    async def get_input_entity(self, peer):
        """Resolve marked numeric IDs without confusing users, groups and channels sharing a raw ID.

        :param peer: A Telethon peer reference. Numeric references use this account's exact session key.
        :returns: Input peer for a guarded read or the native interpretation of a nonnumeric reference.
        :raises ValueError: Native resolution returned a different peer for a marked numeric ID.
        """
        if type(peer) is not int:
            return await super().get_input_entity(peer)
        identifier,kind = utils.resolve_id(peer)
        if kind is types.PeerChat:
            return types.InputPeerChat(identifier)
        key = kind(identifier)
        try:
            return self.session.get_input_entity(key)
        except ValueError:
            resolved = await super().get_input_entity(key)
        if type(resolved) is types.InputPeerSelf or utils.get_peer_id(resolved) != peer:
            raise ValueError("source peer does not match the requested ID")
        return resolved

    def _check(self, request) -> None:
        """Validate one resolved method or nested protocol envelope, denying unknown types.

        :param request: A single concrete request before serialization.
        :raises PolicyDenied: If this call lacks an exact allowlisted type and scope.
        """
        for _ in range(4):
            if type(request) not in WRAPPERS:
                break
            request = request.query
        if type(request) in READS:
            return
        # Folder mute inheritance needs only these three account-wide defaults.
        if type(request) is rpc.account.GetNotifySettingsRequest and type(request.peer) in (
                types.InputNotifyUsers,types.InputNotifyChats,types.InputNotifyBroadcasts):
            return
        if type(request) is rpc.auth.ExportAuthorizationRequest and self._exports.get(asyncio.current_task()) is request:
            return
        if type(request) in self._login_methods and asyncio.current_task() is self._login_task:
            if getattr(request,"phone_number",self._phone_digits) == self._phone_digits:
                return
        raise PolicyDenied("upstream request denied")

    def _checked_send(self, request, ordered: bool = False):
        """Check the entire batch before any member reaches the transport.

        :param request: Single RPC or list/tuple of RPCs.
        :param ordered: Preserve the sender's ordering flag.
        :returns: Native sender future or list of futures.
        """
        for item in request if type(request) in (list,tuple) else (request,):
            self._check(item)
        return self._transport_send(request,ordered=ordered)

    async def _call(self, sender, request, ordered=False, flood_sleep_threshold=None):
        """Reject disallowed methods before entity resolution and forbid unguarded senders.

        :param sender: Only the session's own guarded transport is permitted.
        :param request: Native call or batch to resolve.
        :param ordered: Pass through native request ordering.
        :param flood_sleep_threshold: Library retry threshold in seconds.
        :returns: Decoded response after a second check at the sender.
        """
        if sender is not self._sender and not (
            type(sender) is FileSender and type(request) is rpc.upload.GetFileRequest
            and asyncio.current_task() in self._downloads
            and any(active is sender for _,active in self._borrowed_senders.values())
        ):
            raise PolicyDenied("secondary transport denied")
        for item in request if type(request) in (list,tuple) else (request,):
            self._check(item)
        try:
            result = await super()._call(sender,request,ordered=ordered,flood_sleep_threshold=flood_sleep_threshold)
        except (errors.ChannelPrivateError,errors.ChannelInvalidError):
            if self.inbox and type(request) is rpc.updates.GetChannelDifferenceRequest:
                channel = request.channel.channel_id
                source = str(utils.get_peer_id(types.PeerChannel(channel)))
                if self.inbox.channel_gap(source,refresh=channel not in self._channel_recovery):
                    self._channel_recovery.setdefault(channel,request.pts)
            raise
        if self.inbox and isinstance(result,(types.updates.DifferenceTooLong,types.updates.ChannelDifferenceTooLong)):
            self.inbox.gap()
        if self.inbox and isinstance(result,(types.updates.Difference,types.updates.DifferenceSlice,types.updates.ChannelDifference)):
            self._difference_updates = result.other_updates
        if type(request) is rpc.updates.GetChannelDifferenceRequest and getattr(result,"final",False):
            self._channel_recovery.pop(request.channel.channel_id,None)
        return result

    async def fetch_media(self, message, file, thumb) -> None:
        """Permit secondary file routing only while serving a verified cache miss.

        :param message: Re-read source post matching the requested attachment.
        :param file: Private temporary byte sink.
        :param thumb: Selected photo rendition, or None for a document.
        """
        if not self._admitted.is_set():
            raise PolicyDenied("session not verified")
        task = asyncio.current_task()
        self._downloads.add(task)
        try:
            await self.download_media(message,file=file,thumb=thumb)
        finally:
            self._downloads.discard(task)

    async def _create_exported_sender(self, dc_id):
        """Open a guarded file connection to a server-selected data center.

        :param dc_id: Data center from the attachment or a file migration response.
        :returns: Initialized sender owned by Telethon's borrowed sender pool.
        """
        task = asyncio.current_task()
        if task not in self._downloads:
            raise PolicyDenied("file transfer outside an authorized download")
        dc = await self._get_dc(dc_id)
        sender = FileSender(None,loggers=self._log,updates_queue=SecondaryUpdates())
        try:
            await sender.connect(self._connection(dc.ip_address,dc.port,dc.id,loggers=self._log,
                                                  proxy=self._proxy,local_addr=self._local_addr))
            export = rpc.auth.ExportAuthorizationRequest(dc.id)
            self._exports[task] = export
            try:
                authorization = await self(export)
            finally:
                del self._exports[task]
                self._forget_export(export)
            await sender.initialize_download(self._init_request,authorization)
            return sender
        except BaseException:
            await sender.disconnect()
            raise

    def _forget_export(self, request) -> None:
        """Remove an expired export from the pinned primary transport's replayable state.

        :param request: Exact direct export admitted for the completed or canceled download task.
        Runs synchronously on the sender loop. An already submitted packet may still reach Telegram.
        """
        queue = self._sender._send_queue._deque
        for state in tuple(queue):
            if state.request is request:
                queue.remove(state)
                state.future.cancel()
        for message_id,state in tuple(self._sender._pending_state.items()):
            if state.request is request:
                del self._sender._pending_state[message_id]
                state.future.cancel()

    async def _get_cdn_client(self, cdn_redirect):
        """Prevent creation of a secondary CDN client outside the guarded transport.

        :param cdn_redirect: Untrusted upstream redirect.
        :raises PolicyDenied: Secondary media transport is outside the read scope.
        """
        raise PolicyDenied("secondary media connection denied")

    async def _switch_dc(self, new_dc):
        """Allow phone routing only during interactive authorization of a fresh session.

        :param new_dc: Data center returned by a phone migration response.
        """
        if self._login_task is not asyncio.current_task():
            raise PolicyDenied("automatic session migration denied")
        await super()._switch_dc(new_dc)

    async def _on_login(self, user):
        """Verify identity before the library initializes catch-up for an existing session.

        :param user: Identity discovered during connect or sign-in.
        :returns: Verified native user object.
        """
        human(user,self.expected)
        return await super()._on_login(user)

    async def _save_states_and_entities(self) -> None:
        """Keep all save paths behind the batch barrier, including keepalive and shutdown.

        Dialog clients must never replace a monitor checkpoint with a fresh login state.
        Dialog discovery may seed a previously unknown channel for first catch-up.
        """
        if isinstance(self,ProvisioningClient) or (
            self._admitted.is_set() and self.inbox and not self.inbox.failed
            and not self._batch_pending and not self._updates_queue.overflow.is_set() and self._updates_error is None
        ):
            await super()._save_states_and_entities()
            now = datetime.now(timezone.utc)
            for channel,pts in self._channel_recovery.items():
                self.session.set_update_state(channel,types.updates.State(pts,0,now,0,0))
        elif not self._monitor and self._verified:
            _, channels = self._message_box.session_state()
            for channel,pts in channels.items():
                if self.session.get_update_state(channel) is None:
                    self.session.set_update_state(channel,types.updates.State(pts,0,datetime.now(timezone.utc),0,0))

    async def _preprocess_updates(self, updates, users, chats):
        """Take ownership of a full message-box batch before Telethon can save its new state.

        :param updates: Ordered socket or difference batch after in-memory cursor advancement.
        :param users: Associated native users.
        :param chats: Associated native chats.
        :returns: Empty list because the inbox already dispatched this batch sequentially.
        """
        self._batch_pending = True
        if self.inbox is None:
            raise PolicyDenied("missing verified inbox")
        if self._difference_updates:
            # The library reuses the original objects for accepted other_updates.
            # Process newly recovered posts before their unscoped deletion notices.
            originals = {id(item) for item in self._difference_updates}
            updates = [item for item in updates if id(item) not in originals] + self._difference_updates
            self._difference_updates = ()
        revoke(self.inbox.db,self.inbox.account,chats,updates,self.expected)
        staged = self.inbox.stage(updates,users,chats,self.sender_self)
        await super()._preprocess_updates([],users,chats)
        if staged:
            await self.inbox.dispatch(self)
        self._batch_pending = False
        return []

    def resume_channel_recovery(self) -> None:
        """Restore old channel positions after a complete membership refresh and wake catch-up.

        Retain the old durable position until a final difference arrives. Confirmed membership
        and a current entity hash are required before sending another difference request.
        """
        if not self.inbox:
            return
        pending = self._message_box.getting_diff_for
        resumed = False
        for channel,pts in self._channel_recovery.items():
            source = str(utils.get_peer_id(types.PeerChannel(channel)))
            if channel in pending or not self._mb_entity_cache.get(channel) or not self.inbox.db.execute(
                    "SELECT 1 FROM active_sources WHERE account=? AND source=?",(self.inbox.account,source)).fetchone():
                continue
            self._message_box.map.pop(channel,None)
            self._message_box.try_set_channel_state(channel,pts)
            self._message_box.try_begin_get_diff(channel,"membership verified after channel access failure")
            resumed = True
        if resumed and self._updates_queue.empty():
            self._updates_queue.put_nowait(types.UpdatesTooLong())

    async def catch_up(self) -> None:
        """Request account and known monitored channel differences on startup and reconnect."""
        if self.inbox:
            _, channels = self._message_box.session_state()
            sources = {row[0] for row in self.inbox.db.execute("SELECT source FROM active_sources WHERE account=?",(self.inbox.account,))}
            for channel in channels:
                if str(utils.get_peer_id(types.PeerChannel(channel))) in sources:
                    if self._mb_entity_cache.get(channel):
                        self._message_box.try_begin_get_diff(channel,"monitored channel recovery")
                    else:
                        self.inbox.gap()
        if asyncio.current_task() is self._updates_handle:
            # The initial native loop checks differences before dequeuing live traffic.
            self._message_box.try_begin_get_diff(ENTRY_ACCOUNT,"account startup recovery")
        else:
            self._updates_queue.put_nowait(types.UpdatesTooLong())

    async def wait_for_disconnect(self) -> None:
        """Stop the monitor on queue saturation and recover through existing difference handling."""
        overflow = asyncio.create_task(self._updates_queue.overflow.wait())
        disconnected = self.disconnected
        try:
            await asyncio.wait((overflow,disconnected),return_when=asyncio.FIRST_COMPLETED)
            if self._updates_queue.overflow.is_set():
                self.inbox.failed = True
                log("ingestion","queue_saturated",account=self.inbox.account)
                self.inbox.gap()
            elif disconnected.done():
                await disconnected
        finally:
            overflow.cancel()
            await asyncio.gather(overflow,return_exceptions=True)

    async def _handle_auto_reconnect(self) -> None:
        """Revalidate the human identity before requesting immediate difference recovery."""
        if not self._admitted.is_set():
            return
        try:
            async with asyncio.timeout(45):
                await self.verify()
                if self.inbox:
                    # Reconcile the directory promptly after a transport interruption.
                    with self.inbox.db:
                        self.inbox.db.execute("UPDATE directory_state SET requested=requested+1 WHERE account=?",(self.inbox.account,))
                await self.catch_up()
        except Exception as exc:
            if self.inbox:
                log("ingestion","reconnect_failed",account=self.inbox.account,reason=type(exc).__name__)
            await self.disconnect()

    def unfinished_batch(self) -> bool:
        """Expose a failed batch to the supervisor even when Telethon swallowed the exception."""
        return self._batch_pending or bool(self.inbox and self.inbox.failed)

    async def _update_loop(self) -> None:
        """Hold queued updates until the monitor validates the session and installs handlers."""
        await self._admitted.wait()
        await super()._update_loop()

    async def verify(self) -> int:
        """Verify an already registered session without any interactive login.

        :returns: Registered human identity from an authenticated server read.
        """
        if self.expected is None:
            raise PermissionError("unregistered session")
        me = await self.get_me()
        identity = human(me,self.expected)
        if self._monitor and isinstance(me,types.User):
            self.sender_self = profile(me)
        self._verified = True
        return identity

    def admit_updates(self) -> None:
        """Release queued catch-up after successful monitor verification and registration."""
        if not self._monitor or not self._verified:
            raise PolicyDenied("unverified monitor")
        self._admitted.set()


class ProvisioningClient(ReadClient):
    """A private candidate client whose interactive authorization expires after one attempt."""

    # Sign-in can succeed upstream even when local validation or publication fails.
    authorization_possible = False

    async def authorize(self, phone: str) -> int:
        """Request a code for the operator's validated phone, optionally completing 2FA.

        :param phone: Canonical digits from the terminal prompt, without the plus sign.
        :returns: Verified server user ID matching both the phone and any registered label.
        :raises PermissionError: A candidate is already authorized or fails identity checks.
        """
        if not sys.stdin.isatty() or not re.fullmatch(r"[1-9][0-9]{6,14}",phone):
            raise PermissionError("interactive phone login required")
        await self.connect()
        if await self.get_me() is not None:
            raise PermissionError("candidate already authorized")
        self._login_task = asyncio.current_task()
        self._phone_digits = phone
        try:
            self._login_methods = (rpc.auth.SendCodeRequest,)
            try:
                await self.send_code_request(phone=phone)
            except RuntimeError:
                # Pinned Telethon raises RuntimeError on immediate SentCodeSuccess.
                self.authorization_possible = True
                raise
            self._login_methods = ()
            code = getpass.getpass("Login code: ")
            if not re.fullmatch(r"[0-9]+",code):
                raise ValueError("invalid login code")
            try:
                self._login_methods = (rpc.auth.SignInRequest,)
                self.authorization_possible = True
                await self.sign_in(phone=phone,code=code)
            except errors.SessionPasswordNeededError:
                self._login_methods = ()
                password = getpass.getpass("Two-step verification password: ")
                self._login_methods = (rpc.account.GetPasswordRequest,rpc.auth.CheckPasswordRequest)
                await self.sign_in(password=password)
        finally:
            self._login_methods = ()
            self._login_task = self._phone_digits = None
        identity = await self.get_me()
        user_id = human(identity,self.expected)
        if identity.phone != phone:
            raise PermissionError("unexpected account phone")
        return user_id
