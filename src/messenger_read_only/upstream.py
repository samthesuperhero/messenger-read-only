"""Fail-closed Telethon 1.46.0 boundary for every application-owned account client."""

import asyncio
import copy
import getpass
import re
import sys
from pathlib import Path

import telethon
from telethon import TelegramClient, errors, functions as rpc
from telethon.network.mtprotosender import MTProtoSender
from telethon.tl.alltlobjects import LAYER

from .config import Settings, secret


class PolicyDenied(PermissionError):
    """A request would exceed the permitted read or interactive login scope."""


# These concrete methods cover keepalive, connection discovery, identity, catch-up,
# history, dialog enumeration, peer resolution and existing-session file reads.
READS = frozenset({
    rpc.PingRequest, rpc.help.GetConfigRequest,
    rpc.users.GetUsersRequest, rpc.channels.GetChannelsRequest, rpc.messages.GetChatsRequest,
    rpc.updates.GetStateRequest, rpc.updates.GetDifferenceRequest, rpc.updates.GetChannelDifferenceRequest,
    rpc.messages.GetDialogsRequest, rpc.messages.GetHistoryRequest,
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


class ReadClient(TelegramClient):
    """Check final RPCs immediately before the pinned sender serializes them.

    The update loop starts suspended. The monitor alone releases it after identity
    verification and handler installation. Dialog and login clients keep it suspended.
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
        return await super()._call(sender,request,ordered=ordered,flood_sleep_threshold=flood_sleep_threshold)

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
        sender = FileSender(None,loggers=self._log)
        try:
            await sender.connect(self._connection(dc.ip_address,dc.port,dc.id,loggers=self._log,
                                                  proxy=self._proxy,local_addr=self._local_addr))
            export = rpc.auth.ExportAuthorizationRequest(dc.id)
            self._exports[task] = export
            try:
                authorization = await self(export)
            finally:
                del self._exports[task]
            await sender.initialize_download(self._init_request,authorization)
            return sender
        except BaseException:
            await sender.disconnect()
            raise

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
        identity = human(await self.get_me(),self.expected)
        self._verified = True
        return identity

    def admit_updates(self) -> None:
        """Release queued catch-up after successful monitor verification and registration."""
        if not self._monitor or not self._verified:
            raise PolicyDenied("unverified monitor")
        self._admitted.set()


class ProvisioningClient(ReadClient):
    """A private candidate client whose interactive authorization expires after one attempt."""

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
            await self.send_code_request(phone=phone)
            self._login_methods = ()
            code = getpass.getpass("Login code: ")
            if not re.fullmatch(r"[0-9]+",code):
                raise ValueError("invalid login code")
            try:
                self._login_methods = (rpc.auth.SignInRequest,)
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
