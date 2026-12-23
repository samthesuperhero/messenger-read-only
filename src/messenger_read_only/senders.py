"""Project only the message actor's account-visible metadata without network lookups."""

import json

from telethon import types, utils

# Marked peer ID, public username and display label in inbox column order.
Sender = tuple[str, str | None, str | None]


def profile(entity) -> Sender:
    """Extract a peer's public handle and visible name without contact or session fields.

    :param entity: User, chat or channel returned to this account.
    :returns: Signed peer key and nullable names, preferring the primary username.
    """
    username = getattr(entity,"username",None) or next(
        (u.username for u in getattr(entity,"usernames",None) or () if u.active and u.username),None)
    return str(utils.get_peer_id(entity)),username,utils.get_display_name(entity).strip() or None


def resolve(db, account, message, *, peers=None, owner=None) -> Sender | None:
    """Resolve a full message or compact live update using only same-account data.

    :param db: Ledger connection for local identity and dialog lookups.
    :param account: Verified registration label.
    :param message: Native message, short update or None for a deletion.
    :param peers: Current batch entities indexed by marked ID.
    :param owner: Optional verified self profile for outgoing messages.
    :returns: Sender fields or None when no actor was identified. Ignore signatures and forwards.
    """
    if message is None:
        return None
    outgoing = getattr(message,"out",False)
    if isinstance(message,(types.UpdateShortMessage,types.UpdateShortChatMessage)):
        actor = message.user_id if isinstance(message,types.UpdateShortMessage) else message.from_id
        if outgoing:
            actor = None
    else:
        actor = getattr(message,"sender_id",None)
        if actor is None and getattr(message,"from_id",None):
            actor = utils.get_peer_id(message.from_id)
        if actor is None and not isinstance(getattr(message,"peer_id",None),types.PeerUser):
            return None
    if actor is None and outgoing:
        actor = db.execute("SELECT identity FROM accounts WHERE id=?",(account,)).fetchone()[0]
    if not actor:
        return None
    key = str(actor)
    entity = (peers or {}).get(actor) or getattr(message,"sender",None)
    if isinstance(entity,(types.User,types.Chat,types.Channel)) and utils.get_peer_id(entity)==actor:
        return profile(entity)
    if owner and owner[0]==key:
        return owner
    row = db.execute("SELECT title,usernames FROM directory WHERE account=? AND source=?",(account,key)).fetchone()
    if row:
        names = json.loads(row[1])
        return key,names[0] if names else None,None if row[0]==key and actor>0 else row[0] or None
    return key,None,None
