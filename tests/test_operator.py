"""Drive actual CLI parsing, interactive registration boundary and source provisioning."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from messenger_read_only.cli import main


class OperatorTests(unittest.TestCase):
    """Use protected fixture files and mock only account-network authentication."""

    def test_register_and_route(self) -> None:
        """Register an existing identity, subscribe a consumer and inspect durable status."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root/"settings.ini"
            cfg.write_text(f"[storage]\nstate={root/'state'}\ncache={root/'cache'}\n[account]\napi_id=1\napi_hash_file={root/'app.secret'}\n")
            for purpose in ("app","api","callback"):
                path = root/(purpose+".secret")
                path.write_text(purpose+"-synthetic-secret")
                path.chmod(0o600)

            def invoke(*args):
                """Run the CLI with public arguments and return sanitized status and captured output.

                :param args: Subcommand and its operator-supplied arguments.
                """
                with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err, patch("sys.argv",["messenger-read-only","--config",str(cfg),*args]):
                    code = main()
                return code,out.getvalue(),err.getvalue()

            user = SimpleNamespace(id=10,bot=False,phone="15555550101")
            with (patch("sys.stdin.isatty",return_value=True),
                  patch("getpass.getpass",side_effect=["+15555550101","12345"]),
                  patch("telethon.TelegramClient.connect"),
                  patch("telethon.TelegramClient.get_me",side_effect=[None,user]),
                  patch("telethon.TelegramClient.send_code_request"),
                  patch("telethon.TelegramClient.sign_in")):
                self.assertEqual(invoke("account-add","demo")[0],0)
            def verified(db,account):
                """Publish a synthetic verified directory for the requested account.

                :param db: Active CLI connection.
                :param account: Operator label selected for registration.
                """
                with db:
                    db.execute("UPDATE runtime SET heartbeat=unixepoch()")
                    db.execute("UPDATE accounts SET state='online' WHERE id=?",(account,))
                    db.execute("INSERT OR IGNORE INTO directory VALUES (?,'-1000000000001','Demo','channel','[]')",(account,))

            self.assertEqual(invoke("source-add","demo","-1000000000001","Demo channel")[0],1)
            refresh = patch("messenger_read_only.directory.request_refresh",verified)
            refresh.start()
            self.addCleanup(refresh.stop)
            self.assertEqual(invoke("source-add","demo","-1000000000001","Demo channel")[0],0)
            self.assertEqual(invoke("consumer-set","reader","--live","http://127.0.0.1:9000/live","--history","http://127.0.0.1:9000/history","--api-token-file",str(root/"api.secret"),"--callback-token-file",str(root/"callback.secret"))[0],0)
            self.assertEqual(invoke("subscribe","reader","demo","-1000000000001")[0],0)
            code,job,_ = invoke("backfill","reader","demo","-1000000000001","3","--key","example")
            self.assertEqual(code,0)
            code,out,err = invoke("status")
            state = json.loads(out)
            self.assertEqual((state["account_count"],state["subscription_count"]),(1,1))
            self.assertEqual(state["jobs"][0]["job_id"],job.strip())
            self.assertNotIn("synthetic-secret",out+err)
            self.assertEqual(invoke("source-disable","demo","Demo channel")[0],0)
            self.assertEqual(invoke("source-disable","demo","-1000000000001")[0],0)
            self.assertFalse(json.loads(invoke("status")[1])["sources"][0]["enabled"])
            self.assertEqual(invoke("source-enable","demo","missing")[0],1)
            self.assertEqual(invoke("source-enable","demo","-1000000000001")[0],0)
            self.assertTrue(json.loads(invoke("status")[1])["sources"][0]["enabled"])
            self.assertEqual(invoke("backfill","reader","demo","-1000000000001","3","--key","example")[1],job)
            cfg.write_text("[media]\ncache_idle_days = -1")
            code,_,_ = invoke("config-check")
            self.assertEqual(code,78)
