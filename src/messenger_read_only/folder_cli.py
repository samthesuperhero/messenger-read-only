"""Terminal selection and confirmation for one-time folder registration and consumer access."""

import re
import sys

from . import directory
from .config import stamp
from .directory import DirectoryError, display, folder_title


def selection(text,size):
    """Validate a complete selection before expanding any range.

    :param text: Comma-separated one-based positions, inclusive ranges or all.
    :param size: Number of rows displayed including existing registrations.
    :returns: Unique one-based positions.
    :raises DirectoryError: Empty, malformed, reversed or out-of-bounds selection.
    """
    if text.strip().casefold()=="all":
        return set(range(1,size+1))
    result = set()
    for token in text.split(","):
        match = re.fullmatch(r"([0-9]{1,9})(?:\s*-\s*([0-9]{1,9}))?",token.strip())
        if not match:
            raise DirectoryError("Selection cancelled or invalid.")
        start,end = int(match[1]),int(match[2] or match[1])
        if not 1<=start<=end<=size:
            raise DirectoryError("Selection outside displayed range.")
        result.update(range(start,end+1))
    return result


def run(db,args):
    """List, search, register or subscribe a folder selection without holding locks across prompts.

    :param db: Migrated CLI ledger.
    :param args: Parsed folder-list, source-find, source-add or subscribe arguments.
    :raises DirectoryError: Invalid options, unavailable snapshot, cancelled or stale registration.
    """
    account = args.account
    adding = args.action in ("source-add","subscribe")
    allow_new = args.action=="source-add"
    consumer = args.consumer if adding else None
    eligible = set()
    if allow_new:
        eligible.add("NEW")
    if consumer is not None:
        eligible.add("REGISTERED")
    listing = args.action=="folder-list"
    if adding:
        if args.source is not None or (allow_new and (args.name is not None or args.find is not None)):
            raise DirectoryError("Folder operations cannot include source operands or --find.")
        if args.yes and not args.all:
            raise DirectoryError("--yes requires --folder and --all.")
        numeric = args.folder.strip().isdecimal()
        if args.yes and consumer is not None and not numeric:
            raise DirectoryError("Unattended grants require a numeric --folder and --expect-title. Use folder-list to verify both.")
        if args.yes and numeric:
            if not args.expect_title or not args.expect_title.strip():
                raise DirectoryError("Numeric --folder with --all --yes requires --expect-title to guard against ID reuse.")
        elif args.expect_title is not None:
            raise DirectoryError("--expect-title requires a numeric --folder with --all --yes.")
    with db:
        db.execute("BEGIN")
        try:
            directory.online(db,account)
        except DirectoryError:
            if adding:
                raise
            print("WARNING Account offline. Cached results may be stale.",file=sys.stderr)
        if listing:
            checked,folders = directory.folder_rows(db,account)
        else:
            try:
                checked,folder,items = directory.folder_matches(db,account,args.folder,None if adding else args.query,consumer=consumer)
                expected_id = folder["folder_id"]
            except directory.FolderUnavailable as exc:
                if not adding:
                    raise
                expected_id = exc.folder_id
                folder = None
    # Unattended "all" selects from a fresh scan. A cached no-op also needs
    # verification before it can suppress the interactive selection prompt.
    if adding and (args.yes or folder is None or not any(item["status"] in eligible for item in items)):
        directory.request_refresh(db,account)
        with db:
            db.execute("BEGIN")
            directory.online(db,account)
            checked,folder,items = directory.folder_matches(db,account,args.folder,expected_id=expected_id,
                                                           expected_title=args.expect_title,consumer=consumer)
    print(f"Account {account}   Directory {stamp(checked)} MSK")
    if listing:
        print("ID   TOTAL  REGISTERED  DISABLED  NEW   FOLDER")
        for row in folders:
            total = row["registered"]+row["disabled"]+row["available"]
            counts = f"{total:5}  {row['registered']:10}  {row['disabled']:8}  {row['available']:3}" if row["resolution_status"]=="ready" else "UNAVAILABLE".ljust(32)
            print(f"{row['folder_id']:<4} {counts}   {folder_title(row['title'])}")
        if not folders:
            print("No custom folders.")
        return
    print(f"Folder {folder['folder_id']} {folder_title(folder['title'])}   Matches {len(items)}")
    if consumer is not None:
        print(f"Consumer {consumer}   " + ("Register and subscribe" if allow_new else "Subscribe registered sources only"))
    if not items:
        print("No matching eligible conversations.")
        return
    print(" #  STATUS      TYPE         SOURCE ID         NAME / USERNAMES")
    for i,item in enumerate(items,1):
        handles = " ".join("@"+display(name) for name in item["usernames"])
        print(f"{i:2}  {item['status']:<10}  {item['kind']:<11}  {item['source_id']:<16}  {display(item['name'])} {handles}")
    if not adding:
        return
    if not any(item["status"] in eligible for item in items):
        if consumer:
            print("No eligible sources to subscribe. Existing grants and disabled sources unchanged.")
        else:
            print("No new sources. Existing registrations and disabled sources unchanged.")
        return
    if not args.yes and not sys.stdin.isatty():
        raise DirectoryError("Use a terminal or explicitly specify --all --yes.")
    indexes = selection("all" if args.all else input("Sources (1,3,5-8 or all, Enter cancels): "),len(items))
    chosen = [item for i,item in enumerate(items,1) if i in indexes]
    pending = [item for item in chosen if item["status"] in eligible]
    new = sum(item["status"]=="NEW" for item in pending)
    disabled = sum(item["status"]=="DISABLED" for item in chosen)
    unregistered = sum(item["status"]=="NEW" for item in chosen)-new
    existing_count = len(chosen)-len(pending)-disabled-unregistered
    if consumer:
        print(f"To register {new}   To subscribe {len(pending)}   Already subscribed {existing_count}   Disabled {disabled}   Unregistered skipped {unregistered}")
    else:
        print(f"New {new}   Registered {existing_count}   Disabled {disabled}")
    if not pending:
        return
    if not args.yes:
        for item in pending:
            print(f"  {item['source_id']}  {display(item['name'])}")
        action = f"Register {new} new sources" if new else ""
        if consumer:
            action = (action+" and grant" if action else "Grant")+f" {consumer} access to {len(pending)} sources"
        if input(f"{action} on {account}? [y/N] ").strip().casefold() not in ("y","yes"):
            raise DirectoryError("Cancelled.")
    title = folder["title"] if args.folder.strip().isdecimal() else None
    added,existing,paused,granted = directory.register_folder(db,account,folder["folder_id"],pending,
        selector_text=args.folder,refreshed=args.yes,expected_title=title,consumer=consumer,allow_new=allow_new)
    if consumer:
        subscribed = existing_count+len(pending)-granted-paused
        print(f"Added {added}   New grants for {consumer} {granted}   Already subscribed {subscribed}   Disabled {disabled+paused}   Unregistered skipped {unregistered}")
    else:
        print(f"Added {added}   Already registered {existing_count+existing}   Disabled {disabled+paused}")
