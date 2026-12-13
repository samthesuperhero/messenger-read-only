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
