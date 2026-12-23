"""Account-local discovery, daemon refresh coordination and verified registration."""

import asyncio
import json
import re
import sys
import time
import unicodedata

from .config import stamp


class DirectoryError(ValueError):
    """Operator-safe diagnostic containing no raw upstream error or supplied link."""


class FolderUnavailable(DirectoryError):
    """A missing or incomplete cached result that registration may refresh once."""

    def __init__(self,message,folder_id=None):
        """Preserve the ID even when a rule cannot provide its membership.

        :param message: Safe diagnostic for the CLI.
        :param folder_id: Known filter ID or None when there is no cached identity.
        """
        super().__init__(message)
        self.folder_id = folder_id


def departed(entity):
    """Recognize explicit loss of membership, including replaced basic groups.

    :param entity: Native chat metadata from a dialog or update batch.
    :returns: True for inaccessible, departed, deactivated or migrated peers.
    """
    from telethon import types
    return isinstance(entity,(types.ChatForbidden,types.ChannelForbidden,types.ChatEmpty)) or (
        isinstance(entity,(types.Chat,types.Channel)) and
        (entity.left or getattr(entity,"deactivated",False) or getattr(entity,"migrated_to",None) is not None
         or getattr(getattr(entity,"banned_rights",None),"view_messages",False))
    )


def revoke(db,account,chats,updates,identity):
    """Suspend departed sources before processing associated live messages.

    :param db: Daemon ledger, idle before this synchronous transaction.
    :param account: Verified account label.
    :param chats: Native chat metadata accompanying the live batch.
    :param updates: Ordered batch, including participant removals when available.
    :param identity: Verified human ID, so other users leaving never remove a source.
    """
    from telethon import types, utils
    removed = {str(utils.get_peer_id(entity)) for entity in chats if departed(entity)}
    for update in updates:
        if isinstance(update,types.UpdateChatParticipantDelete) and update.user_id==identity:
            removed.add(str(utils.get_peer_id(types.PeerChat(update.chat_id))))
        if isinstance(update,types.UpdateChannelParticipant) and update.user_id==identity:
            member = update.new_participant
            if member is None or isinstance(member,types.ChannelParticipantLeft) or getattr(member,"left",False):
                removed.add(str(utils.get_peer_id(types.PeerChannel(update.channel_id))))
        if isinstance(update,(types.UpdateNewMessage,types.UpdateNewChannelMessage)):
            message = update.message
            if isinstance(message,types.MessageService) and isinstance(message.action,types.MessageActionChatDeleteUser) and message.action.user_id==identity:
                removed.add(str(utils.get_peer_id(message.peer_id)))
    if removed:
        with db:
            db.executemany("DELETE FROM directory WHERE account=? AND source=?",[(account,source) for source in removed])
            db.execute("UPDATE directory_state SET revoked=revoked+1 WHERE account=?",(account,))


async def refresh(db,account,client):
    """Replace one complete directory without holding a transaction during network I/O.

    :param db: Daemon ledger. A failed dialog scan preserves the prior snapshot.
        Optional folder read failures publish eligible dialogs with folder discovery unavailable.
    :param account: Label verified by the caller before discovery.
    :param client: Existing guarded account connection, including archived dialogs.
    :returns: False if a departure invalidated this scan.
    """
    from telethon import types, utils
    from .folders import snapshot
    with db:
        db.execute("INSERT OR IGNORE INTO directory_state(account) VALUES (?)",(account,))
        ticket,revoked = db.execute("SELECT requested,revoked FROM directory_state WHERE account=?",(account,)).fetchone()
    rows = {}
    dialogs = {}
    async with asyncio.timeout(120):
        async for dialog in client.iter_dialogs(folder=None):
            entity = dialog.entity
            if departed(entity) or getattr(entity,"min",False):
                continue
            if isinstance(entity,types.User):
                if entity.is_self or entity.deleted or entity.access_hash is None:
                    continue
                kind = "bot" if entity.bot else "private"
                title = utils.get_display_name(entity).strip() or entity.username or str(entity.id)
            elif isinstance(entity,types.Chat):
                kind = "group"
                title = entity.title
            elif isinstance(entity,types.Channel) and (entity.megagroup or entity.gigagroup or entity.broadcast):
                kind = "supergroup" if entity.megagroup or entity.gigagroup else "channel"
                title = entity.title
            else:
                continue
            source = str(utils.get_peer_id(entity))
            names = [entity.username] if getattr(entity,"username",None) else []
            names.extend(u.username for u in getattr(entity,"usernames",None) or () if u.active and u.username not in names)
            rows[source] = (account,source,title,kind,json.dumps(names))
            dialogs[source] = (kind,entity,getattr(dialog,"dialog",None))
    filters = await snapshot(client,account,dialogs)
    with db:
        changed = db.execute("UPDATE directory_state SET completed=?,checked=?,generation=generation+1,folders_ready=? WHERE account=? AND revoked=?",
                             (ticket,time.time(),filters is not None,account,revoked))
        if not changed.rowcount:
            return False
        db.execute("DELETE FROM directory WHERE account=?",(account,))
        db.executemany("INSERT INTO directory VALUES (?,?,?,?,?)",rows.values())
        if filters is not None:
            db.execute("DELETE FROM directory_folders WHERE account=?",(account,))
            db.executemany("INSERT INTO directory_folders VALUES (?,?,?,?,?,?)",filters[0])
            db.executemany("INSERT INTO directory_folder_members VALUES (?,?,?,?)",filters[1])
        else:
            # The directory deletion cascades to all members. Retain only the last
            # identities to detect title reassignment when a later scan recovers.
            db.execute("UPDATE directory_folders SET resolution_status='unavailable' WHERE account=?",(account,))
    return True


async def maintain(db,account,client,minutes,after_refresh=None):
    """Handle operator tickets and scheduled refreshes until disconnection.

    :param db: Shared daemon connection after initial discovery.
    :param account: Registered label for this worker only.
    :param client: Verified running client used for all reads.
    :param minutes: Positive interval between successful scans.
    :param after_refresh: Optional synchronous callback after a verified snapshot is published.
    """
    due = time.monotonic()+minutes*60
    while True:
        await asyncio.sleep(1)
        if time.monotonic() >= due or db.execute("SELECT 1 FROM directory_state WHERE account=? AND requested>completed",(account,)).fetchone():
            if await refresh(db,account,client):
                if after_refresh:
                    after_refresh()
                due = time.monotonic()+minutes*60
            else:
                due = 0


def online(db,account):
    """Require a running service and an online verified identity for registration.

    :param db: CLI ledger.
    :param account: One explicitly selected account label.
    """
    if not db.execute("SELECT 1 FROM accounts,runtime WHERE id=? AND state='online' AND heartbeat>?",(account,time.time()-30)).fetchone():
        raise DirectoryError("Account unavailable. Check service and account status.")


def request_refresh(db,account):
    """Wait for a complete scan started after this request, never opening a session.

    :param db: CLI ledger, unlocked between short polling reads.
    :param account: Single online label.
    :raises DirectoryError: No fresh result before timeout or account unavailable.
    """
    with db:
        db.execute("BEGIN IMMEDIATE")
        online(db,account)
        ticket = db.execute("UPDATE directory_state SET requested=requested+1 WHERE account=? RETURNING requested",(account,)).fetchone()
        if not ticket:
            raise DirectoryError("Directory unavailable. Check account status.")
    # Allow 120 seconds for dialogs, eight for optional folders and scheduling overhead.
    deadline = time.monotonic()+138
    while time.monotonic()<deadline:
        online(db,account)
        if db.execute("SELECT 1 FROM directory_state WHERE account=? AND completed>=?",(account,ticket[0])).fetchone():
            return
        time.sleep(0.2)
    raise DirectoryError("Directory refresh timed out. No registration made.")


def selector(query):
    """Parse local text, exact handles and public or private post links without URL access.

    :param query: Operator search string, or None to list the account.
    :returns: Selector category and normalized search value.
    """
    if query is None:
        return "title",""
    value = query.strip().casefold()
    if not value:
        raise DirectoryError("Enter a name, username or message link.")
    if re.match(r"^(?:https?://)?(?:www\.)?t\.me/",value):
        path = re.split(r"[?#]",value,maxsplit=1)[0].rstrip("/").split("t.me/",1)[1]
        if path.startswith(("+","joinchat/")) or path == "joinchat":
            raise DirectoryError("Invitation links are unsupported. Search by conversation name.")
        private = re.fullmatch(r"c/([1-9][0-9]{0,11})/[1-9][0-9]*",path)
        if private:
            return "source",str(-1000000000000-int(private[1]))
        public = re.fullmatch(r"([a-z][a-z0-9_]*)(?:/[1-9][0-9]*)?",path)
        if not public:
            raise DirectoryError("Unsupported link. Search by conversation name.")
        return "username",public[1]
    if value.startswith("@"):
        if not re.fullmatch(r"@[a-z][a-z0-9_]*",value):
            raise DirectoryError("Invalid username.")
        return "username",value[1:]
    if "://" in value:
        raise DirectoryError("Unsupported link. Search by conversation name.")
    return "title",value


def search(db,account,query,folder_id=None):
    """Find eligible entries locally without searching other identities.

    :param db: CLI ledger containing the last complete snapshot.
    :param account: Required registered label.
    :param query: Search expression or None for all eligible dialogs.
    :param folder_id: Optional resolved local filter ID. Include registration status for folder previews.
    :returns: Stable numbered candidates with signed IDs and monitoring flags.
    """
    mode,value = selector(query)
    state = db.execute("SELECT checked FROM directory_state WHERE account=?",(account,)).fetchone()
    if not state or not state[0]:
        raise DirectoryError("Directory not ready. Check account status and run source-refresh.")
    matches = []
    for row in db.execute("""SELECT d.*,s.source IS NOT NULL AS monitored,r.source IS NOT NULL AS registered FROM directory d
                             LEFT JOIN enabled_sources s USING(account,source)
                             LEFT JOIN sources r USING(account,source)
                             LEFT JOIN directory_folder_members m ON m.account=d.account AND m.source=d.source AND m.folder_id=?
                             WHERE d.account=? AND (? IS NULL OR m.source IS NOT NULL) ORDER BY m.position,d.title,d.source""",(folder_id,account,folder_id)):
        names = json.loads(row["usernames"])
        if (mode=="source" and value==row["source"] or
            mode=="title" and value in row["title"].casefold() or
            mode!="source" and value in [name.casefold() for name in names]):
            matches.append(dict(source_id=row["source"],name=row["title"],kind=row["kind"],usernames=names,monitored=bool(row["monitored"])))
            if folder_id is not None:
                matches[-1]["status"] = "REGISTERED" if row["monitored"] else "DISABLED" if row["registered"] else "NEW"
    return matches


def display(value):
    """Make an untrusted title or username safe for a single terminal line.

    :param value: Native text that may include escape sequences or bidi controls.
    :returns: Printable text without formatting controls.
    """
    return "".join(c if c.isprintable() and unicodedata.category(c)!="Cf" else "?" for c in value)


def choose(db,account,query,interactive,consumer=None):
    """Show scoped matches and optionally require an explicit selection and confirmation.

    :param db: CLI ledger.
    :param account: Selected label.
    :param query: Local search expression.
    :param interactive: Require confirmation before returning a candidate.
    :param consumer: Optional destination included in the confirmation.
    :returns: Selected candidate or None for listing only.
    """
    matches = search(db,account,query)
    checked = db.execute("SELECT checked FROM directory_state WHERE account=?",(account,)).fetchone()[0]
    print(f"Account {account}   Directory {stamp(checked)} MSK   Matches {len(matches)}")
    if not matches:
        raise DirectoryError("No matching existing conversation. Check this account in the official client and run source-refresh.")
    print(" #  TYPE         SOURCE ID         MONITORED  NAME / USERNAMES")
    for i,item in enumerate(matches,1):
        handles = " ".join("@"+display(name) for name in item["usernames"])
        print(f"{i:2}  {item['kind']:<11}  {item['source_id']:<16}  {'YES' if item['monitored'] else 'NO':<9}  {display(item['name'])} {handles}")
    if not interactive:
        return None
    if not sys.stdin.isatty():
        raise DirectoryError("Interactive registration requires a terminal.")
    index = "1" if len(matches)==1 else input("Select number (0 cancels): ").strip()
    if not index.isdecimal() or len(index)>9 or not 1<=int(index)<=len(matches):
        raise DirectoryError("Selection cancelled or invalid.")
    item = matches[int(index)-1]
    grant = f" and grant access to {consumer}" if consumer else ""
    if input(f"Monitor #{index} {display(item['name'])} ({item['source_id']}) on {account}{grant}? [y/N] ").strip().casefold() not in ("y","yes"):
        raise DirectoryError("Cancelled.")
    return item


def register(db,args):
    """Recheck the existing conversation after selection and atomically persist the source and optional route.

    :param db: CLI ledger. Never hold a write lock during prompts or upstream reads.
    :param args: Parsed source-add or subscribe options scoped to one account.
    """
    account = args.account
    adding = args.action=="source-add"
    selected = None
    if adding and args.find is not None:
        if args.source is not None or args.name is not None:
            raise DirectoryError("Use either --find or a signed ID and display name.")
        selected = choose(db,account,args.find,True,args.consumer)
        source,name = selected["source_id"],selected["name"]
    else:
        if adding and (args.source is None or not args.name or not args.name.strip()):
            raise DirectoryError("Supply a signed ID and display name or use --find.")
        source = str(args.source)
        if adding:
            name = args.name
    request_refresh(db,account)
    with db:
        db.execute("BEGIN IMMEDIATE")
        online(db,account)
        row = db.execute("SELECT * FROM directory WHERE account=? AND source=?",(account,source)).fetchone()
        if not row:
            raise DirectoryError("Conversation missing from this account's current directory. No changes made.")
        if selected and (row["title"],row["kind"],json.loads(row["usernames"])) != (name,selected["kind"],selected["usernames"]):
            raise DirectoryError("Conversation details changed. Search and confirm again.")
        if adding:
            db.execute("INSERT INTO sources VALUES (?,?,?) ON CONFLICT(account,source) DO UPDATE SET label=excluded.label",(account,source,name))
        elif not db.execute("SELECT 1 FROM sources WHERE account=? AND source=?",(account,source)).fetchone():
            raise DirectoryError("Register this source before subscribing.")
        if args.consumer:
            if not db.execute("SELECT 1 FROM consumers WHERE id=?",(args.consumer,)).fetchone():
                raise DirectoryError("Unknown consumer. No changes made.")
            db.execute("INSERT OR IGNORE INTO routes VALUES (?,?,?)",(args.consumer,account,source))
        enabled = db.execute("SELECT 1 FROM enabled_sources WHERE account=? AND source=?",(account,source)).fetchone()
    print(f"{'Monitoring' if enabled else 'Still disabled:'} {source} on {account}." + (f" Subscribed {args.consumer}." if args.consumer else ""))


def set_enabled(db, account: str, selector: str, enabled: bool, by_label: bool = False) -> str:
    """Resolve a registration and change its pause marker atomically, even offline.

    :param db: Idle product connection. A writer lock serializes renames and concurrent toggles.
    :param account: Operator account label limiting the lookup to one registration namespace.
    :param selector: Signed decimal ID or exact, case-sensitive registered display label.
    :param enabled: True to resume existing grants and monitoring when membership permits.
    :param by_label: Force label lookup for numeric display names.
    :returns: Canonical signed ID, including on repeated requests.
    :raises DirectoryError: Missing or ambiguous registration. No state is changed.
    """
    with db:
        db.execute("BEGIN IMMEDIATE")
        column = "source" if not by_label and re.fullmatch(r"-?[0-9]+",selector) else "label"
        rows = db.execute(f"SELECT source FROM sources WHERE account=? AND {column}=? LIMIT 2",(account,selector)).fetchall()
        if not rows:
            raise DirectoryError("Unknown registered source. Check status or use --label for a numeric label.")
        if len(rows)>1:
            raise DirectoryError("Ambiguous label. Specify the signed source ID.")
        source = rows[0][0]
        if enabled:
            db.execute("DELETE FROM disabled_sources WHERE account=? AND source=?",(account,source))
        else:
            db.execute("INSERT OR IGNORE INTO disabled_sources(account,source) VALUES (?,?)",(account,source))
        return source


def folder_rows(db,account,*,retain_identity=False):
    """Read account folders and disjoint counts inside the caller's snapshot.

    :param db: CLI connection with a read or write transaction.
    :param account: Selected account label.
    :param retain_identity: Allow unavailable headers solely for binding a retry to a known ID.
    :returns: Directory timestamp and ordered folder summaries.
    :raises DirectoryError: No valid folder scan exists.
    """
    state = db.execute("SELECT checked,folders_ready FROM directory_state WHERE account=?",(account,)).fetchone()
    if not state or (not state["folders_ready"] and not retain_identity):
        raise FolderUnavailable("Folders unavailable. Check account status and run source-refresh.")
    rows = db.execute("""SELECT f.*,count(m.source)-count(s.source) AS available,
                          count(s.source)-count(x.source) AS registered,count(x.source) AS disabled
                          FROM directory_folders f LEFT JOIN directory_folder_members m USING(account,folder_id)
                          LEFT JOIN sources s USING(account,source) LEFT JOIN disabled_sources x USING(account,source)
                          WHERE f.account=? GROUP BY f.account,f.folder_id ORDER BY f.position""",(account,)).fetchall()
    return state["checked"],rows


def folder_title(value):
    """Render a title on one terminal line, preserving emoji joined by U+200D.

    :param value: Untrusted Telegram folder title.
    :returns: Title with terminal and directional controls replaced, including inside emoji sequences.
    """
    return "\u200d".join(display(part) for part in value.split("\u200d"))


def folder_name_key(value):
    """Normalize a case-insensitive title selector without changing the stored title.

    :param value: Telegram title or operator-supplied folder name.
    :returns: Trimmed NFC text after Unicode case folding. Exact title guards bypass this conversion.
    """
    return unicodedata.normalize("NFC",value.strip().casefold())


def folder_collision_keys(value):
    """Identify ambiguous names without ever selecting a folder by a lossy representation.

    :param value: Original title or selector, including any invisible formatting.
    :returns: Comparison keys for the sanitized display and for text without format controls,
        grapheme joiners or variation selectors. Emoji remain intact in the actual preview.
    """
    # Mongolian free variation selectors are nonspacing marks, outside both standard ranges.
    visible = "".join(char for char in value if unicodedata.category(char)!="Cf"
                      and char not in "\u180b\u180c\u180d\u180f"
                      and char!="\u034f" and not "\ufe00"<=char<="\ufe0f"
                      and not "\U000e0100"<=char<="\U000e01ef")
    return {folder_name_key(folder_title(value)),folder_name_key(folder_title(visible))}


def folder_matches(db,account,selector_text,query=None,*,expected_id=None,expected_title=None,consumer=None):
    """Resolve a folder and its members inside the caller's single SQLite snapshot.

    :param db: CLI connection with an open transaction.
    :param account: Selected account label.
    :param selector_text: Decimal folder ID or exact case-insensitive title.
    :param query: Optional existing source search expression.
    :param expected_id: Original folder ID when rechecking the operator's selector after a refresh.
    :param expected_title: Exact operator-supplied title guard against numeric ID reuse.
    :param consumer: Optional existing recipient for distinguishing already subscribed rows.
    :returns: Directory timestamp, folder summary and candidate dictionaries.
    :raises DirectoryError: Missing, ambiguous or incomplete folder.
    """
    if consumer is not None and not db.execute("SELECT 1 FROM consumers WHERE id=?",(consumer,)).fetchone():
        raise DirectoryError("Unknown consumer. No changes made.")
    checked,rows = folder_rows(db,account,retain_identity=True)
    value = folder_name_key(selector_text)
    if not value:
        raise DirectoryError("Supply a folder ID or title.")
    if value.isdecimal():
        matches = [row for row in rows if str(row["folder_id"])==value]
    else:
        keys = folder_collision_keys(selector_text)
        if sum(bool(keys & folder_collision_keys(row["title"])) for row in rows)>1:
            raise DirectoryError("Ambiguous displayed folder name. Use the folder ID.")
        matches = [row for row in rows if folder_name_key(row["title"])==value]
    if not matches:
        raise FolderUnavailable("Folder not found. Check folder-list and refresh this account.")
    if len(matches)>1:
        raise DirectoryError("Ambiguous folder name. Use the folder ID.")
    folder = matches[0]
    if expected_id is not None and folder["folder_id"]!=expected_id:
        raise DirectoryError("Folder title now identifies another folder. Review folder-list and retry.")
    if expected_title is not None and folder["title"]!=expected_title:
        raise DirectoryError("Folder title differs from the expected title. Review folder-list before retrying.")
    if folder["resolution_status"]!="ready":
        raise FolderUnavailable("Incomplete folder membership. Refresh and retry.",folder["folder_id"])
    items = search(db,account,query,folder["folder_id"])
    if consumer is not None:
        granted = {row[0] for row in db.execute("SELECT source FROM routes WHERE account=? AND consumer=?",(account,consumer))}
        for item in items:
            if item["status"]=="REGISTERED" and item["source_id"] in granted:
                item["status"] = "SUBSCRIBED"
    return checked,folder,items


def register_folder(db,account,folder_id,selected,*,selector_text=None,refreshed=False,expected_title=None,
                    consumer=None,allow_new=True):
    """Revalidate a confirmed batch against fresh daemon data and commit it atomically.

    :param db: Idle CLI ledger, unlocked while waiting for the daemon.
    :param account: Verified account label.
    :param folder_id: Account-local ID from the preview, potentially reusable after deletion.
    :param selected: Actionable candidates from that preview, never expanded on refresh.
    :param selector_text: Original title or ID. Internal ID-only callers can omit this.
    :param refreshed: True only for unattended imports already refreshed before selection.
    :param expected_title: Numeric selector's preview title. Only an interactive operator may confirm a rename.
    :param consumer: Optional recipient of grants committed together with new registrations.
    :param allow_new: False for subscription-only operations, which cannot register sources.
    :returns: Counts of new registrations, existing registrations, paused sources and new grants.
    :raises DirectoryError: An unattended grant lacks its ID and title guard or the selection became stale.
    """
    if refreshed and consumer is not None and (
            not expected_title or not expected_title.strip() or
            (selector_text is not None and selector_text.strip()!=str(folder_id))):
        raise DirectoryError("Unattended grants require a numeric folder ID and exact expected title.")
    if not refreshed:
        request_refresh(db,account)
        if expected_title is not None:
            with db:
                db.execute("BEGIN")
                _,folder,_ = folder_matches(db,account,str(folder_id))
            if folder["title"]!=expected_title:
                prompt = f"Folder {folder_id} changed from {folder_title(expected_title)} to {folder_title(folder['title'])}. Confirm these sources? [y/N] "
                if not sys.stdin.isatty() or input(prompt).strip().casefold() not in ("y","yes"):
                    raise DirectoryError("Cancelled.")
                expected_title = folder["title"]
    with db:
        db.execute("BEGIN IMMEDIATE")
        online(db,account)
        _,_,items = folder_matches(db,account,selector_text if selector_text is not None else str(folder_id),
                                   expected_id=folder_id,expected_title=expected_title,consumer=consumer)
        current = {item["source_id"]:item for item in items}
        inserts = []
        grants = []
        registered = disabled = 0
        for item in selected:
            source = item["source_id"]
            fresh = current.get(source)
            if not fresh or any(fresh[key]!=item[key] for key in ("name","kind","usernames")):
                raise DirectoryError("Folder membership or conversation details changed. Review and confirm again.")
            if fresh["status"]=="NEW":
                if not allow_new or item["status"]!="NEW":
                    raise DirectoryError("Source registration changed. Review and confirm again.")
                inserts.append((account,source,item["name"]))
            elif fresh["status"]=="DISABLED":
                disabled += 1
                continue
            else:
                registered += 1
            if consumer is not None and fresh["status"]!="SUBSCRIBED":
                grants.append((consumer,account,source))
        db.executemany("INSERT INTO sources VALUES (?,?,?)",inserts)
        db.executemany("INSERT INTO routes VALUES (?,?,?)",grants)
    return len(inserts),registered,disabled,len(grants)
