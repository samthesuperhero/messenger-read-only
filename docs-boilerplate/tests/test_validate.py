"""Portable contract tests; no host provisioning or external dependencies.

Placeholder notation used in this file: the double-braced service_id token
represents the operator-selected service slug (at most 31 lowercase ASCII slug
characters). In the invalid-document fixture it is deliberately left unresolved
to prove that product validation rejects unfinished template substitution.
"""
import copy
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location("kit_validate", Path(__file__).parents[1] / "validate.py")
v = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(v)


class KitTests(unittest.TestCase):
    """Exercise kit selection, profile rendering and product acceptance with isolated fixtures."""

    def setUp(self):
        """Load the real registry and create a fresh minimal selection for each test."""
        self.registry, self.blocks = v.load_master(v.KIT)
        self.data = {
            "values": {
                "project_name": "Example", "service_id": "example",
                "deliverable": "Worker", "first_operation": "Process one item",
                "process_layout": "One asyncio process",
                "selinux_mode": "disabled",
                "target_releases": ["RHEL 10", "CentOS Stream 10", "Fedora Server 44"],
                "master_fingerprint": v.kit_fingerprint(v.KIT),
            },
            "features": dict.fromkeys(self.registry["features"], False),
        }

    def render(self, root, data):
        """Create fixture documents for a product variant.

        :param root: Disposable output directory.
        :param data: Complete interview selections.
        :returns: Validated field values and active guard names."""
        values, guards = v.select(self.registry, data, "fixture")
        names = list(self.registry["core_documents"])
        names += [spec["path"] for spec in self.registry["documents"].values()
                  if spec["guard"] in guards]
        for name in names:
            file = root / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("Fixture document\n", encoding="utf-8")
        (root / "README.md").write_text("[Manual uninstall](docs/UNINSTALL.md)\n", encoding="utf-8")
        (root / "docs/OPERATIONS.md").write_text("[Manual uninstall](UNINSTALL.md)\n", encoding="utf-8")
        (root / "docs/UNINSTALL.md").write_text("Verify the fixture host identity.\n\n```bash\nid -u\n```\n", encoding="utf-8")
        shutil.copyfile(v.KIT / self.registry["agents_template"], root / "AGENTS.md")
        (root / "docs/DECISIONS.md").write_text(values["master_fingerprint"], encoding="utf-8")
        (root / self.registry["profile_output"]).write_text(
            v.profile_text(self.blocks, values, guards), encoding="utf-8")
        return values, guards

    def test_selected_profiles(self):
        """Verify required and inactive documents for representative independent feature selections."""
        variants = [self.data]
        browser = copy.deepcopy(self.data)
        browser["features"].update(postgres=True, frontend=True, http_listener=True)
        browser["values"].update(asset_mode="public", auth_mode="session")
        browser["values"]["selinux_mode"] = "active"
        variants.append(browser)
        host_tests = copy.deepcopy(self.data)
        host_tests["features"]["host_tests"] = True
        variants.append(host_tests)
        for mode in ("command_event", "bounded_rpc"):
            broker = copy.deepcopy(self.data)
            broker["features"]["rabbitmq"] = True
            broker["values"]["broker_modes"] = {"example": mode}
            variants.append(broker)
        for data in variants:
            with self.subTest(features=data["features"]), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                values, guards = self.render(root, data)
                v.check_product(root, self.registry, self.blocks, values, guards)
                self.assertEqual((root / "docs/HOST-TESTS.md").exists(), data["features"]["host_tests"])
                self.assertEqual((root / "docs/DATABASE.md").exists(), data["features"]["postgres"])
                self.assertEqual((root / "docs/FRONTEND.md").exists(), data["features"]["frontend"])
                self.assertEqual((root / "docs/RABBITMQ.md").exists(), data["features"]["rabbitmq"])

    def test_invalid_selections(self):
        """Reject unsupported targets, identities, dependencies and provenance."""
        missing = copy.deepcopy(self.data)
        del missing["values"]["service_id"]
        dependency = copy.deepcopy(self.data)
        dependency["features"]["websocket"] = True
        host = copy.deepcopy(self.data)
        host["values"]["target_releases"] = ["Ubuntu 24.04"]
        identity = copy.deepcopy(self.data)
        identity["values"]["service_id"] = "x" * 32
        provenance = copy.deepcopy(self.data)
        provenance["values"]["master_fingerprint"] = "sha256:" + "0" * 64
        missing_selinux = copy.deepcopy(self.data)
        del missing_selinux["values"]["selinux_mode"]
        invalid_selinux = copy.deepcopy(self.data)
        invalid_selinux["values"]["selinux_mode"] = "automatic"
        for data in (missing, dependency, host, identity, provenance, missing_selinux, invalid_selinux):
            with self.subTest(data=data), self.assertRaises(ValueError):
                v.select(self.registry, data, "fixture")

    def test_invalid_product_documents(self):
        """Reject stale profiles, unresolved template syntax and inconsistent product inventory."""
        for kind in ("inactive_row", "placeholder", "inactive_document", "missing_stack", "provenance"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                values, guards = self.render(root, self.data)
                if kind == "inactive_row":
                    with (root / "docs/PROFILE.md").open("a", encoding="utf-8") as stream:
                        stream.write("\n| PostgreSQL | unexpected |\n")
                elif kind == "placeholder":
                    (root / "README.md").write_text("[Manual uninstall](docs/UNINSTALL.md)\n{{service_id}}", encoding="utf-8")
                elif kind == "inactive_document":
                    (root / "docs/DATABASE.md").write_text("Unexpected", encoding="utf-8")
                elif kind == "missing_stack":
                    (root / "docs/STACK.md").unlink()
                else:
                    (root / "docs/DECISIONS.md").write_text("Missing provenance", encoding="utf-8")
                with self.assertRaises(ValueError):
                    v.check_product(root, self.registry, self.blocks, values, guards)

    def test_fresh_copy_requires_all_guides(self):
        """Reject incomplete copies before recording a new product fingerprint."""
        with tempfile.TemporaryDirectory() as tmp:
            copied = shutil.copytree(v.KIT, Path(tmp) / "docs-boilerplate")
            for name in (".gitattributes", "INTEGRATIONS.md"):
                with self.subTest(name=name):
                    path = copied / name
                    path.unlink()
                    with self.assertRaisesRegex(ValueError, "incomplete kit copy"):
                        v.load_master(copied)
                    shutil.copyfile(v.KIT / name, path)

    def test_reserved_runtime_identity(self):
        """A valid slug must still be suitable for a dedicated non-root service."""
        self.data["values"]["service_id"] = "root"
        with self.assertRaisesRegex(ValueError, "non-root account"):
            v.select(self.registry, self.data, "fixture")

    def test_agent_rules_and_local_additions(self):
        """Allow site-specific instructions after the baseline and reject a missing mandatory rule."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            values, guards = self.render(root, self.data)
            agents = root / "AGENTS.md"
            baseline = agents.read_text(encoding="utf-8")
            local = "\n## Project commands\n\nRun the worker tests before deployment.\n"
            agents.write_bytes((baseline + local).replace("\n", "\r\n").encode("utf-8"))
            v.check_product(root, self.registry, self.blocks, values, guards)
            agents.write_text(baseline + local + baseline, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate agent instructions"):
                v.check_product(root, self.registry, self.blocks, values, guards)
            agents.write_text("\n".join(line for line in baseline.splitlines() if "Long lines are acceptable." not in line) + local, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "complete agent instructions"):
                v.check_product(root, self.registry, self.blocks, values, guards)

    def test_uninstall_runbook_contract(self):
        """Reject guides without command lines and links pointing to the kit instead of the product."""
        for path, text, error in (
            ("docs/UNINSTALL.md", "See the lifecycle guide.", "missing manual shell"),
            ("docs/UNINSTALL.md", "```sh\n# work in progress\n```", "missing manual shell"),
            ("README.md", "[Instructions](docs-boilerplate/UNINSTALL.md)", "missing relative link"),
            ("docs/OPERATIONS.md", "[Instructions](docs/UNINSTALL.md)", "missing relative link"),
        ):
            with self.subTest(path=path, text=text), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                values, guards = self.render(root, self.data)
                (root / path).write_text(text, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, error):
                    v.check_product(root, self.registry, self.blocks, values, guards)

    def test_required_development_deliverables(self):
        """Reject missing or empty development records for every product profile.

        Exercise the required-document gate with an otherwise valid minimal
        product. Content quality and IDE readability require separate review.
        """
        for name in ("docs/DEVLOG.md", "docs/DECISIONS.md", "docs/DEVELOPMENT.md", "docs/UNINSTALL.md"):
            self.assertIn(name, self.registry["core_documents"])
            for state in ("missing", "empty"):
                with self.subTest(document=name, state=state), tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    values, guards = self.render(root, self.data)
                    if state == "missing":
                        (root / name).unlink()
                    else:
                        (root / name).write_text(" \n", encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "missing or empty"):
                        v.check_product(root, self.registry, self.blocks, values, guards)

    def test_release_minimums_without_ceilings(self):
        """Reject releases below each documented baseline and permit higher numbered targets."""
        for distro, floor in self.registry["fields"]["target_releases"]["minimum_major"].items():
            with self.subTest(distro=distro):
                self.data["values"]["target_releases"] = [f"{distro} {floor - 1}.99"]
                with self.assertRaisesRegex(ValueError, "unsupported target release"):
                    v.select(self.registry, self.data, "fixture")
                self.data["values"]["target_releases"] = [f"{distro} {floor + 10}"]
                v.select(self.registry, self.data, "fixture")

    def test_product_cli_after_copy(self):
        """Exercise a copied kit through the operator-facing CLI and detect drift in that copy."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            kit = shutil.copytree(v.KIT, root / "docs-boilerplate")
            script = kit / "validate.py"
            cli = [sys.executable, "-B", str(script)]
            values = self.data["values"]
            values["master_fingerprint"] = subprocess.check_output([*cli, "--fingerprint"], text=True, cwd=root).strip()
            self.render(root, self.data)
            self.assertTrue((root / "docs/PROFILE.md").read_text(encoding="utf-8").startswith("# Example deployment profile"))
            selection = root / "docs/selected.toml"
            selection.write_text("[values]\n" + "\n".join(f"{key} = {json.dumps(val)}" for key, val in values.items())
                                 + "\n[features]\n" + "\n".join(f"{key} = false" for key in self.data["features"]), encoding="utf-8")
            for args in (["--selections", str(selection)], ["--product", "."]):
                subprocess.run([*cli, *args], cwd=root, check=True, capture_output=True)
            (kit / "STACK.md").write_text("Changed after selection", encoding="utf-8")
            result = subprocess.run([sys.executable, "-B", str(v.KIT / "validate.py"), "--product", str(root)], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("mismatched product kit", result.stderr)

    def test_fingerprint_copy_and_changes(self):
        """Verify EOL and cache independence while detecting path and content changes."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            file = root / "README.md"
            file.write_bytes(b"one\ntwo\n")
            original = v.kit_fingerprint(root)
            file.write_bytes(b"one\r\ntwo\r\n")
            (root / "__pycache__").mkdir()
            (root / "__pycache__/ignored.pyc").write_bytes(b"cache")
            self.assertEqual(original, v.kit_fingerprint(root))
            file.write_bytes(b"changed\n")
            self.assertNotEqual(original, v.kit_fingerprint(root))
            file.write_bytes(b"one\ntwo\n")
            file.rename(root / "RENAMED.md")
            self.assertNotEqual(original, v.kit_fingerprint(root))


if __name__ == "__main__":
    unittest.main()
