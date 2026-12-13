"""Bounded real-host checks executed with the installed release's interpreter."""

import argparse
import json
import os
import shutil
import sqlite3
import sys
import urllib.request
from contextlib import closing
from pathlib import Path

from messenger_read_only.config import Settings
from messenger_read_only.cli import report


def probe(phase: str) -> list[dict]:
    """Probe live resources as the service identity without changing application data.

    :param phase: preflight or smoke, as selected by the lifecycle orchestrator.
    :returns: Sanitized check records with stable IDs and a terminal state.
    """
    if os.getuid() == 0:
        raise PermissionError("probe requires service identity")
    cfg = Settings(Path("/etc/messenger-read-only/config.ini"))
    results = []
    for directory in (cfg.state,cfg.cache):
        if not directory.is_dir() or not os.access(directory,os.R_OK|os.W_OK|os.X_OK):
            raise PermissionError("service directory unavailable")
    with closing(sqlite3.connect((cfg.state/"state.sqlite3").as_uri()+"?mode=ro",uri=True,timeout=3)) as db:
        db.row_factory = sqlite3.Row
        if db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
            raise ValueError("invalid database")
        state = report(db)
        if state["account_count"] != len(state["accounts"]) or state["subscription_count"] != len(state["sources"]):
            raise ValueError("inconsistent counts")
    results.append(dict(id="runtime-state",state="PASSED"))
    if phase == "smoke":
        with urllib.request.urlopen(f"http://127.0.0.1:{cfg.port}/ready",timeout=5) as response:
            if json.load(response).get("status") != "ready":
                raise ValueError("readiness failed")
        results.append(dict(id="http-readiness",state="PASSED"))
    free = shutil.disk_usage(cfg.cache).free
    results.append(dict(id="cache-headroom",state="WARNING" if free < 256*1024**2 else "PASSED"))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("phase",choices=["preflight","smoke"])
    args = parser.parse_args()
    try:
        print(json.dumps(probe(args.phase)))
    except Exception:
        print(json.dumps([dict(id="runtime-"+args.phase,state="FAILED")]))
        sys.exit(1)
