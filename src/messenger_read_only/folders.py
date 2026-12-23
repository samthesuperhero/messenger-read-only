"""Resolve read-only Telegram chat filters against eligible account dialogs."""

import asyncio
import time

from telethon import errors, functions, types, utils


# These account-wide failures belong to Monitor.supervise even when raised
# during optional reads. Catch them before their OSError and RPCError bases.
SUPERVISED_ERRORS = (PermissionError,errors.UnauthorizedError,errors.AuthKeyError,errors.FloodError)


def peer_ids(peers):
    """Convert filter peers to marked directory keys in native order.

    :param peers: Native pinned, included or excluded peers. Self is never eligible.
    :returns: Signed decimal strings, keeping overlapping peer namespaces distinct.
    :raises ValueError: An unresolved peer makes the filter unsafe to import.
    """
    return [str(utils.get_peer_id(peer)) for peer in peers if not isinstance(peer,types.InputPeerSelf)]


def category(kind,entity):
    """Classify a verified dialog for automatic inclusion.

    :param kind: Directory conversation type.
    :param entity: Native full entity providing contact status for human peers.
    :returns: Name of the matching regular filter flag.
    """
    if kind=="private":
        return "contacts" if entity.contact else "non_contacts"
    return {"bot":"bots","group":"groups","supergroup":"groups","channel":"broadcasts"}[kind]


async def muted(client,kind,dialog,defaults,now,deadline):
    """Resolve an explicit mute override or read the inherited category setting once per scan.

    :param client: Verified account client.
    :param kind: Directory kind determining the notification scope.
    :param dialog: Native dialog with peer notification settings.
    :param defaults: Per-scan cache keyed by scope class, with None marking a failed read.
    :param now: Snapshot time in Unix seconds.
    :param deadline: Absolute asyncio loop time in seconds bounding all optional reads.
    :returns: Whether notifications are muted at the snapshot time.
    :raises ValueError: Required defaults could not be read.
    """
    until = dialog.notify_settings.mute_until
    if until is None:
        scope = {"channel":types.InputNotifyBroadcasts,"group":types.InputNotifyChats,
                 "supergroup":types.InputNotifyChats}.get(kind,types.InputNotifyUsers)
        if scope not in defaults:
            defaults[scope] = None
            # Reserve time for other categories. A timed-out scope stays unavailable
            # for this scan without invalidating filters that never consult it.
            start = asyncio.get_running_loop().time()
            if start>=deadline:
                raise TimeoutError("Folder read budget exhausted")
            async with asyncio.timeout_at(min(deadline,start+2)):
                settings = await client(functions.account.GetNotifySettingsRequest(scope()))
            if not isinstance(settings,types.PeerNotifySettings):
                raise ValueError("Missing notification defaults")
            defaults[scope] = settings
        if defaults[scope] is None:
            raise ValueError("Notification defaults unavailable")
        until = defaults[scope].mute_until
    return until is not None and until.timestamp()>now


async def members(client,rule,dialogs,defaults,now,deadline):
    """Apply explicit exclusions before pins and inclusions, then automatic filter rules.

    :param client: Verified account client for inherited mute reads only.
    :param rule: One regular or shared filter.
    :param dialogs: Ordered marked IDs mapped to directory kind, entity and native dialog metadata.
    :param defaults: Mutable notification cache shared by this account scan.
    :param now: Snapshot time in Unix seconds.
    :param deadline: Absolute asyncio loop time in seconds limiting inherited mute reads.
    :returns: Unique eligible keys with pins first and remaining dialogs in scan order.
    """
    pins = peer_ids(rule.pinned_peers)
    included = set(peer_ids(rule.include_peers)).union(pins)
    shared = isinstance(rule,types.DialogFilterChatlist)
    excluded = set() if shared else set(peer_ids(rule.exclude_peers))
    result = dict.fromkeys(key for key in pins if key in dialogs and key not in excluded)
    for key,(kind,entity,dialog) in dialogs.items():
        if key in excluded:
            continue
        if key in included:
            result[key] = None
            continue
        if shared or not getattr(rule,category(kind,entity)):
            continue
        if rule.exclude_archived and dialog.folder_id==1:
            continue
        if rule.exclude_read or rule.exclude_muted:
            mention = dialog.unread_mentions_count>0
            if rule.exclude_read and not (dialog.unread_count or dialog.unread_mark or mention):
                continue
            if rule.exclude_muted and not (mention and dialog.folder_id!=1) and await muted(client,kind,dialog,defaults,now,deadline):
                continue
        result[key] = None
    return list(result)


async def snapshot(client,account,dialogs):
    """Read custom folders without letting optional network failures block dialog publication.

    :param client: Guarded session owned by the daemon.
    :param account: Verified account label for both SQL row sets.
    :param dialogs: Eligible metadata keyed by marked source ID. Never persisted as native objects.
    :returns: Folder and membership rows, or None when the folder list is unavailable.
    :raises PermissionError: Local read policy denied a request.
    :raises errors.UnauthorizedError: The session requires operator attention.
    :raises errors.AuthKeyError: The server rejected the account authorization key.
    :raises errors.FloodError: The account supervisor must handle rate limiting.
    """
    folders,links,defaults,seen = [],[],{},set()
    now = time.time()
    deadline = asyncio.get_running_loop().time()+8
    try:
        async with asyncio.timeout_at(deadline):
            response = await client(functions.messages.GetDialogFiltersRequest())
        for position,rule in enumerate(response.filters):
            if isinstance(rule,types.DialogFilterDefault):
                continue
            if not isinstance(rule,(types.DialogFilter,types.DialogFilterChatlist)) or rule.id in seen:
                return None
            seen.add(rule.id)
            kind = "shared" if isinstance(rule,types.DialogFilterChatlist) else "regular"
            try:
                keys = await members(client,rule,dialogs,defaults,now,deadline)
            except SUPERVISED_ERRORS:
                raise
            except (errors.RPCError,OSError,ValueError,TypeError,AttributeError):
                status = "unavailable"
            else:
                status = "ready"
                links.extend((account,rule.id,key,i) for i,key in enumerate(keys))
            folders.append((account,rule.id,rule.title.text,position,kind,status))
    except SUPERVISED_ERRORS:
        raise
    except (errors.RPCError,OSError,ValueError,TypeError,AttributeError):
        return None
    return folders,links
