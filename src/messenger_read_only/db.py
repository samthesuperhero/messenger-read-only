"""SQLite connection ownership and transactional, checksum-verified schema initialization."""

import hashlib
import sqlite3
from pathlib import Path


def connect(path: Path) -> sqlite3.Connection:
    """Open a connection owned by the caller, enforcing references and a bounded lock wait.

    :param path: Private filesystem path to the durable SQLite database.
    :returns: A row-addressable connection with explicit transaction support.
    """
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def migrate(db: sqlite3.Connection, folder: Path = Path(__file__).parent) -> None:
    """Apply ordered migrations and verify applied checksums under an exclusive writer lock.

    :param db: Open idle connection. The caller retains ownership.
    :param folder: Directory of numbered, immutable SQL migrations.
    :raises ValueError: If applied history differs, a migration is missing or SQL is incomplete.
    """
    files = sorted(folder.glob("[0-9][0-9][0-9][0-9].sql"))
    if not files:
        raise ValueError("missing migrations")
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS migrations (version INTEGER PRIMARY KEY, digest TEXT NOT NULL)")
        history = dict(db.execute("SELECT version,digest FROM migrations"))
        if set(history) != set(range(1, len(history) + 1)) or len(history) > len(files):
            raise ValueError("unknown migration history")
        for version, file in enumerate(files, 1):
            sql = file.read_text(encoding="utf8")
            digest = hashlib.sha256(sql.encode()).hexdigest()
            if int(file.stem) != version or history.get(version, digest) != digest:
                raise ValueError("migration sequence or checksum mismatch")
            if version in history:
                continue
            statement = ""
            for line in sql.splitlines(keepends=True):
                statement += line
                if sqlite3.complete_statement(statement):
                    db.execute(statement)
                    statement = ""
            if statement.strip():
                raise ValueError("incomplete SQL")
            db.execute("INSERT INTO migrations VALUES (?,?)", (version, digest))
