"""Run the public Bash wrapper and service process with an isolated empty configuration."""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path


class EmptyStartup(unittest.TestCase):
    """Verify the first operation without an upstream credential or network connection."""

    def test_empty_backend(self) -> None:
        """Start the actual CLI service, poll loopback readiness and inspect the Bash report."""
        bash = shutil.which("bash")
        if not bash:
            self.skipTest("Bash required for executable-wrapper check")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root/"test.ini"
            with socket.socket() as probe:
                probe.bind(("127.0.0.1",0))
                port = probe.getsockname()[1]
            config.write_text(f"[server]\nport={port}\n[storage]\nstate={root/'state'}\ncache={root/'cache'}\n[account]\napi_hash_file={root/'absent.secret'}\n", encoding="utf8")
            wrapper = Path(__file__).resolve().parents[1]/"messenger-read-only"
            env = {**os.environ,"MESSENGER_READ_ONLY_PYTHON":Path(sys.executable).as_posix()}
            args = [bash,wrapper.as_posix(),"--config",config.as_posix()]
            launch = [*args,"serve"]
            if os.name == "nt":
                # MSYS and the Windows venv launcher each spawn a child. Own the actual daemon PID.
                env["PYTHONPATH"] = os.pathsep.join([*sys.path,env.get("PYTHONPATH","")])
                launch = [sys._base_executable,"-m","messenger_read_only.cli","--config",str(config),"serve"]
            process = subprocess.Popen(launch,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
            try:
                deadline = time.monotonic()+12
                while time.monotonic()<deadline:
                    if process.poll() is not None:
                        self.fail(process.communicate()[1])
                    try:
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/ready",timeout=1) as response:
                            self.assertEqual(json.load(response),{"status":"ready"})
                            break
                    except OSError:
                        time.sleep(0.1)
                else:
                    self.fail("backend never reported readiness")
                result = subprocess.run([*args,"status"],env=env,capture_output=True,text=True,check=True,timeout=5)
                status = json.loads(result.stdout)
                self.assertEqual((status["account_count"],status["subscription_count"]),(0,0))
                self.assertEqual(status["accounts"],[])
            finally:
                process.terminate()
                process.communicate(timeout=10)
