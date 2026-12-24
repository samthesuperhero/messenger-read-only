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

    def test_profile_upgrade(self) -> None:
        """Roll back broken v14 DDL and preserve an account deadline across migration retries."""
        with tempfile.TemporaryDirectory() as tmp, closing(connect(Path(tmp)/"state.db")) as db:
            root = Path(tmp)
            package = Path(__file__).parents[1]/"src/messenger_read_only"
            for number in range(1,14):
                name = f"{number:04d}.sql"
                (root/name).write_bytes((package/name).read_bytes())
            migrate(db,root)
            with db:
                db.execute("INSERT INTO accounts(id,identity) VALUES ('a',42)")
            (root/"0014.sql").write_bytes((package/"0014.sql").read_bytes()+b"\nBROKEN SQL;")
            with self.assertRaises(sqlite3.Error):
                migrate(db,root)
            migrate(db)
            with db:
                db.execute("INSERT INTO profile_cooldowns VALUES ('a',123.5)")
            migrate(db)
            self.assertEqual(db.execute("SELECT expires FROM profile_cooldowns WHERE account='a'").fetchone()[0],123.5)

    def test_sender_upgrade(self) -> None:
        """Retry failed sender DDL with pending v12 input and verify atomic cleanup."""
        with tempfile.TemporaryDirectory() as tmp, closing(connect(Path(tmp)/"state.db")) as db:
            root = Path(tmp)
            package = Path(__file__).parents[1]/"src/messenger_read_only"
            for number in range(1,13):
                name = f"{number:04d}.sql"
                (root/name).write_bytes((package/name).read_bytes())
            migrate(db,root)
            with db:
                db.execute("INSERT INTO accounts(id,identity) VALUES ('a',42)")
                db.execute("INSERT INTO inbox VALUES ('a',0,?)",(b"pending",))
            (root/"0013.sql").write_bytes((package/"0013.sql").read_bytes()+b"\nBROKEN SQL;")
            with self.assertRaises(sqlite3.Error):
                migrate(db,root)
            migrate(db)
            migrate(db)
            self.assertEqual(tuple(db.execute("SELECT payload,sender_id FROM inbox LEFT JOIN inbox_senders USING(account,position)").fetchone()),(b"pending",None))
            with db:
                db.execute("INSERT INTO inbox_senders VALUES ('a',0,'42',NULL,'Me')")
                db.execute("DELETE FROM inbox")
            self.assertFalse(db.execute("SELECT * FROM inbox_senders").fetchall())

    def test_folder_upgrade(self) -> None:
        """Retry failed v12 DDL without losing paused registrations, tickets or directory entries."""
        with tempfile.TemporaryDirectory() as tmp, closing(connect(Path(tmp)/"state.db")) as db:
            root = Path(tmp)
            package = Path(__file__).parents[1]/"src/messenger_read_only"
            for number in range(1,12):
                name = f"{number:04d}.sql"
                (root/name).write_bytes((package/name).read_bytes())
            migrate(db,root)
            with db:
                db.execute("INSERT INTO accounts(id,identity) VALUES ('a',42)")
                db.execute("INSERT INTO directory_state VALUES ('a',2,1,0,100)")
                db.execute("INSERT INTO directory VALUES ('a','4','person','private','[]')")
                db.execute("INSERT INTO sources VALUES ('a','4','custom')")
                db.execute("INSERT INTO disabled_sources VALUES ('a','4')")
            (root/"0012.sql").write_bytes((package/"0012.sql").read_bytes()+b"\nBROKEN SQL;")
            with self.assertRaises(sqlite3.Error):
                migrate(db,root)
            self.assertEqual(len(db.execute("SELECT * FROM directory_state").fetchone()),5)
            migrate(db)
            migrate(db)
            self.assertEqual(tuple(db.execute("SELECT * FROM directory_state").fetchone()),("a",2,1,0,100,0,0))
            self.assertEqual(db.execute("SELECT label FROM sources JOIN disabled_sources USING(account,source) JOIN directory USING(account,source)").fetchone()[0],"custom")
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())

    def test_disable_upgrade(self) -> None:
        """Roll back interrupted view replacement, retry and retain the pause across restarts."""
        with tempfile.TemporaryDirectory() as tmp, closing(connect(Path(tmp)/"state.db")) as db:
            root = Path(tmp)
            package = Path(__file__).parents[1]/"src/messenger_read_only"
            for number in range(1,11):
                name = f"{number:04d}.sql"
                (root/name).write_bytes((package/name).read_bytes())
            migrate(db,root)
            with db:
                db.execute("INSERT INTO accounts(id,identity) VALUES ('a',42)")
                db.execute("INSERT INTO directory VALUES ('a','-4','group','group','[]')")
                db.execute("INSERT INTO sources VALUES ('a','-4','existing')")
            incoming = root/"0011.sql"
            incoming.write_bytes((package/incoming.name).read_bytes()+b"\nBROKEN SQL;")
            with self.assertRaises(sqlite3.Error):
                migrate(db,root)
            self.assertEqual(db.execute("SELECT label FROM active_sources").fetchone()[0],"existing")
            migrate(db)
            self.assertEqual(db.execute("SELECT label FROM active_sources").fetchone()[0],"existing")
            with db:
                db.execute("INSERT INTO disabled_sources VALUES ('a','-4')")
            migrate(db)
            self.assertIsNone(db.execute("SELECT * FROM active_sources").fetchone())
            self.assertEqual(db.execute("SELECT label FROM sources").fetchone()[0],"existing")

    def test_media_index_retry(self):
        """Rollback a failed index build and preserve duplicate native IDs and old references on retry."""
        with tempfile.TemporaryDirectory() as tmp, closing(connect(Path(tmp)/"state.db")) as db:
            root = Path(tmp)
            package = Path(__file__).parents[1]/"src/messenger_read_only"
            for sql in package.glob("000[1-9].sql"):
                (root/sql.name).write_bytes(sql.read_bytes())
            migrate(db,root)
            with db:
                db.execute("INSERT INTO accounts(id,identity) VALUES ('a',42)")
                db.execute("INSERT INTO sources VALUES ('a','-4','existing')")
                db.execute("INSERT INTO media(id,account,source,post,native) VALUES ('x','a','-4',1,'Photo:7'),('y','a','-4',2,'Photo:7')")
            incoming = root/"0010.sql"
            sql = (package/incoming.name).read_bytes()
            incoming.write_bytes(sql+b"\nBROKEN SQL;")
            with self.assertRaises(sqlite3.Error):
                migrate(db,root)
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='media_native'").fetchone())
            incoming.write_bytes(sql)
            migrate(db,root)
            migrate(db,root)
            self.assertEqual([r[0] for r in db.execute("SELECT id FROM media INDEXED BY media_native WHERE native='Photo:7' ORDER BY id")],["x","y"])

    def test_private_directory_upgrade(self):
        """Roll back an interrupted v8 upgrade, then preserve registrations, routes and discovery on retry."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            package = Path(__file__).parents[1]/"src/messenger_read_only"
            for sql in package.glob("000[1-8].sql"):
                (root/sql.name).write_bytes(sql.read_bytes())
            with closing(connect(root/"data.db")) as db:
                migrate(db,root)
                with db:
                    db.execute("INSERT INTO accounts(id,identity) VALUES ('a',42)")
                    db.execute("INSERT INTO directory_state VALUES ('a',2,1,0,100)")
                    db.execute("INSERT INTO directory VALUES ('a','-4','group','group','[]')")
                    db.execute("INSERT INTO sources VALUES ('a','-4','existing')")
                    db.execute("INSERT INTO consumers VALUES ('c','hash','live','history','secret')")
                    db.execute("INSERT INTO routes VALUES ('c','a','-4')")
                incoming = root/"0009.sql"
                incoming.write_bytes((package/incoming.name).read_bytes()+b"\nBROKEN SQL;\n")
                with self.assertRaises(sqlite3.Error):
                    migrate(db,root)
                self.assertEqual(db.execute("SELECT max(version) FROM migrations").fetchone()[0],8)
                self.assertEqual(db.execute("SELECT source FROM active_sources").fetchone()[0],"-4")
                incoming.write_bytes((package/incoming.name).read_bytes())
                migrate(db,root)
                migrate(db,root)
                self.assertEqual(tuple(db.execute("SELECT * FROM directory_state").fetchone()),("a",2,1,0,100))
                self.assertEqual(tuple(db.execute("SELECT * FROM routes").fetchone()),("c","a","-4"))
                self.assertEqual(tuple(db.execute("SELECT * FROM directory").fetchone()),("a","-4","group","group","[]"))
                with db:
                    db.execute("INSERT INTO directory VALUES ('a','4','person','private','[]'),('a','5','bot','bot','[]')")
                    db.execute("INSERT INTO sources VALUES ('a','4','person'),('a','5','bot')")
                self.assertEqual({row[0] for row in db.execute("SELECT source FROM active_sources")},{"-4","4","5"})
                for bad in (("6","group"),("-6","bot"),("6x","private"),("0","private"),("7","unknown")):
                    with self.assertRaises(sqlite3.IntegrityError),db:
                        db.execute("INSERT INTO directory VALUES ('a',?,'invalid',?,'[]')",bad)
                self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(),[])

    def test_membership_upgrade(self):
        """Upgrade a populated v7 database twice and preserve dormant legacy sources."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for sql in (Path(__file__).parents[1]/"src/messenger_read_only").glob("000[1-7].sql"):
                (root/sql.name).write_bytes(sql.read_bytes())
            with closing(connect(root/"data.db")) as db:
                migrate(db,root)
                with db:
                    db.execute("INSERT INTO accounts(id,identity) VALUES ('a',1)")
                    db.execute("INSERT INTO sources VALUES ('a','-1','legacy')")
                migrate(db)
                migrate(db)
                self.assertEqual(db.execute("SELECT label FROM sources").fetchone()[0],"legacy")
                self.assertIsNone(db.execute("SELECT * FROM active_sources").fetchone())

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

    def test_sequence_upgrade(self) -> None:
        """Preserve legacy retry bytes and roll back a failed sequence allocation."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for file in (Path(__file__).parents[1]/"src/messenger_read_only").glob("000[1-6].sql"):
                (root/file.name).write_bytes(file.read_bytes())
            with closing(connect(root/"state.db")) as db:
                migrate(db,root)
                with db:
                    db.execute("INSERT INTO accounts(id,identity) VALUES ('a',1)")
                    db.execute("INSERT INTO sources VALUES ('a','10','sample')")
                    db.execute("INSERT INTO consumers VALUES ('c','hash','live','history','secret')")
                    db.execute("INSERT INTO deliveries(event,consumer,body,attempts,due,blocked) VALUES ('old','c',?,3,500,1)",(' { "version": "0.1" } ',))
                before = tuple(db.execute("SELECT * FROM deliveries").fetchone())
                migrate(db)
                with self.assertRaises(sqlite3.IntegrityError),db:
                    db.execute("INSERT INTO source_sequences VALUES ('a','10',1)")
                    db.execute("UPDATE deliveries SET source_sequence=0")
                migrate(db)
                self.assertEqual(tuple(db.execute("SELECT * FROM deliveries").fetchone()),before+(None,None))
                self.assertFalse(db.execute("SELECT 1 FROM source_sequences").fetchone())
                self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(),[])

    def test_delivery_upgrade(self) -> None:
        """Preserve v5 work through upgrade, interrupted settlement and a repeat migration."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for file in (Path(__file__).parents[1]/"src/messenger_read_only").glob("000[1-5].sql"):
                (root/file.name).write_bytes(file.read_bytes())
            with closing(connect(root/"state.db")) as db:
                migrate(db,root)
                with db:
                    db.execute("INSERT INTO consumers VALUES ('c','hash','live','history','secret')")
                    db.execute("INSERT INTO accounts(id,identity) VALUES ('a',1)")
                    db.execute("INSERT INTO sources VALUES ('a','1','s')")
                    db.execute("INSERT INTO routes VALUES ('c','a','1')")
                    db.execute("INSERT INTO jobs VALUES ('j','c','a','1',1,0,0,1,'k',NULL)")
                    db.execute("INSERT INTO deliveries VALUES ('e','c','j','pending',0,3,123,'http_422')")
                    db.execute("INSERT INTO deliveries VALUES ('f','c','j','ack',1,1,0,NULL)")
                migrate(db)
                with self.assertRaises(sqlite3.IntegrityError),db:
                    db.execute("UPDATE deliveries SET done=1,settled_at=200 WHERE event='e'")
                    self.assertEqual(db.execute("SELECT finished_at FROM jobs").fetchone()[0],200)
                    db.execute("UPDATE deliveries SET abandoned=1")
                migrate(db)
                self.assertIsNone(db.execute("SELECT finished_at FROM jobs").fetchone()[0])
                self.assertEqual(tuple(db.execute("SELECT body,attempts,due,blocked,settled_at FROM deliveries WHERE event='e'").fetchone()),("pending",3,123,1,None))
                self.assertTrue(db.execute("SELECT settled_at FROM deliveries WHERE event='f'").fetchone()[0])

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
