"""Verify the desktop session's Analyzer process: launch config, camera, pose forwarding, cleanup."""

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

MAP = Path(__file__).resolve().parents[2] / "app/map"
sys.path.insert(0, str(MAP))
from desktop_session import AnalyzerProcess, DesktopSession, LocalBackground, require_phone_camera

# Records its launch and every pose packet; exits with status 3 on the pose {"status":"exit"}.
# Like tacvm with a vision helper, it leaves a child that ignores the VM's own termination.
FAKE_VM = """#!/usr/bin/env python3
import json, os, socket, subprocess, sys
out = os.environ["FAKE_ANALYZER_OUT"]
helper = subprocess.Popen(["sleep", "60"])
with open(sys.argv[3]) as source, open(out + "/launch.json", "w") as target:
    json.dump({"argv": sys.argv[1:], "config": json.load(source),
               "image": os.environ.get("TACOS_VISION_IMAGE"), "helper": helper.pid}, target)
host = socket.socket(fileno=0)
while True:
    packet = host.recv(4096)
    if not packet:
        sys.exit(0)
    with open(out + "/poses", "a") as poses:
        poses.write(packet.decode() + "\\n")
    if json.loads(packet).get("status") == "exit":
        sys.exit(3)
"""


def running(pid):
    """False for a missing or zombie process (Linux /proc)."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except FileNotFoundError:
        return False


def wait_for(condition, description):
    deadline = time.monotonic() + 5
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out waiting for {description}")
        time.sleep(0.01)


class DesktopAnalyzerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.vm = self.directory / "tacvm"
        self.vm.write_text(FAKE_VM)
        self.vm.chmod(0o700)
        self.private = self.directory / "private"
        self.private.mkdir()
        environment = patch.dict(os.environ, {"FAKE_ANALYZER_OUT": str(self.directory)})
        environment.start()
        self.addCleanup(environment.stop)
        self.analyzer = AnalyzerProcess(str(self.vm), "analyzer.bc", self.private, "phone-A", None)
        self.addCleanup(self.analyzer.close)
        self.image = self.directory / "camera.png"

    def poses(self):
        path = self.directory / "poses"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def test_only_the_phone_camera_is_accepted(self):
        for source in (None, "", "/dev/video42"):
            require_phone_camera(source)
        # The phone heading does not describe any other source.
        for source in ("test-pattern", "/dev/video7", "/dev/null"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                require_phone_camera(source)
            with self.subTest(source=source), self.assertRaises(ValueError):
                AnalyzerProcess(str(self.vm), "analyzer.bc", self.private, "phone-A", source)

    def test_runs_only_while_the_camera_is_live(self):
        fix = {"status": "fix", "latitude": 59.95, "longitude": 30.31, "accuracyM": 5, "headingDeg": 135}
        self.analyzer.sync(False, self.image, fix, "red")
        self.assertIsNone(self.analyzer.proc)

        self.analyzer.sync(True, self.image, fix, "red")
        wait_for(lambda: self.poses() == [fix], "the first pose")
        launch = json.loads((self.directory / "launch.json").read_text())
        config = launch["config"]
        self.assertEqual(launch["argv"][:2], ["analyzer.bc", "--config"])
        self.assertEqual(launch["image"], str(self.image))
        self.assertEqual(config, {"ipcSocket": str(self.private / "ipc.sock"),
                                  "app": {"observerId": "phone-A", "cycles": 0, "poseSource": "host",
                                          "team": "red"}})
        self.assertEqual((self.private / "analyzer.json").stat().st_mode & 0o777, 0o600)

        # Only pose changes are forwarded.
        self.analyzer.sync(True, self.image, dict(fix), "red")
        moved = {**fix, "headingDeg": 140}
        self.analyzer.sync(True, self.image, moved, "red")
        wait_for(lambda: self.poses() == [fix, moved], "the changed pose")

        proc = self.analyzer.proc
        self.assertTrue(running(launch["helper"]))
        self.analyzer.sync(False, self.image, moved, "red")
        self.assertIsNone(self.analyzer.proc)
        self.assertIsNotNone(proc.poll())
        wait_for(lambda: not running(launch["helper"]), "the vision helper to stop with the Analyzer")

    def test_runs_only_while_a_team_is_tagged(self):
        """#199: no team, no uploads; another team restarts the Analyzer with that team."""
        fix = {"status": "fix", "latitude": 59.95, "longitude": 30.31, "accuracyM": 5, "headingDeg": 135}
        self.analyzer.sync(True, self.image, fix, None)
        self.assertIsNone(self.analyzer.proc)

        self.analyzer.sync(True, self.image, fix, "red")
        first = self.analyzer.proc
        wait_for(lambda: self.poses() == [fix], "the first pose")
        self.analyzer.sync(True, self.image, fix, "blue")
        self.assertIsNotNone(first.poll(), "the red Analyzer kept running")
        wait_for(lambda: self.poses() == [fix, fix], "the pose for the blue Analyzer")
        launch = json.loads((self.directory / "launch.json").read_text())
        self.assertEqual(launch["config"]["app"]["team"], "blue")

        self.analyzer.sync(True, self.image, fix, None)
        self.assertIsNone(self.analyzer.proc)
        wait_for(lambda: not running(launch["helper"]), "the helper to stop with the released team")

    def test_team_buttons_are_sticky(self):
        """#199: the session's red and blue buttons toggle, switch and reset with the camera."""
        session = DesktopSession(LocalBackground(self.directory), {"status": "background"},
                                 analyzer=self.analyzer)
        session.camera_image = self.directory / "camera.png"
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            session.receive(b"camera.team red")
            self.assertIsNone(session.camera_team, "a team was tagged without a live camera")
            session.camera_status = "live"
            session.update_map()
            self.assertEqual(json.loads(session.pending)["cameraTeam"], "off")
            steps = [(b"camera.team red", "red"), (b"camera.team blue", "blue"),
                     (b"camera.team blue", None), (b"camera.team blue", "blue")]
            for packet, team in steps:
                session.receive(packet)
                self.assertEqual(session.camera_team, team, packet)
                self.assertEqual(json.loads(session.pending)["cameraTeam"], team or "off")
            session.stop_camera()
        self.assertIsNone(session.camera_team)
        self.assertEqual(stderr.getvalue().splitlines(), [
            "Map: tagging red targets", "Map: tagging blue targets", "Map: tagging stopped",
            "Map: tagging blue targets"])

    def test_reports_an_exit_and_waits_for_the_next_camera_start(self):
        self.analyzer.sync(True, self.image, {"status": "exit"}, "red")
        proc = self.analyzer.proc
        wait_for(lambda: proc.poll() is not None, "the Analyzer to exit")
        launch = json.loads((self.directory / "launch.json").read_text())
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            self.analyzer.sync(True, self.image, {"status": "waiting"}, "red")
        self.assertEqual(stderr.getvalue(), "Map: Analyzer stopped with status 3\n")
        self.assertIsNone(self.analyzer.proc)
        wait_for(lambda: not running(launch["helper"]), "the orphaned helper to stop")

        self.analyzer.sync(False, self.image, {"status": "waiting"}, "red")
        self.analyzer.sync(True, self.image, {"status": "waiting"}, "red")
        self.assertIsNotNone(self.analyzer.proc)

    def test_missing_vm_is_reported_once(self):
        self.vm.unlink()
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            self.analyzer.sync(True, self.image, {"status": "waiting"}, "red")
            self.analyzer.sync(True, self.image, {"status": "waiting"}, "red")
        lines = stderr.getvalue().splitlines()
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith("Map: cannot start the Analyzer: "), lines)
        self.assertIsNone(self.analyzer.proc)
        self.assertFalse((self.directory / "launch.json").exists())

    def test_launcher_rejects_an_observer_without_the_desktop_window(self):
        for extra, message in ((["--no-settings", "--observer-id", "phone-A"], "needs the desktop settings window"),
                               (["--observer-id", " "], "must not be empty"),
                               (["--observer-id", "o" * 65], "must have at most 64 UTF-8 bytes")):
            with self.subTest(extra=extra):
                env = {**os.environ, "DISPLAY": ":99"}
                done = subprocess.run([sys.executable, "-B", str(MAP / "launch_session.py"),
                                       "--client-dir", str(self.directory / "client"), *extra],
                                      capture_output=True, text=True, env=env, timeout=20)
                self.assertEqual(done.returncode, 2, done.stderr)
                self.assertIn(f"--observer-id {message}", done.stderr)


if __name__ == "__main__":
    unittest.main()
