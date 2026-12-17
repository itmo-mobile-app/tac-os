"""Verify phone position handoff with a fake ADB bridge and real loopback HTTP."""

from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
from pathlib import Path
from subprocess import CompletedProcess
import sys
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "app/map"))
import phone_position


class PhonePositionTests(unittest.TestCase):
    def read_reply(self, payload, check_page=False, expected_status=204):
        calls = []
        guest_port = None
        phone_addr = "127.0.0.1:41000"
        requests = []

        def browser(url):
            location = urlsplit(url)
            self.assertEqual((location.scheme, location.netloc), ("http", phone_addr))

            def request(method, body=None, origin=None):
                headers = {"Host": phone_addr}
                if body is not None:
                    headers.update({"Content-Type": "application/json", "Origin": origin})
                conn = HTTPConnection("127.0.0.1", guest_port, timeout=3)
                try:
                    conn.request(method, location.path, body, headers)
                    response = conn.getresponse()
                    return response.status, response.read()
                finally:
                    conn.close()

            if check_page:
                conn = HTTPConnection("127.0.0.1", guest_port, timeout=3)
                try:
                    conn.request("GET", "/", headers={"Host": phone_addr, "Sec-Fetch-Mode": "navigate",
                                                      "Sec-Fetch-Site": "none"})
                    redirect = conn.getresponse()
                    self.assertEqual((redirect.status, redirect.getheader("Location")), (302, location.path))
                finally:
                    conn.close()
                status, page = request("GET")
                self.assertEqual(status, 200)
                self.assertIn(b"getCurrentPosition", page)
                status, _ = request("POST", json.dumps(payload), "http://other.invalid")
                self.assertEqual(status, 403)
            status, _ = request("POST", json.dumps(payload), "http://" + phone_addr)
            self.assertEqual(status, expected_status)

        def adb(*args, serial=None):
            nonlocal guest_port
            calls.append(args)
            if args == ("get-serialno",):
                self.assertIsNone(serial)
                return "phone-A"
            self.assertEqual(serial, "phone-A")
            if args[:2] == ("reverse", "tcp:0"):
                guest_port = int(args[2].removeprefix("tcp:"))
                return "41000"
            if args == ("reverse", "--list"):
                return f"UsbFfs tcp:41000 tcp:{guest_port}"
            if args[0] == "shell":
                requests.append(pool.submit(browser, args[-1]))
                return ""
            self.assertEqual(args, ("reverse", "--remove", "tcp:41000"))
            return ""

        with ThreadPoolExecutor(max_workers=1) as pool, patch.object(phone_position, "_adb", side_effect=adb):
            try:
                return phone_position.read_phone_position()
            finally:
                if requests:
                    requests[0].result(timeout=4)
                    self.assertEqual(calls[-1], ("reverse", "--remove", "tcp:41000"))

    def test_share_once_on_local_page_and_round_accuracy_up(self):
        result = self.read_reply({"latitude": 1.5, "longitude": -4.5, "accuracy": 7.25}, check_page=True)
        self.assertEqual(result, (1.5, -4.5, 8))

    def test_permission_denied_releases_usb_mapping(self):
        with self.assertRaisesRegex(ValueError, "Allow location"):
            self.read_reply({"error": "denied"})

    def test_invalid_fix_releases_usb_mapping(self):
        with self.assertRaisesRegex(ValueError, "invalid phone position"):
            self.read_reply({"latitude": 92, "longitude": 0, "accuracy": 5}, expected_status=400)

    def test_fields_are_finite_and_in_range(self):
        for field, value in (("latitude", True), ("longitude", 181), ("latitude", float("nan")),
                             ("accuracy", -1), ("accuracy", float("inf")), ("accuracy", 2**31)):
            sample = {"latitude": 0, "longitude": 0, "accuracy": 1, field: value}
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                phone_position._decode_position(sample)

    def test_browser_launch_failure_releases_usb_mapping(self):
        def run(command, **kwargs):
            if command == ["adb", "-d", "get-serialno"]:
                return CompletedProcess([], 0, "phone-A\n", "")
            self.assertEqual(command[:3], ["adb", "-s", "phone-A"])
            if command[3:5] == ["reverse", "tcp:0"]:
                self.guest = command[5]
                result = "41000\n"
            elif command[3] == "shell":
                result = "Error: no matching activity"
            elif command[3:] == ["reverse", "--list"]:
                result = f"UsbFfs tcp:41000 {self.guest}"
            else:
                result = ""
            return CompletedProcess(command, 0, result, "")

        with patch("subprocess.run", side_effect=run) as adb:
            with self.assertRaisesRegex(ValueError, "open the location page"):
                phone_position.read_phone_position()
        self.assertEqual(adb.call_args.args[0], ["adb", "-s", "phone-A", "reverse", "--remove", "tcp:41000"])


class LivePhonePositionTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.state = phone_position._LiveState(self.events.append)

    def fix(self, sequence, timestamp, age=0, **extra):
        self.state.accept({"status": "fix", "sequence": sequence, "timestamp": timestamp, "ageMs": age,
                           "latitude": 10.5, "longitude": 20, "accuracy": 4.1, **extra})

    def test_heading_changes_and_expiry_do_not_refresh_gps(self):
        with patch("phone_position.time.monotonic", return_value=100) as clock:
            self.fix(1, 1000, 22000, headingDeg=0, headingAgeMs=1000)
            self.assertEqual(self.events[-1]["headingDeg"], 0)
            clock.return_value = 102
            self.state.accept({"status": "heartbeat", "sequence": 2, "headingDeg": 359, "headingAgeMs": 3000})
            self.assertEqual(self.events[-1]["headingDeg"], 359)
            self.assertEqual(self.events[-2]["headingDeg"], 0)
            clock.return_value = 104
            self.state.expire()
            self.assertEqual(self.events[-1], {"status": "fix", "latitude": 10.5, "longitude": 20, "accuracyM": 5})
            clock.return_value = 107
            self.state.accept({"status": "heartbeat", "sequence": 3, "headingDeg": 45, "headingAgeMs": 10})
            self.assertEqual(self.events[-1]["headingDeg"], 45)
            clock.return_value = 108
            self.state.expire()
            self.assertEqual(self.events[-1], {"status": "stale"})
            self.state.accept({"status": "heartbeat", "sequence": 4, "headingDeg": 90, "headingAgeMs": 0})
            self.assertEqual(self.events[-1], {"status": "stale"})

    def test_bad_heading_does_not_discard_gps_and_stop_clears_the_compass(self):
        for i, (value, age) in enumerate([(True, 0), (90.2, 0), (-1, 0), (360, 0), (90, 5000), (90, -1), (10, None)]):
            self.fix(i, i, headingDeg=value, headingAgeMs=age)
            self.assertEqual(self.events[-1]["status"], "fix")
            self.assertNotIn("headingDeg", self.events[-1])
        self.fix(10, 10, headingDeg=90, headingAgeMs=0)
        self.state.accept({"status": "heartbeat", "sequence": 11})
        self.assertNotIn("headingDeg", self.events[-1])
        self.state.accept({"status": "stopped", "sequence": 12})
        self.state.accept({"status": "heartbeat", "sequence": 13, "headingDeg": 90, "headingAgeMs": 0})
        self.assertEqual(self.events[-1], {"status": "stopped"})

    def test_stale_fix_expires_even_with_heartbeats(self):
        with patch("phone_position.time.monotonic", return_value=100) as clock:
            self.fix(1, 1000, age=26000)
            self.assertEqual(self.events[-1], {"status": "fix", "latitude": 10.5, "longitude": 20, "accuracyM": 5})
            clock.return_value = 103
            self.state.accept({"status": "heartbeat", "sequence": 2})
            self.state.expire()
            self.assertEqual(self.state.status, "fix")
            clock.return_value = 105
            self.state.expire()
            self.assertEqual(self.events[-1], {"status": "stale"})
            self.fix(3, 1000)  # A cached repeat must not restore an expired dot.
            self.assertEqual(self.events[-1], {"status": "stale"})
            self.fix(4, 1010)
            self.assertEqual(self.state.status, "fix")

    def test_disconnect_without_a_stop_and_stop_racing_an_old_fix(self):
        with patch("phone_position.time.monotonic", return_value=100) as clock:
            self.fix(5, 100, age=0)
            clock.return_value = 111
            self.state.expire()
            self.assertEqual(self.events[-1], {"status": "stale"})
        self.state.accept({"status": "stopped", "sequence": 7})
        self.fix(6, 120)
        self.assertEqual(self.events[-1], {"status": "stopped"})
        self.fix(8, 130, age=40000)
        self.assertEqual(self.events[-1], {"status": "stale"})

    def test_rejects_invalid_sensors_and_never_publishes_heartbeat_as_fix(self):
        for body in ({"status": "fix", "sequence": 1}, {"status": "heartbeat"},
                     {"status": "fix", "sequence": 2, "timestamp": 40, "ageMs": -1,
                      "latitude": 0, "longitude": 0, "accuracy": 1}):
            with self.assertRaises(ValueError):
                self.state.accept(body)
        self.state.accept({"status": "heartbeat", "sequence": 3})
        self.assertEqual(self.events, [{"status": "waiting"}])
        self.state.accept({"status": "denied", "sequence": 4})
        self.assertEqual(self.events[-1], {"status": "denied"})

    def test_live_usb_session_accepts_multiple_updates_and_closes(self):
        guest_port = None
        page = None
        def adb(*args, serial=None):
            nonlocal guest_port, page
            if args == ("get-serialno",):
                return "phone-A"
            self.assertEqual(serial, "phone-A")
            if args[:2] == ("reverse", "tcp:0"):
                guest_port = int(args[2].removeprefix("tcp:"))
                return "42000"
            if args[0] == "shell":
                page = urlsplit(args[-1])
            if args == ("reverse", "--list"):
                return f"UsbFfs tcp:42000 tcp:{guest_port}"
            return ""

        with patch.object(phone_position, "_adb", side_effect=adb) as bridge:
            events = []
            with phone_position.live_phone_positions(events.append):
                self.assertEqual(events, [{"status": "waiting"}])
                for sequence, status in enumerate(("fix", "fix", "stopped")):
                    conn = HTTPConnection("127.0.0.1", guest_port, timeout=3)
                    try:
                        body = {"sequence": sequence, "status": status, "latitude": 3 + sequence,
                                "longitude": 20, "accuracy": 2.3, "timestamp": 120 + sequence, "ageMs": 0}
                        conn.request("POST", page.path, json.dumps(body), {"Host": page.netloc,
                                     "Origin": "http://" + page.netloc, "Content-Type": "application/json"})
                        self.assertEqual(conn.getresponse().status, 204)
                    finally:
                        conn.close()
                self.assertEqual(events[1]["latitude"], 3)
                self.assertEqual(events[2]["latitude"], 4)
                self.assertEqual(events[3], {"status": "stopped"})
            self.assertEqual(bridge.call_args.args, ("reverse", "--remove", "tcp:42000"))

    def test_replug_restores_original_route_without_reopening_page(self):
        restored = threading.Event()
        checks = 0
        opened = []
        calls = []
        guest = None

        def adb(*args, serial=None):
            nonlocal guest, checks
            calls.append((serial, args))
            if args == ("get-serialno",):
                return "phone-A"
            self.assertEqual(serial, "phone-A")
            if args[:2] == ("reverse", "tcp:0"):
                guest = args[2]
                return "42000"
            if args[0] == "shell":
                opened.append(urlsplit(args[-1]))
            elif args == ("reverse", "--list"):
                checks += 1
                if checks == 1:
                    raise ValueError("Original device unplugged")
                if checks == 2:
                    return "UsbFfs tcp:42000 tcp:12345"
                if not restored.is_set():
                    return "UsbFfs tcp:41999 tcp:12345"
                return f"UsbFfs tcp:42000 {guest}"
            elif args == ("reverse", "--no-rebind", "tcp:42000", guest):
                self.assertGreaterEqual(checks, 3)
                restored.set()
            else:
                self.assertEqual(args, ("reverse", "--remove", "tcp:42000"))
            return ""

        with patch.object(phone_position, "_adb", side_effect=adb), patch.object(phone_position, "USB_RETRY_SECONDS", 0.02):
            updates = []
            with phone_position.live_phone_positions(updates.append):
                self.assertTrue(restored.wait(2), "USB route was not restored")
                self.assertEqual(len(opened), 1)
                self.assertEqual(opened[0].netloc, "127.0.0.1:42000")
                conn = HTTPConnection("127.0.0.1", int(guest.removeprefix("tcp:")), timeout=2)
                try:
                    conn.request("POST", opened[0].path, json.dumps({
                        "sequence": 1, "status": "fix", "latitude": 3, "longitude": 4,
                        "accuracy": 5, "ageMs": 0, "timestamp": 120,
                    }), {"Host": opened[0].netloc, "Origin": "http://" + opened[0].netloc,
                         "Content-Type": "application/json"})
                    self.assertEqual(conn.getresponse().status, 204)
                    self.assertEqual(updates[-1]["status"], "fix")
                finally:
                    conn.close()
        self.assertEqual(calls.count((None, ("get-serialno",))), 1)
        self.assertEqual(calls[-1], ("phone-A", ("reverse", "--remove", "tcp:42000")))

    def test_does_not_remove_or_overwrite_another_sessions_route(self):
        with patch.object(phone_position, "_adb", side_effect=[
                "phone-A", "42000", "UsbFfs tcp:42000 tcp:55555", "UsbFfs tcp:42000 tcp:55555"]) as adb:
            tunnel = phone_position._UsbTunnel(33333)
            with self.assertRaisesRegex(ValueError, "in use"):
                tunnel.restore()
            tunnel.close()
        self.assertEqual([call.args for call in adb.call_args_list], [
            ("get-serialno",), ("reverse", "tcp:0", "tcp:33333"), ("reverse", "--list"), ("reverse", "--list")])


if __name__ == "__main__":
    unittest.main()
