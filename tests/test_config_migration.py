"""Preserve configuration overrides, comments and repeatability before activation."""

import runpy
import unittest
from pathlib import Path


class ConfigMigrationTests(unittest.TestCase):
    """Exercise the release's actual config migration using synthetic operator input."""

    def test_preservation(self) -> None:
        """Preserve empty settings and CRLF on repeat while adding an absent option and section."""
        root = Path(__file__).resolve().parents[1]
        merge = runpy.run_path(str(root/"scripts/config_migration.py"))["merged"]
        current = b"[server]\r\n# local port\r\nport = 8800\r\n[account]\r\napi_id =\r\n"
        defaults = (root/"config.example.ini").read_bytes()
        result = merge(current,defaults)
        self.assertIn(current,result)
        self.assertIn(b"[media]\r\n",result)
        self.assertIn(b"jobs_per_consumer = 100\r\n",result)
        self.assertIn(b"payload_days = 7\r\n",result)
        self.assertIn(b"retry_max_seconds = 300\r\n",result)
        custom = current+b"[limits]\r\ncallbacks_per_consumer = 2\r\n"
        migrated = merge(custom,defaults)
        self.assertIn(b"callbacks_per_consumer = 2\r\n",migrated)
        self.assertEqual(merge(migrated,defaults),migrated)
        self.assertEqual(result,merge(result,defaults))
        self.assertEqual(merge(b"",defaults),defaults)
