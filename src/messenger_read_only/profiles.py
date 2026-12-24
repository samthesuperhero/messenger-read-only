"""Project a single authorized full profile onto the consumer field allowlist."""

import time

from telethon import functions as rpc, types, utils

from .config import stamp
from .directory import departed


class IncompleteProfile(OSError):
    """The provider returned a minimal peer without complete profile metadata."""


def reactions(policy):
    """Convert a native reaction policy to JSON, preserving absent and disabled states.

    :param policy: Optional reaction setting on a group or channel.
    :returns: A mode with optional custom support or a list of typed choices, or None for unknown policies.
    """
    if isinstance(policy,types.ChatReactionsNone):
        return {"mode":"none"}
    if isinstance(policy,types.ChatReactionsAll):
        return {"mode":"all","allow_custom":bool(policy.allow_custom)}
    if isinstance(policy,types.ChatReactionsSome):
        choices = []
        for item in policy.reactions:
            if isinstance(item,types.ReactionEmoji):
                choices.append({"emoji":item.emoticon})
            elif isinstance(item,types.ReactionCustomEmoji):
                choices.append({"custom_id":str(item.document_id)})
            elif isinstance(item,types.ReactionPaid):
                choices.append({"paid":True})
            else:
                return None
        return {"mode":"some","choices":choices}
    return None


async def details(client, signed: int, kind: str) -> dict:
    """Read the exact session peer and discard unrelated entities and sensitive fields.

    :param client: Verified account client with guarded RPCs.
    :param signed: Nonzero marked source ID authorized by the HTTP handler.
    :param kind: Current directory classification for that account.
    :returns: JSON-ready profile with string IDs and durations in seconds.
    :raises KeyError: Missing, inaccessible or mismatched peer.
    :raises OSError: Incomplete profile. Native transport errors propagate to the handler.
    """
    raw, namespace = utils.resolve_id(signed)
    if namespace is types.PeerUser:
        result = await client(rpc.users.GetFullUserRequest(await client.get_input_entity(signed)))
        full, peers = result.full_user, result.users
    elif namespace is types.PeerChat:
        result = await client(rpc.messages.GetFullChatRequest(raw))
        full, peers = result.full_chat, result.chats
    else:
        result = await client(rpc.channels.GetFullChannelRequest(await client.get_input_entity(signed)))
        full, peers = result.full_chat, result.chats
    peer = next((p for p in peers if utils.get_peer_id(p)==signed),None)
    if full.id != raw or peer is None or departed(peer):
        raise KeyError
    if getattr(peer,"min",False):
        raise IncompleteProfile
    if isinstance(peer,types.User):
        if peer.deleted or peer.is_self or kind != ("bot" if peer.bot else "private"):
            raise KeyError
        name = utils.get_display_name(peer).strip() or peer.username or str(raw)
    elif isinstance(peer,(types.Chat,types.Channel)):
        if kind != ("group" if isinstance(peer,types.Chat) else "supergroup" if peer.megagroup or peer.gigagroup else "channel"):
            raise KeyError
        name = peer.title
    else:
        raise KeyError

    names = [peer.username] if getattr(peer,"username",None) else []
    names.extend(u.username for u in getattr(peer,"usernames",None) or () if u.active and u.username not in names)
    data = dict(display_name=name,usernames=names,observed_at=stamp(time.time()),about=full.about,
                pinned_post_id=str(full.pinned_msg_id) if full.pinned_msg_id else None,
                auto_delete_seconds=full.ttl_period,
                has_photo=isinstance(peer.photo,(types.UserProfilePhoto,types.ChatPhoto)))
    if kind != "group":
        data.update(verified=bool(peer.verified),restricted=bool(peer.restricted),scam=bool(peer.scam),fake=bool(peer.fake))
    if kind in ("private","bot"):
        data.update(first_name=peer.first_name,last_name=peer.last_name)
        if kind=="bot":
            info = full.bot_info
            commands = info.commands if info else None
            data.update(bot_description=info.description if info else None,
                        commands=[dict(command=c.command,description=c.description) for c in commands] if commands is not None else None,
                        supports_groups=not peer.bot_nochats,reads_group_history=bool(peer.bot_chat_history),
                        inline_placeholder=peer.bot_inline_placeholder,has_main_app=bool(peer.bot_has_main_app),
                        supports_business=bool(peer.bot_business))
    else:
        data.update(member_count=getattr(full,"participants_count",None),forwarding_restricted=bool(peer.noforwards),
                    available_reactions=reactions(full.available_reactions))
        if data["member_count"] is None:
            data["member_count"] = peer.participants_count
        if kind != "group":
            data.update(admin_count=full.admins_count,online_count=full.online_count,
                        linked_source_id=str(utils.get_peer_id(types.PeerChannel(full.linked_chat_id))) if full.linked_chat_id else None,
                        join_approval=bool(peer.join_request))
            if kind=="channel":
                data.update(signatures=bool(peer.signatures),signature_profiles=bool(peer.signature_profiles))
            else:
                data.update(forum=bool(peer.forum),slow_mode_seconds=full.slowmode_seconds)
    return data
