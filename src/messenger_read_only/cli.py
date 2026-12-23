"""CLI for runtime startup, protected registration, subscriptions and history jobs."""

import argparse
import asyncio
import configparser
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import sys
import time
import uuid
from contextlib import closing
from pathlib import Path

from .config import Settings, callback, label, secret, source_id, stamp
from . import directory, folder_cli
from .db import connect, migrate
from .events import job_status, request_job
from .maintenance import failures, resolve, storage


class SingleValue(argparse.Action):
    """Reject repeated selectors instead of silently replacing an earlier recipient or folder."""

    def __call__(self,parser,namespace,values,option_string=None):
        """Store one explicitly supplied, validated option in the current parse only.

        :param parser: Subparser handling the current command.
        :param namespace: Parsed arguments with None for each absent selector.
        :param values: Converted option value, including an explicitly supplied empty string.
        :param option_string: Option spelling supplied by argparse.
        :raises argparse.ArgumentError: This option already appeared in the command.
        """
        if getattr(namespace,self.dest,None) is not None:
            raise argparse.ArgumentError(self,"may only be supplied once")
        setattr(namespace,self.dest,values)


def parser() -> argparse.ArgumentParser:
    """Describe the supported CLI without initializing any network resources."""
    cli = argparse.ArgumentParser(prog="messenger-read-only")
    cli.add_argument("--config",type=Path,default=Path("/etc/messenger-read-only/config.ini"))
    subs = cli.add_subparsers(dest="action",required=True)
    for name in ("serve","status","config-check","migrate"):
        subs.add_parser(name)
    for name in ("delivery-list","delivery-retry","delivery-abandon"):
        action = subs.add_parser(name,help="inspect or resolve failed callbacks for one consumer")
        action.add_argument("consumer",type=label)
        if name == "delivery-list":
            action.add_argument("--after",default="",help="exclusive event ID cursor")
        else:
            action.add_argument("event",help="exact failed event ID")
            if name == "delivery-abandon":
                action.add_argument("--confirm",action="store_true",required=True,help="permanently discard this delivery with the service stopped")
    register = subs.add_parser("account-add",help="interactively authorize an existing user account")
    register.add_argument("account",type=label)
    register.add_argument("--reauthorize",action="store_true",help="explicitly replace an existing registration after identity verification")
    for command in ("source-disable","source-enable"):
        action = subs.add_parser(command,help="change monitoring without deleting stored data or grants")
        action.add_argument("account",type=label)
        action.add_argument("selector",help="signed source ID or exact registered display label")
        action.add_argument("--label",action="store_true",help="interpret even a numeric selector as a label")
    source = subs.add_parser("source-add",allow_abbrev=False,help="monitor an existing conversation or import a folder once")
    source.add_argument("account",type=label)
    source.add_argument("source",nargs="?",type=source_id,help="signed ID from account-dialogs")
    source.add_argument("name",nargs="?",help="operator display name")
    source.add_argument("--find",help="select by name, @username or message link")
    source.add_argument("--consumer",type=label,action=SingleValue,help="also grant this consumer access")
    folder_options(source)
    for command in ("account-dialogs","source-find","source-refresh","folder-list"):
        action = subs.add_parser(command,help="read or refresh one account's membership directory")
        action.add_argument("account",type=label)
        if command=="source-find":
            action.add_argument("query",nargs="?",help="name, @username or message link")
            action.add_argument("--folder",action=SingleValue,help="restrict to a folder ID or exact title")
    dest = subs.add_parser("consumer-set",help="create or rotate a consumer registration")
    dest.add_argument("consumer",type=label)
    for name in ("live","history"):
        dest.add_argument("--"+name,required=True,type=callback)
    for name in ("api-token-file","callback-token-file"):
        dest.add_argument("--"+name,required=True,type=Path)
    for name in ("subscribe","backfill"):
        sub = subs.add_parser(name)
        sub.add_argument("consumer",type=label)
        sub.add_argument("account",type=label)
        if name=="subscribe":
            sub.allow_abbrev = False
            sub.add_argument("source",nargs="?",type=source_id,help="signed source ID unless using --folder")
            folder_options(sub)
            continue
        sub.add_argument("source",type=source_id)
        if name == "backfill":
            sub.add_argument("days",type=int)
            sub.add_argument("--key",help="reuse this key to safely retry a submission")
    return cli


def folder_options(command: argparse.ArgumentParser) -> None:
    """Attach one-time folder selection and explicit confirmation flags.

    :param command: Source registration or subscription subparser to extend in place.
    """
    command.add_argument("--folder",action=SingleValue,help="folder ID or title. Unattended grants require an ID and --expect-title")
    command.add_argument("--expect-title",action=SingleValue,help="required exact title for unattended numeric folder operations")
    command.add_argument("--all",action="store_true",help="select every eligible source in the folder")
    command.add_argument("--yes",action="store_true",help="confirm --folder --all without prompting")


async def login(cfg: Settings, db: sqlite3.Connection, account: str, reauthorize: bool = False) -> None:
    """Publish an isolated user session.

    :param cfg: Validated credential and storage locations.
    :param db: Idle registration database under the operator registration lock.
    :param account: Operator-selected label, never a phone number or API token.
    :param reauthorize: Require an existing registration before switching its session generation.
    :raises ValueError: Invalid input, missing label or rejected authorization.
    """
    from telethon import types, utils
    from .upstream import ProvisioningClient, carry_checkpoints, prompt_phone

    if not cfg.api_id:
        raise ValueError("set account.api_id and provision api_hash_file")
    row = db.execute("SELECT identity,session_generation FROM accounts WHERE id=?", (account,)).fetchone()
    if bool(row) != reauthorize:
        raise ValueError("use --reauthorize only for an existing label")
    phone = prompt_phone()
    expected = row["identity"] if row else None
    generation = uuid.uuid4().hex
    path = cfg.session(account,generation)
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=False)
    client = None
    authorized = False
    try:
        client = ProvisioningClient(cfg,path,expected)
        try:
            user_id = await client.authorize(phone)
            authorized = True
        finally:
            await client.disconnect()
        if not path.is_file() or not path.stat().st_size:
            raise ValueError("missing session")
        gap_at = None
        if row:
            if user_id != expected:
                raise PermissionError("session identity mismatch")
            channels = set()
            for (source,) in db.execute("SELECT source FROM sources WHERE account=?",(account,)):
                identifier,peer = utils.resolve_id(int(source))
                if peer is types.PeerChannel:
                    channels.add(identifier)
            if not carry_checkpoints(cfg.session(account,row["session_generation"]),path,channels):
                gap_at = time.time()
        # Disconnect flushes SQLite before the pointer becomes visible to the monitor.
        with db:
            if row:
                changed = db.execute("""UPDATE accounts SET session_generation=?,state='registered',
                                        gap_at=COALESCE(max(gap_at,?),?,gap_at)
                                        WHERE id=? AND identity=? AND session_generation IS ?""",
                                     (generation,gap_at,gap_at,account,user_id,row["session_generation"]))
                if changed.rowcount != 1:
                    raise PermissionError("registration changed")
            else:
                db.execute("INSERT INTO accounts(id,identity,session_generation) VALUES (?,?,?)",(account,user_id,generation))
        if gap_at is not None:
            print("WARNING: Prior update positions were incomplete. Check last_possible_gap in status.",file=sys.stderr)
    except BaseException:
        if authorized or getattr(client,"authorization_possible",False):
            print("WARNING: An upstream authorization may exist despite registration failure. "
                  "Check local status and review active sessions in the official client. "
                  "Revoke only unintended sessions manually. Local cleanup does not log out.",file=sys.stderr)
        raise
    finally:
        # Re-read after ambiguous commit failures. Never erase a published session.
        if not db.execute("SELECT 1 FROM accounts WHERE id=? AND session_generation=?",(account,generation)).fetchone():
            shutil.rmtree(path.parent)


def report(db: sqlite3.Connection) -> dict:
    """Return complete registrations, subscriptions, job progress and delivery counts without secrets.

    :param db: Open SQLite connection owned by the caller; short transactions finish before network waits.
    """
    with db:
        db.execute("BEGIN")
        heartbeat = db.execute("SELECT heartbeat FROM runtime WHERE singleton=1").fetchone()[0]
        accounts = []
        for row in db.execute("SELECT id,state,connected_at,observed_at,gap_at,(SELECT count(*) FROM inbox WHERE account=accounts.id) AS staged FROM accounts ORDER BY id"):
            snapshot = db.execute("SELECT checked FROM directory_state WHERE account=?",(row["id"],)).fetchone()
            accounts.append(dict(directory_checked=stamp(snapshot[0]) if snapshot and snapshot[0] else None,id=row["id"],state=row["state"],last_connected=stamp(row["connected_at"]) if row["connected_at"] else None,last_live_event=stamp(row["observed_at"]) if row["observed_at"] else None,
                                 pending_updates=row["staged"],last_possible_gap=stamp(row["gap_at"]) if row["gap_at"] else None))
        return {
            "reported_at":stamp(time.time()),
            "last_service_heartbeat":stamp(heartbeat) if heartbeat else None,
            "account_count":db.execute("SELECT count(*) FROM accounts").fetchone()[0],
            "subscription_count":db.execute("SELECT count(*) FROM sources").fetchone()[0],
            "accounts":accounts,
            "sources":[dict(row) for row in db.execute("SELECT s.*,x.source IS NULL AS enabled,d.source IS NOT NULL AS member_at_last_check FROM sources s LEFT JOIN disabled_sources x USING(account,source) LEFT JOIN directory d USING(account,source) ORDER BY account,source")],
            "consumers":[row[0] for row in db.execute("SELECT id FROM consumers ORDER BY id")],
            "routes":[dict(row) for row in db.execute("SELECT * FROM routes ORDER BY consumer,account,source")],
            "jobs":[job_status(db,*row) for row in db.execute("SELECT consumer,id FROM jobs")],
            "storage":storage(db),
            "pending_deliveries":db.execute("SELECT count(*) FROM deliveries WHERE done=0 AND abandoned=0").fetchone()[0],
            "blocked_deliveries":db.execute("SELECT count(*) FROM deliveries WHERE blocked=1").fetchone()[0],
            "abandoned_deliveries":db.execute("SELECT count(*) FROM deliveries WHERE abandoned=1").fetchone()[0],
            "delivery_errors":[dict(row) for row in db.execute("SELECT consumer,last_error,count(*) AS pending,sum(blocked) AS blocked,max(attempts) AS max_attempts FROM deliveries WHERE done=0 AND abandoned=0 AND last_error IS NOT NULL GROUP BY consumer,last_error")],
        }


def run(args: argparse.Namespace) -> None:
    """Execute one validated CLI command, closing resources on every outcome.

    :param args: Parsed command options and operands from the public CLI.
    """
    cfg = Settings(args.config)
    if args.action == "config-check":
        print("configuration valid")
        return
    cfg.state.mkdir(parents=True,exist_ok=True,mode=0o700)
    with closing(connect(cfg.state/"state.sqlite3")) as db:
        migrate(db)
        if args.action == "serve":
            from .service import serve
            from .locks import exclusive
            with exclusive(cfg.state/"service.lock"):
                asyncio.run(serve(cfg,db))
        elif args.action=="account-dialogs":
            for item in directory.search(db,args.account,None):
                print(json.dumps(item,ensure_ascii=False))
        elif args.action in ("source-disable","source-enable"):
            enabled = args.action=="source-enable"
            source = directory.set_enabled(db,args.account,args.selector,enabled,args.label)
            print(f"{'Enabled' if enabled else 'Disabled'} {source} on {args.account}.")
        elif args.action=="folder-list" or getattr(args,"folder",None) is not None:
            folder_cli.run(db,args)
        elif args.action in ("source-add","subscribe") and (args.all or args.yes or args.expect_title is not None):
            raise directory.DirectoryError("--all, --yes and --expect-title require --folder.")
        elif args.action=="subscribe" and args.source is None:
            raise directory.DirectoryError("Supply a signed source ID or --folder.")
        elif args.action=="source-find":
            if args.query is None:
                raise directory.DirectoryError("Supply a query or --folder.")
            directory.choose(db,args.account,args.query,False)
        elif args.action=="source-refresh":
            directory.request_refresh(db,args.account)
            print(f"Refreshed {args.account}.")
        elif args.action=="account-add":
            from .locks import exclusive
            # New unpublished accounts may be registered live. Existing sessions require exclusive maintenance.
            from contextlib import nullcontext
            with exclusive(cfg.state/"registration.lock"):
                known = db.execute("SELECT 1 FROM accounts WHERE id=?", (args.account,)).fetchone()
                with exclusive(cfg.state/"service.lock") if known else nullcontext():
                    from telethon import errors
                    try:
                        asyncio.run(login(cfg,db,args.account,args.reauthorize))
                    except (errors.RPCError, EOFError, RuntimeError, KeyboardInterrupt) as exc:
                        raise ValueError("authorization failed") from exc
        elif args.action == "status":
            print(json.dumps(report(db),ensure_ascii=False,indent=2))
        elif args.action == "delivery-list":
            print(json.dumps(failures(db,args.consumer,args.after),indent=2))
        elif args.action == "delivery-retry":
            resolve(db,args.consumer,args.event,False)
            print("retry scheduled")
        elif args.action == "delivery-abandon" and args.confirm:
            from .locks import exclusive
            with exclusive(cfg.state/"service.lock"):
                resolve(db,args.consumer,args.event,True)
            print("delivery abandoned")
        elif args.action in ("source-add","subscribe"):
            directory.register(db,args)
        elif args.action == "consumer-set":
            api = secret(args.api_token_file)
            outbound = secret(args.callback_token_file)
            if api == outbound:
                raise ValueError("use distinct API and callback credentials")
            with db:
                db.execute("INSERT INTO consumers VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET token_hash=excluded.token_hash,live=excluded.live,history=excluded.history,secret_path=excluded.secret_path", (args.consumer,hashlib.sha256(api.encode()).hexdigest(),args.live,args.history,str(args.callback_token_file.resolve())))
        elif args.action == "backfill":
            print(request_job(db,args.consumer,args.account,str(args.source),args.days,args.key or uuid.uuid4().hex,cfg.policy))


def main() -> int:
    """Invoke one command with private file creation permissions and sanitized failures."""
    os.umask(0o077)
    # Suppress vendor log messages that may include raw account or payload details.
    logging.getLogger("telethon").setLevel(logging.CRITICAL)
    args = parser().parse_args()
    try:
        run(args)
    except directory.DirectoryError as exc:
        print(str(exc),file=sys.stderr)
        return 1
    except (EOFError,KeyboardInterrupt):
        print("Cancelled.",file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, configparser.Error, sqlite3.Error) as exc:
        print(f"{args.action} failed ({type(exc).__name__})",file=sys.stderr)
        return 78 if args.action == "config-check" else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
