"""Exercise the deployment warning policy without making privileged host changes."""

import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


class HostResultTests(unittest.TestCase):
    """Feed synthetic probe results to the real host phase interpreter."""

    def setUp(self) -> None:
        """Load the Fedora orchestrator without invoking any Linux-only provisioning operations."""
        path = Path(__file__).resolve().parents[1]/"scripts/lifecycle.py"
        spec = importlib.util.spec_from_file_location("fixture_lifecycle",path)
        self.lifecycle = importlib.util.module_from_spec(spec)
        posix_imports = {name:Mock() for name in ("pwd","grp","fcntl")} if os.name=="nt" else {}
        with patch.dict(sys.modules,posix_imports):
            spec.loader.exec_module(self.lifecycle)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.lifecycle.LIFE = Path(temp.name)
        (self.lifecycle.LIFE/"reports").mkdir()
        self.lifecycle.save = lambda path,obj: path.write_text(json.dumps(obj))
        self.journal = dict(run="example",revision="fixture")

    def execute(self, batches, answers) -> str:
        """Run a phase with controlled probe outcomes and capture CLI-readable results.

        :param batches: Ordered lists of probe results returned on successive attempts.
        :param answers: Simulated CLI decisions consumed only for actionable warnings.
        """
        self.lifecycle.as_service = Mock(side_effect=[SimpleNamespace(returncode=0,stdout=json.dumps(batch)) for batch in batches])
        self.lifecycle.warning_decision = Mock(side_effect=answers)
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            self.lifecycle.checks(Path("fixture"),"preflight",self.journal)
        return stream.getvalue()

    def test_upgrade_stops_old_writer(self) -> None:
        """Require successful stop before migration and avoid downtime for unchanged reruns."""
        lifecycle = self.lifecycle
        lifecycle.UNIT = lifecycle.LIFE/"fixture.service"
        lifecycle.UNIT.touch()
        lifecycle.command = Mock(side_effect=OSError("stop failed"))
        lifecycle.as_service = Mock()
        exe = Path("fixture")
        with self.assertRaises(OSError):
            lifecycle.migrate_state(exe,{"revision":"old"},"new")
        lifecycle.as_service.assert_not_called()
        lifecycle.command.side_effect = None
        lifecycle.migrate_state(exe,{"revision":"old"},"new")
        lifecycle.command.assert_called_with(["/usr/bin/systemctl","stop","fixture.service"])
        lifecycle.as_service.assert_called_once_with([exe,"migrate"])
        lifecycle.command.reset_mock()
        lifecycle.migrate_state(exe,{"revision":"new"},"new")
        lifecycle.migrate_state(exe,{},"new")
        lifecycle.command.assert_not_called()

    def test_missing_rpm_is_named(self) -> None:
        """Keep package-specific RPM diagnostics visible when the batch query fails."""
        self.lifecycle.command = Mock(side_effect=[
            SimpleNamespace(returncode=0,stdout="bash\n"),
            SimpleNamespace(returncode=1,stdout="bash\npackage sqlite-libs is not installed\n",stderr=""),
        ])
        with self.assertRaisesRegex(ValueError,"package sqlite-libs is not installed"):
            self.lifecycle.host_packages()
        self.assertNotIn("python3-pip-wheel",self.lifecycle.command.call_args.args[0])

    def test_bootstrap_integrity(self) -> None:
        """Accept the approved wheel and reject corrupted bytes before executing pip."""
        wheel = self.lifecycle.bootstrap_wheel()
        with patch.object(Path,"read_bytes",return_value=b"invalid wheel"):
            with self.assertRaisesRegex(ValueError,"checksum mismatch"):
                self.lifecycle.bootstrap_wheel()
        self.assertTrue(wheel.is_file())

    def test_retry_and_continue(self) -> None:
        """Retry runs probes again; separate warnings must each receive an explicit decision."""
        warning = dict(id="cache-headroom",state="WARNING")
        output = self.execute([[warning],[warning,dict(id="second",state="WARNING")]],["r","c","c"])
        self.assertEqual(self.lifecycle.as_service.call_count,2)
        self.assertEqual(self.lifecycle.warning_decision.call_count,3)
        self.assertIn("WARNING",output)
        self.assertNotIn("\x1b",output)
        self.assertTrue(self.journal["warnings"])
        report = json.loads((self.lifecycle.LIFE/"reports/example.json").read_text())
        self.assertEqual(len(report["phases"]),2)

    def test_failure_precedence_and_aborts(self) -> None:
        """Mixed failures disallow warning waivers, and unattended runs exit nonzero."""
        warning = dict(id="cache-headroom",state="WARNING")
        with self.assertRaises(ValueError):
            self.execute([[warning,dict(id="access",state="FAILED")]],[])
        self.lifecycle.warning_decision.assert_not_called()
        for answer,code in (("a",2),("missing",3)):
            with self.assertRaises(SystemExit) as exc:
                self.execute([[warning]],[answer])
            self.assertEqual(exc.exception.code,code)
        output = self.execute([[dict(id="http-readiness",state="PASSED")]],[])
        self.assertIn("PASSED",output)
