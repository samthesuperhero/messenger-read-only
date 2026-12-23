"""Durable, account-scoped staging between Telethon difference processing and delivery fan-out."""

import sqlite3
import time
from telethon import types, utils
from telethon.extensions.binaryreader import BinaryReader

from .logs import log
from .senders import resolve


class IngestionError(Exception):
    """Stop dispatch and reconnect from the last safe state after an uncommitted observation."""


class Inbox:
    """Own a single outstanding update batch for one verified, sequential account client."""

    def __init__(self, db: sqlite3.Connection, account: str):
        """Bind the private inbox to an existing account.

        :param db: Shared application database, used only in synchronous transactions.
        :param account: Registered local label already checked against the session.
        """
        self.db = db
        self.account = account
        # Telethon catches callback exceptions. The outer dispatch checks this latch.
        self.failed = False

    def guard(self, handler):
        """Wrap a registered handler so vendor exception handling cannot mask a failed commit.

        :param handler: Async event consumer that completes all writes before returning.
        :returns: Callback for the pinned sequential dispatcher.
        """
        async def guarded(event):
            """Latch any failure before control returns to the vendor dispatcher.

            :param event: Built event or service update.
            """
            try:
                await handler(event)
            except Exception:
                self.failed = True
                raise

        return guarded

    def gap(self) -> None:
        """Report an incomplete upstream difference or a failure before durable staging."""
        log("ingestion","possible_gap",account=self.account)
        with self.db:
            self.db.execute("UPDATE accounts SET gap_at=? WHERE id=?",(time.time(),self.account))

    def channel_gap(self, source: str, *, refresh: bool) -> bool:
        """Record lost channel access and suspend collection in the same ledger transaction.

        :param source: Signed native source ID from the failed channel-difference request.
        :param refresh: Request an immediate directory scan on the first failure in this episode.
        :returns: Whether the reported channel was an active registered source.
        """
        with self.db:
            if not self.db.execute("SELECT 1 FROM active_sources WHERE account=? AND source=?",
                                   (self.account,source)).fetchone():
                return False
            self.db.execute("UPDATE accounts SET gap_at=? WHERE id=?",(time.time(),self.account))
            self.db.execute("DELETE FROM directory WHERE account=? AND source=?",(self.account,source))
            self.db.execute("UPDATE directory_state SET revoked=revoked+1,requested=requested+? WHERE account=?",
                            (int(refresh),self.account))
        log("ingestion","channel_access_gap",account=self.account,source=source)
        return True

    def relevant(self, update) -> bool:
        """Limit durable staging to the monitored sources and potential private deletions.

        :param update: Native update before event construction.
        :returns: Whether a registered handler may need this item. Unscoped deletion
            IDs need attribution after earlier messages in this same batch commit.
        """
        if isinstance(update,types.UpdateDeleteMessages):
            return True
        if isinstance(update,types.UpdateDeleteChannelMessages):
            peer = types.PeerChannel(update.channel_id)
        elif isinstance(update,types.UpdateShortMessage):
            peer = types.PeerUser(update.user_id)
        elif isinstance(update,types.UpdateShortChatMessage):
            peer = types.PeerChat(update.chat_id)
        elif isinstance(update,(types.UpdateNewMessage,types.UpdateNewChannelMessage,
                                types.UpdateEditMessage,types.UpdateEditChannelMessage)):
            peer = update.message.peer_id
        else:
            return False
        return bool(peer and self.db.execute("SELECT 1 FROM active_sources WHERE account=? AND source=?",
                                            (self.account,str(utils.get_peer_id(peer)))).fetchone())

    def stage(self, updates, users=(), chats=(), owner=None) -> bool:
        """Commit the complete relevant batch before handing any item to a handler.

        :param updates: Pinned client's ordered native updates.
        :param users: Account-visible users accompanying this batch.
        :param chats: Group and channel entities from the same batch.
        :param owner: Verified self profile for compact outgoing messages.
        :returns: Whether a batch was written for dispatch.
        :raises IngestionError: A failed stage must never advance the account checkpoint.
        """
        try:
            selected = [item for item in updates if self.relevant(item)]
            if selected:
                peers = {utils.get_peer_id(e):e for e in (*users,*chats) if isinstance(e,(types.User,types.Chat,types.Channel))}
                with self.db:
                    self.db.executemany("INSERT INTO inbox VALUES (?,?,?)",
                                        ((self.account,i,bytes(item)) for i,item in enumerate(selected)))
                    for i,item in enumerate(selected):
                        message = item if isinstance(item,(types.UpdateShortMessage,types.UpdateShortChatMessage)) else getattr(item,"message",None)
                        sender = resolve(self.db,self.account,message,peers=peers,owner=owner)
                        if sender:
                            self.db.execute("INSERT INTO inbox_senders VALUES (?,?,?,?,?)",(self.account,i,*sender))
            return bool(selected)
        except Exception as exc:
            self.failed = True
            log("ingestion","staging_failed",account=self.account,reason=type(exc).__name__)
            self.gap()
            raise IngestionError("inbox staging failed") from exc

    async def dispatch(self, client) -> None:
        """Deliver a staged batch or replay it on a fresh, verified session.

        :param client: Sequential client with all guarded handlers registered.
        :raises IngestionError: Leave the complete batch in place for idempotent replay.
        """
        try:
            # Both first delivery and replay decode the same bytes. Native optional
            # flags must have identical defaults when deriving the event ID.
            rows = self.db.execute("SELECT payload,sender_id,sender_username,sender_display_name FROM inbox LEFT JOIN inbox_senders USING(account,position) WHERE account=? ORDER BY position",(self.account,)).fetchall()
            for row in rows:
                with BinaryReader(row[0]) as reader:
                    update = reader.tgread_object()
                update._entities = {}
                update._mro_sender = row[1:] if row[1] is not None else None
                await client._dispatch_update(update)
                if self.failed:
                    raise IngestionError("handler did not commit")
            if rows:
                with self.db:
                    self.db.execute("DELETE FROM inbox WHERE account=?",(self.account,))
        except Exception as exc:
            self.failed = True
            log("ingestion","replay_required",account=self.account,reason=type(exc).__name__)
            raise IngestionError("inbox delivery failed") from exc
