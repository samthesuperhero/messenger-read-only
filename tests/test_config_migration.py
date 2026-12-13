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
        self.assertEqual(result,merge(result,defaults))
        self.assertEqual(merge(b"",defaults),defaults)
