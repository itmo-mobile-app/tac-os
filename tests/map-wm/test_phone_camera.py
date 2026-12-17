"""Verify ownership and cleanup of the local USB camera bridge without a phone."""

from contextlib import ExitStack
import os
from pathlib import Path
import queue
import signal
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "app/map"))
from desktop_session import DesktopSession, LocalBackground
from phone_camera import PhoneCamera, full_frame, identify_usb_camera, start_usb_bridge


class PhoneCameraTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.arguments = self.directory / "bridge-arguments"
        self.serial = self.directory / "usb-serial"
        self.serial.write_text("S23")
        self.pids = self.directory / "pids"
        self.env = {**os.environ, "BRIDGE_ARGS": str(self.arguments), "PATH": f"{self.directory}:{os.environ['PATH']}",
                    "PHONE_ID": str(self.serial), "PIDS": str(self.pids)}
        self.executable("adb", 'test "$*" = "-d get-serialno" || exit 1\ncat "$PHONE_ID"')
        self.executable("scrcpy", """
echo "bridge $$" >> "$PIDS"
printf "%s\\n" "$@" > "$BRIDGE_ARGS"
exec sleep 30""")
        self.executable("gst-launch-1.0", """
echo "video $$" >> "$PIDS"
dd if=/dev/zero bs=2764800 count=1 2>/dev/null
exec sleep 30""")
        self.executable("v4l2-ctl", """
case "$3" in
    --info) printf '    Driver name : v4l2 loopback\\n    Capabilities : 0\\n      Video Capture\\n      Video Output\\n    Device Caps : 0\\n      Video %s\\n' "${DEVICE_CAP:-Output}" ;;
    --get-fmt-video) test -s "$BRIDGE_ARGS" ;;
    *) exit 1 ;;
esac""")

    def executable(self, name, body):
        executable = self.directory / name
        executable.write_text("#!/bin/sh\n" + body + "\n")
        executable.chmod(0o700)

    def test_selects_usb_camera_and_stops_its_own_bridge(self):
        with patch("phone_camera.USB_SINK", "/dev/null"), patch("phone_camera.usb_tools", return_value=self.env):
            with ExitStack() as stack:
                stop = threading.Event()
                env, serial = identify_usb_camera(stop)
                proc = start_usb_bridge(stack, stop, env, serial)
                self.assertEqual(serial, "S23")
                self.assertIsNone(proc.poll())
                args = self.arguments.read_text().splitlines()
                self.assertEqual(args[:2], ["-s", "S23"])
                for flag in ("--video-source=camera", "--camera-facing=back", "--no-audio",
                             "--no-control", "--no-window", "--v4l2-sink=/dev/null"):
                    self.assertIn(flag, args)
            self.assertIsNotNone(proc.poll())

    def test_missing_loopback_names_the_fix(self):
        with patch("phone_camera.USB_SINK", str(self.directory / "video42")):
            with self.assertRaisesRegex(ValueError, "missing USB camera loopback .*setup-ubuntu client"):
                identify_usb_camera(threading.Event())

    def test_busy_node_is_left_alone(self):
        self.env["DEVICE_CAP"] = "Capture"
        with patch("phone_camera.USB_SINK", "/dev/null"), patch("phone_camera.usb_tools", return_value=self.env):
            with self.assertRaisesRegex(ValueError, "idle loopback"):
                identify_usb_camera(threading.Event())
        self.assertFalse(self.arguments.exists())

    def fake_usb(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(os.environ, self.env))
        stack.enter_context(patch("phone_camera.usb_tools", return_value=self.env))
        stack.enter_context(patch("phone_camera.USB_SINK", "/dev/video987654321"))
        stack.enter_context(patch.object(Path, "is_char_device", return_value=True))

    def bridge_pids(self):
        return [int(line.split()[1]) for line in self.pids.read_text().splitlines() if line.startswith("bridge ")]

    def assert_reaped(self):
        for line in self.pids.read_text().splitlines():
            self.assertFalse(Path("/proc", line.split()[1]).exists(), line)

    def test_disconnect_and_recover_only_the_original_phone(self):
        self.fake_usb()
        states = queue.Queue()
        image = self.directory / "preview.png"
        camera = PhoneCamera(None, image, states.put)
        camera.start()
        self.addCleanup(camera.close)
        self.assertEqual(states.get(timeout=3), "live")
        self.serial.write_text("ANOTHER")
        os.kill(self.bridge_pids()[0], signal.SIGTERM)
        self.assertEqual(states.get(timeout=3), "error")
        self.assert_reaped()
        with Image.open(image) as saved:
            self.assertEqual(saved.size, (1, 1))
        self.assertEqual(states.get(timeout=3), "error")
        self.assertEqual(len(self.bridge_pids()), 1)
        self.serial.write_text("S23")
        self.assertEqual(states.get(timeout=4), "live")
        self.assertEqual(len(self.bridge_pids()), 2)
        self.assertEqual(camera.retry_delay, 1)
        with Image.open(image) as saved:
            self.assertEqual(saved.size, (640, 360))
        # The Analyzer gets the full 1280x720 frame as a JPEG (#198).
        with Image.open(full_frame(image)) as frame:
            self.assertEqual((frame.format, frame.size), ("JPEG", (1280, 720)))
        camera.close()
        self.assertFalse(full_frame(image).exists(), "a stopped camera left its full frame")
        self.assertFalse(camera.thread.is_alive())
        self.assert_reaped()

    def test_bridge_failure_after_identification_retries_before_the_first_frame(self):
        self.fake_usb()
        self.executable("scrcpy", """
echo "bridge $$" >> "$PIDS"
if [ ! -e "$BRIDGE_ARGS" ]; then
    touch "$BRIDGE_ARGS"
    exit 1
fi
printf "%s\\n" "$@" > "$BRIDGE_ARGS"
exec sleep 30""")
        states = queue.Queue()
        camera = PhoneCamera(None, self.directory / "preview.png", states.put)
        camera.start()
        self.addCleanup(camera.close)
        self.assertEqual(states.get(timeout=3), "error")
        self.assertEqual(camera.serial, "S23")
        self.assertEqual(states.get(timeout=3), "live")
        self.assertEqual(self.arguments.read_text().splitlines()[:2], ["-s", "S23"])
        self.assertEqual(len(self.bridge_pids()), 2)
        camera.close()
        self.assert_reaped()

    def desktop_after_disconnect(self):
        self.fake_usb()
        desktop = DesktopSession(LocalBackground(self.directory), {"status": "background"})
        desktop.camera_image = self.directory / "camera.png"
        desktop.receive(b"camera.start")
        self.addCleanup(desktop.stop_camera)
        camera = desktop.camera

        def wait_status(expected):
            deadline = time.monotonic() + 3
            while not desktop.camera_updates and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(desktop.camera_updates)
            desktop.camera_status = desktop.camera_updates.pop()
            self.assertEqual(desktop.camera_status, expected)

        wait_status("live")
        camera.retry_delay = 8
        os.kill(self.bridge_pids()[0], signal.SIGTERM)
        wait_status("error")
        return desktop, wait_status

    def test_settings_cancel_a_pending_retry_and_reopening_the_map_stays_off(self):
        desktop, _ = self.desktop_after_disconnect()
        camera = desktop.camera
        desktop.receive(b"settings")
        self.assertFalse(camera.thread.is_alive())
        self.assert_reaped()
        desktop.handle({"action": "close"})
        self.assertIsNone(desktop.camera)
        self.assertEqual(desktop.camera_status, "off")
        self.assertFalse(desktop.camera_updates)
        self.assertEqual(len(self.bridge_pids()), 1)

    def test_manual_retry_replaces_waiting_worker_and_stop_releases_the_camera(self):
        desktop, wait_status = self.desktop_after_disconnect()
        waiting = desktop.camera
        desktop.receive(b"camera.start")
        self.assertFalse(waiting.thread.is_alive())
        wait_status("live")
        self.assertEqual(len(self.bridge_pids()), 2)
        active = desktop.camera
        desktop.receive(b"camera.stop")
        self.assertFalse(active.thread.is_alive())
        self.assertEqual(desktop.camera_status, "off")
        self.assert_reaped()

    def test_manual_retry_keeps_phone_until_an_explicit_stop(self):
        desktop, wait_status = self.desktop_after_disconnect()
        self.arguments.unlink()
        self.serial.write_text("ANOTHER")
        desktop.receive(b"camera.start")
        wait_status("error")
        self.assertEqual(desktop.camera.serial, "S23")
        self.assertEqual(len(self.bridge_pids()), 1)
        desktop.receive(b"camera.stop")
        desktop.receive(b"camera.start")
        wait_status("live")
        self.assertEqual(desktop.camera.serial, "ANOTHER")
        self.assertEqual(self.arguments.read_text().splitlines()[:2], ["-s", "ANOTHER"])
        desktop.stop_camera()
        self.assert_reaped()

    def test_no_automatic_capture_without_an_identified_phone(self):
        self.fake_usb()
        self.serial.write_text("unknown")
        states = []
        camera = PhoneCamera(None, self.directory / "camera.png", states.append)
        camera.start()
        self.addCleanup(camera.close)
        camera.thread.join(timeout=3)
        self.assertFalse(camera.thread.is_alive())
        self.assertEqual(states, ["error"])
        self.assertFalse(self.arguments.exists())

    def test_stop_during_usb_check_cannot_launch_a_bridge(self):
        self.fake_usb()
        self.executable("adb", 'echo "adb $$" >> "$PIDS"\nexec sleep 30')
        states = []
        camera = PhoneCamera(None, self.directory / "camera.png", states.append)
        camera.start()
        self.addCleanup(camera.close)
        deadline = time.monotonic() + 3
        while not self.pids.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(self.pids.exists())
        camera.close()
        self.assertFalse(camera.thread.is_alive())
        self.assert_reaped()
        self.assertFalse(self.arguments.exists())
        self.assertFalse(states)

    def test_test_pattern_never_restarts_automatically(self):
        states = []
        camera = PhoneCamera("test-pattern", self.directory / "camera.png", states.append)
        with patch("phone_camera.capture_process", side_effect=ValueError("test stream stopped")) as launch:
            camera.capture()
        self.assertEqual(launch.call_count, 1)
        self.assertEqual(states, ["error"])

    def test_ending_stream_blanks_previous_frame_before_retry(self):
        image = self.directory / "preview.png"
        Image.new("RGB", (640, 360), "red").save(image)
        Image.new("RGB", (1280, 720), "red").save(full_frame(image), format="JPEG")
        states = []
        camera = PhoneCamera("/dev/null", image, states.append)
        camera.capture()
        self.assertEqual(states, ["error"])
        with Image.open(image) as saved:
            self.assertEqual(saved.size, (1, 1))
            self.assertEqual(saved.getpixel((0, 0)), (0, 0, 0))
        self.assertFalse(full_frame(image).exists(), "the old full frame survived the stream's end")


if __name__ == "__main__":
    unittest.main()
