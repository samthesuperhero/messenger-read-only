"""CLI for runtime startup, protected registration, subscriptions and history jobs."""

import argparse
import asyncio
import configparser
import hashlib
import json
import logging
import os
import sqlite3
import sys
import time
import uuid
from contextlib import closing
from pathlib import Path

from .config import Settings, callback, label, secret, stamp
from .db import connect, migrate
from .events import job_status, request_job


def parser() -> argparse.ArgumentParser:
    """Describe the supported CLI without initializing any network resources."""
    cli = argparse.ArgumentParser(prog="messenger-read-only")
    cli.add_argument("--config",type=Path,default=Path("/etc/messenger-read-only/config.ini"))
    subs = cli.add_subparsers(dest="action",required=True)
    for name in ("serve","status","config-check","migrate"):
        subs.add_parser(name)
    register = subs.add_parser("account-add",help="interactively authorize an existing user account")
    register.add_argument("account",type=label)
    source = subs.add_parser("source-add",help="monitor a source accessible to the account")
    source.add_argument("account",type=label)
    source.add_argument("source",type=int,help="signed source ID from account-dialogs")
    source.add_argument("name",help="operator display name")
    dialogs = subs.add_parser("account-dialogs",help="list accessible sources; stop the service first")
    dialogs.add_argument("account",type=label)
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
        sub.add_argument("source",type=int)
        if name == "backfill":
            sub.add_argument("days",type=int)
            sub.add_argument("--key",help="reuse this key to safely retry a submission")
    return cli


async def login(cfg: Settings, db: sqlite3.Connection, account: str, dialogs: bool) -> None:
    """Exclusively open an account session for interactive authorization or dialog discovery.

    :param cfg: Settings with application credentials and private session root.
    :param db: Registration ledger. Publish only after successful authentication.
    :param account: Safe path component selected by operator.
    :param dialogs: Print read-only dialog identifiers when true.
    """
    from telethon import TelegramClient, errors

    if not cfg.api_id:
        raise ValueError("set account.api_id and provision api_hash_file")
    path = cfg.session(account)
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    client = TelegramClient(str(path),cfg.api_id,secret(cfg.hash_file))
    try:
        if dialogs:
            await client.connect()
            if not await client.is_user_authorized():
                raise ValueError("account requires authorization")
            async for dialog in client.iter_dialogs():
                print(json.dumps({"source_id":str(dialog.id),"name":dialog.name},ensure_ascii=False))
        else:
            await client.start()
            identity = await client.get_me()
            if identity.bot:
                raise ValueError("a user account is required")
            # Publish a newly registered label only after releasing the writable session.
            await client.disconnect()
            with db:
                old = db.execute("SELECT identity FROM accounts WHERE id=?", (account,)).fetchone()
                if old and old[0] != identity.id:
                    raise ValueError("label belongs to another account")
                db.execute("INSERT OR IGNORE INTO accounts(id,identity) VALUES (?,?)", (account,identity.id))
                if not db.execute("SELECT 1 FROM accounts WHERE id=?", (account,)).fetchone():
                    raise ValueError("identity already registered under another label")
    except errors.RPCError as exc:
        raise ValueError("account authorization or dialog access failed") from exc
    finally:
        await client.disconnect()


def report(db: sqlite3.Connection) -> dict:
    """Return complete registrations, subscriptions, job progress and delivery counts without secrets.

    :param db: Open SQLite connection owned by the caller; short transactions finish before network waits.
    """
    with db:
        db.execute("BEGIN")
        heartbeat = db.execute("SELECT heartbeat FROM runtime WHERE singleton=1").fetchone()[0]
        accounts = []
        for row in db.execute("SELECT id,state,connected_at,observed_at FROM accounts ORDER BY id"):
            accounts.append(dict(id=row["id"],state=row["state"],last_connected=stamp(row["connected_at"]) if row["connected_at"] else None,last_live_event=stamp(row["observed_at"]) if row["observed_at"] else None))
        return {
            "reported_at":stamp(time.time()),
            "last_service_heartbeat":stamp(heartbeat) if heartbeat else None,
            "account_count":db.execute("SELECT count(*) FROM accounts").fetchone()[0],
            "subscription_count":db.execute("SELECT count(*) FROM sources").fetchone()[0],
            "accounts":accounts,
            "sources":[dict(row) for row in db.execute("SELECT * FROM sources ORDER BY account,source")],
            "consumers":[row[0] for row in db.execute("SELECT id FROM consumers ORDER BY id")],
            "routes":[dict(row) for row in db.execute("SELECT * FROM routes ORDER BY consumer,account,source")],
            "jobs":[job_status(db,*row) for row in db.execute("SELECT consumer,id FROM jobs")],
            "pending_deliveries":db.execute("SELECT count(*) FROM deliveries WHERE done=0").fetchone()[0],
            "delivery_errors":[dict(row) for row in db.execute("SELECT consumer,last_error,count(*) AS pending FROM deliveries WHERE done=0 AND last_error IS NOT NULL GROUP BY consumer,last_error")],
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
        elif args.action in ("account-add","account-dialogs"):
            from .locks import exclusive
            # New unpublished accounts may be registered live. Existing sessions require exclusive maintenance.
            from contextlib import nullcontext
            with exclusive(cfg.state/"registration.lock"):
                known = db.execute("SELECT 1 FROM accounts WHERE id=?", (args.account,)).fetchone()
                with exclusive(cfg.state/"service.lock") if known or args.action == "account-dialogs" else nullcontext():
                    asyncio.run(login(cfg,db,args.account,args.action == "account-dialogs"))
        elif args.action == "status":
            print(json.dumps(report(db),ensure_ascii=False,indent=2))
        elif args.action == "source-add":
            with db:
                db.execute("INSERT INTO sources VALUES (?,?,?) ON CONFLICT(account,source) DO UPDATE SET label=excluded.label", (args.account,str(args.source),args.name))
        elif args.action == "consumer-set":
            api = secret(args.api_token_file)
            outbound = secret(args.callback_token_file)
            if api == outbound:
                raise ValueError("use distinct API and callback credentials")
            with db:
                db.execute("INSERT INTO consumers VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET token_hash=excluded.token_hash,live=excluded.live,history=excluded.history,secret_path=excluded.secret_path", (args.consumer,hashlib.sha256(api.encode()).hexdigest(),args.live,args.history,str(args.callback_token_file.resolve())))
        elif args.action == "subscribe":
            with db:
                db.execute("INSERT OR IGNORE INTO routes VALUES (?,?,?)", (args.consumer,args.account,str(args.source)))
        elif args.action == "backfill":
            print(request_job(db,args.consumer,args.account,str(args.source),args.days,args.key or uuid.uuid4().hex))


def main() -> int:
    """Invoke one command with private file creation permissions and sanitized failures."""
    os.umask(0o077)
    # Suppress vendor log messages that may include raw account or payload details.
    logging.getLogger("telethon").setLevel(logging.CRITICAL)
    args = parser().parse_args()
    try:
        run(args)
    except (OSError, ValueError, KeyError, configparser.Error, sqlite3.Error) as exc:
        print(f"{args.action} failed ({type(exc).__name__})",file=sys.stderr)
        return 78 if args.action == "config-check" else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
