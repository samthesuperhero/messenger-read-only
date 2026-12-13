"""Exercise retry, concurrent initialization and failed transactional schema upgrades."""

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from messenger_read_only.db import connect, migrate


class MigrationTests(unittest.TestCase):
    """Use fixture databases only and verify durability through new connections."""

    def test_race_and_recovery(self) -> None:
        """Race initialization, preserve an operator row and roll back a broken upgrade."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            schema = Path(__file__).parents[1] / "src/messenger_read_only/0001.sql"
            (root / schema.name).write_bytes(schema.read_bytes())

            def initialize() -> None:
                """Apply the fixture schema from an independent connection."""
                with closing(connect(root / "test.db")) as db:
                    migrate(db, root)

            with ThreadPoolExecutor(2) as pool:
                futures = [pool.submit(initialize) for _ in range(2)]
                for future in futures:
                    future.result()
            with closing(connect(root / "test.db")) as db:
                with db:
                    db.execute("INSERT INTO accounts (id,identity) VALUES ('demo',1)")
                (root / "0002.sql").write_text("CREATE TABLE upgraded(i);\nBROKEN SQL;")
                with self.assertRaises(sqlite3.Error):
                    migrate(db, root)
                self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='upgraded'").fetchone())
                (root / "0002.sql").write_text("CREATE TABLE upgraded(i);")
                migrate(db, root)
                migrate(db, root)
                self.assertEqual(db.execute("SELECT id FROM accounts").fetchone()[0], "demo")
                (root / "0002.sql").write_text("CREATE TABLE changed(i);")
                with self.assertRaises(ValueError):
                    migrate(db, root)

    def test_inbox_upgrade(self) -> None:
        """Upgrade v4 in place and restore the full inbox after an interrupted deletion."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for file in (Path(__file__).parents[1]/"src/messenger_read_only").glob("000[1-4].sql"):
                (root/file.name).write_bytes(file.read_bytes())
            with closing(connect(root/"state.db")) as db:
                migrate(db,root)
                with db:
                    db.execute("INSERT INTO accounts(id,identity) VALUES ('a',1)")
                migrate(db)
                with db:
                    db.execute("INSERT INTO inbox VALUES ('a',0,?)",(b"pending",))
                with self.assertRaises(sqlite3.IntegrityError), db:
                    db.execute("DELETE FROM inbox")
                    db.execute("INSERT INTO inbox VALUES ('missing',0,?)",(b"bad",))
            with closing(connect(root/"state.db")) as db:
                migrate(db)
                self.assertEqual(tuple(db.execute("SELECT payload,gap_at FROM inbox JOIN accounts ON account=id").fetchone()),(b"pending",None))

    def test_session_pointer_upgrade(self) -> None:
        """Upgrade existing registrations and preserve their legacy path on transaction failure."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            package = Path(__file__).parents[1]/"src/messenger_read_only"
            for number in range(1,4):
                name = f"{number:04d}.sql"
                (root/name).write_bytes((package/name).read_bytes())
            with closing(connect(root/"test.db")) as db:
                migrate(db,root)
                with db:
                    db.execute("INSERT INTO accounts(id,identity) VALUES ('demo',10)")
                migrate(db)
                with self.assertRaises(sqlite3.IntegrityError), db:
                    db.execute("UPDATE accounts SET session_generation=?",("a"*32,))
                    db.execute("UPDATE accounts SET session_generation='../escape'")
                migrate(db)
                self.assertEqual(tuple(db.execute("SELECT identity,session_generation FROM accounts").fetchone()),(10,None))
