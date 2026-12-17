"""Verify the Linux central node launcher using local processes and no publications."""

import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import tempfile
import time
import unittest


LAUNCHER = Path(__file__).resolve().parents[2] / "start-server"


class ServerLauncherTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="server-launch-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.env = {**os.environ, "XDG_DATA_HOME": temp.name}
        self.log = self.root / "output"
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.address = sock.getsockname()
        self.command = [LAUNCHER, "--port", str(self.address[1])]

    def launch(self, *args):
        with self.log.open("w") as log:
            process = subprocess.Popen([*self.command, *args], env=self.env, stdout=log, stderr=subprocess.STDOUT)

        def cleanup():
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=20)

        self.addCleanup(cleanup)
        deadline = time.monotonic() + 10
        while process.poll() is None and time.monotonic() < deadline:
            log = self.log.read_text()
            if f"Server ready. Broker 127.0.0.1:{self.address[1]}" in log:
                break
            time.sleep(0.03)
        else:
            self.fail(self.log.read_text())
        self.assertIn("subscribed to observations", log)
        self.db_socket = Path(re.search(r"Listening on (.+)", log)[1])
        self.assertTrue(self.db_socket.is_socket())
        children = Path(f"/proc/{process.pid}/task/{process.pid}/children").read_text().split()
        self.pids = {Path(f"/proc/{pid}/comm").read_text().strip(): int(pid) for pid in children}
        self.assertEqual(set(self.pids), {"broker", "tacdb-server", "target-service"})
        with socket.create_connection(self.address, timeout=1):
            pass
        # A wildcard listener would accept this second Linux loopback address.
        with self.assertRaises(ConnectionRefusedError):
            with socket.create_connection(("127.0.0.2", self.address[1]), timeout=1):
                pass
        return process

    def assert_stopped(self):
        self.assertFalse(self.db_socket.parent.exists())
        for pid in self.pids.values():
            self.assertFalse(Path(f"/proc/{pid}").exists())
        with self.assertRaises(ConnectionRefusedError):
            with socket.create_connection(self.address, timeout=1):
                pass

    def test_restart_and_shutdown(self):
        for sig in (signal.SIGINT, signal.SIGTERM):
            process = self.launch()
            self.assertTrue((self.root / "tac-os/server/tacdb.json").is_file())
            process.send_signal(sig)
            self.assertEqual(process.wait(timeout=10), 0, self.log.read_text())
            self.assert_stopped()

    def test_failed_service_stops_its_peers(self):
        data = self.root / "custom db.json"
        process = self.launch("--host", "127.0.0.1", "--data", data)
        self.assertTrue(data.is_file())
        os.kill(self.pids["broker"], signal.SIGTERM)
        self.assertNotEqual(process.wait(timeout=10), 0)
        self.assert_stopped()

    def test_busy_port_is_not_reported_ready(self):
        with socket.socket() as other:
            other.bind(self.address)
            other.listen()
            result = subprocess.run(self.command, env=self.env, capture_output=True, text=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("Server ready", result.stdout)
            self.assertIn("Broker exited unexpectedly", result.stderr)
            self.assertFalse(Path(re.search(r"Listening on (.+)", result.stderr)[1]).parent.exists())

    def test_rejects_wildcard_and_invalid_port(self):
        for option in (["--host", "0.0.0.0"], ["--port", "65536"]):
            result = subprocess.run([LAUNCHER, *option], env=self.env, capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 2)
            self.assertIn(option[0], result.stderr)
        self.assertFalse((self.root / "tac-os").exists())


if __name__ == "__main__":
    unittest.main()
