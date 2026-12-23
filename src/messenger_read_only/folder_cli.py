"""Terminal presentation and confirmation for account-local one-time folder imports."""

import re
import sys

from . import directory
from .config import stamp
from .directory import DirectoryError, display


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
    """List, search or import a folder with no database lock held across prompts.

    :param db: Migrated CLI ledger.
    :param args: Parsed folder-list, source-find or source-add arguments.
    :raises DirectoryError: Invalid options, unavailable snapshot, cancelled or stale registration.
    """
    account = args.account
    adding = args.action=="source-add"
    listing = args.action=="folder-list"
    if adding:
        if any(value is not None for value in (args.source,args.name,args.find,args.consumer)):
            raise DirectoryError("Folder import cannot include source operands, --find or --consumer.")
        if args.yes and not args.all:
            raise DirectoryError("--yes requires --folder and --all.")
        if args.yes and args.folder.strip().isdecimal():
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
                checked,folder,items = directory.folder_matches(db,account,args.folder,None if adding else args.query)
                expected_id = folder["folder_id"]
            except directory.FolderUnavailable as exc:
                if not adding:
                    raise
                expected_id = exc.folder_id
                folder = None
    # Unattended "all" selects from a fresh scan. A cached no-op also needs
    # verification before it can suppress the interactive selection prompt.
    if adding and (args.yes or folder is None or not folder["available"]):
        directory.request_refresh(db,account)
        with db:
            db.execute("BEGIN")
            directory.online(db,account)
            checked,folder,items = directory.folder_matches(db,account,args.folder,expected_id=expected_id,
                                                           expected_title=args.expect_title)
    print(f"Account {account}   Directory {stamp(checked)} MSK")
    if listing:
        print("ID   TOTAL  REGISTERED  DISABLED  NEW   FOLDER")
        for row in folders:
            total = row["registered"]+row["disabled"]+row["available"]
            counts = f"{total:5}  {row['registered']:10}  {row['disabled']:8}  {row['available']:3}" if row["resolution_status"]=="ready" else "UNAVAILABLE".ljust(32)
            print(f"{row['folder_id']:<4} {counts}   {display(row['title'])}")
        if not folders:
            print("No custom folders.")
        return
    print(f"Folder {folder['folder_id']} {display(folder['title'])}   Matches {len(items)}")
    if not items:
        print("No matching eligible conversations.")
        return
    print(" #  STATUS      TYPE         SOURCE ID         NAME / USERNAMES")
    for i,item in enumerate(items,1):
        handles = " ".join("@"+display(name) for name in item["usernames"])
        print(f"{i:2}  {item['status']:<10}  {item['kind']:<11}  {item['source_id']:<16}  {display(item['name'])} {handles}")
    if not adding:
        return
    if not folder["available"]:
        print("No new sources. Existing registrations and disabled sources unchanged.")
        return
    if not args.yes and not sys.stdin.isatty():
        raise DirectoryError("Use a terminal or explicitly specify --all --yes.")
    indexes = selection("all" if args.all else input("Sources (1,3,5-8 or all, Enter cancels): "),len(items))
    chosen = [item for i,item in enumerate(items,1) if i in indexes]
    new = [item for item in chosen if item["status"]=="NEW"]
    registered = sum(item["status"]=="REGISTERED" for item in chosen)
    disabled = len(chosen)-len(new)-registered
    print(f"New {len(new)}   Registered {registered}   Disabled {disabled}")
    if not new:
        return
    if not args.yes:
        for item in new:
            print(f"  {item['source_id']}  {display(item['name'])}")
        if input(f"Register {len(new)} new sources on {account}? [y/N] ").strip().casefold() not in ("y","yes"):
            raise DirectoryError("Cancelled.")
    title = folder["title"] if args.folder.strip().isdecimal() else None
    added,existing,paused = directory.register_folder(db,account,folder["folder_id"],new,
                                                      selector_text=args.folder,refreshed=args.yes,expected_title=title)
    print(f"Added {added}   Already registered {registered+existing}   Disabled {disabled+paused}")
