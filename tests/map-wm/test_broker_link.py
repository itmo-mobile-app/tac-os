"""Desktop connectivity checks with a controlled clock and no network."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "app/map"))
from broker_link import BrokerLink
from desktop_session import DesktopSession, LocalBackground


class BrokerLinkTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.clock = patch("broker_link.time.monotonic", return_value=100)
        self.now = self.clock.start()
        self.addCleanup(self.clock.stop)
        self.directory = self.root / "local-settings"
        self.link = BrokerLink(self.directory)

    def elapse(self, seconds):
        self.now.return_value += seconds
        return self.link.tick()

    def test_opt_in_and_profile_isolation(self):
        link = self.link
        self.assertEqual(link.fields(), {"brokerStatus": "disabled"})
        self.assertFalse(self.elapse(500))
        self.assertFalse(link.path.exists())
        link.configure(True, " 192.0.2.14 ", " 9000 ")
        self.assertEqual(json.loads(link.path.read_text()),
                         {"host": "192.0.2.14", "port": 9000, "enabled": True})
        restored = BrokerLink(self.directory)
        self.assertEqual(restored.status, "connecting")
        self.assertNotEqual(link.session, restored.session)
        self.assertEqual(BrokerLink(self.root / "other").status, "disabled")
        restored.configure(False)
        reopened = BrokerLink(self.directory)
        self.assertEqual((reopened.host, reopened.port, reopened.status), ("192.0.2.14", 9000, "disabled"))
        self.assertFalse(reopened.tick())

    def test_timing_and_late_replies(self):
        link = self.link
        link.configure(True, "127.0.0.1", "8080")
        token = link.session
        for reply in (b"broker.ok wrong 1", f"broker.ok {token} 2".encode(), b"broken"):
            self.assertFalse(link.receive(reply))
        self.assertEqual(link.status, "connecting")
        first = f"broker.ok {token} 1".encode()
        self.assertTrue(link.receive(first))
        self.assertFalse(self.elapse(4))
        self.assertFalse(link.receive(first))
        self.assertTrue(self.elapse(1))
        self.assertEqual(link.fields()["brokerProbe"], 2)
        self.assertFalse(link.receive(first))
        self.assertFalse(self.elapse(2))
        self.assertTrue(self.elapse(1))
        self.assertEqual(link.fields(), {"brokerStatus": "retrying"})
        self.assertTrue(self.elapse(1))
        self.assertNotEqual(link.session, token)
        self.assertFalse(link.receive(f"broker.lost {token}".encode()))
        self.assertTrue(link.receive(f"broker.ok {link.session} 1".encode()))
        self.assertEqual(link.status, "connected")
        self.assertTrue(link.receive(f"broker.lost {link.session}".encode()))
        self.assertTrue(self.elapse(1), "successful echo must reset the backoff")

    def test_backoff_is_bounded_and_disconnect_stops_retries(self):
        link = self.link
        link.configure(True, "127.0.0.1", "8080")
        for seconds in (1, 2, 4, 8, 8):
            self.assertTrue(link.receive(f"broker.lost {link.session}".encode()))
            self.assertFalse(self.elapse(seconds - 0.5))
            self.assertTrue(self.elapse(0.5))
            self.assertTrue(link.session)
        stale = f"broker.ok {link.session} 1".encode()
        link.configure(False)
        self.assertFalse(link.receive(stale))
        self.assertFalse(self.elapse(500))
        self.assertEqual(link.fields(), {"brokerStatus": "disabled"})

    def test_bad_endpoint_or_failed_write_preserves_previous_connection(self):
        link = self.link
        link.configure(True, "127.0.0.1", "8080")
        saved, state = link.path.read_bytes(), link.fields()
        for host in ("", "host", "0.0.0.0", "224.1.1.1", "255.255.255.255", "127.0.0.1:8080", "::1"):
            with self.subTest(host=host), self.assertRaisesRegex(ValueError, "brokerBadHost"):
                link.configure(True, host, "8080")
        for port in ("", "0", "65536", "123.4", "+443", False, 80.5):
            with self.subTest(port=port), self.assertRaisesRegex(ValueError, "brokerBadPort"):
                link.configure(True, "127.0.0.1", port)
        with patch("broker_link.os.replace", side_effect=PermissionError), self.assertRaises(PermissionError):
            link.configure(True, "127.0.0.2", "5555")
        self.assertEqual(link.fields(), state)
        self.assertEqual(link.path.read_bytes(), saved)

    def test_disconnect_takes_effect_even_if_profile_is_read_only(self):
        desktop = DesktopSession(LocalBackground(self.root), {"status": "background"})
        desktop.receive(b"settings")
        desktop.handle({"action": "broker.connect", "host": "127.0.0.1", "port": "8080"})
        with patch("broker_link.os.replace", side_effect=PermissionError):
            desktop.handle({"action": "broker.disconnect"})
        self.assertTrue(desktop.panel.failed)
        self.assertEqual(desktop.panel.broker_status, "disabled")
        self.assertNotIn("brokerSession", json.loads(desktop.pending))
        self.assertFalse(desktop.broker.tick())
        self.assertEqual(BrokerLink(self.directory).status, "connecting")

    def test_non_regular_profile_is_rejected_without_blocking(self):
        self.directory.mkdir()
        os.mkfifo(self.link.path)
        self.assertTrue(BrokerLink(self.directory).invalid_profile)

    def test_damaged_preferences_never_connect_or_overwrite_user_data(self):
        self.directory.mkdir()
        for data in (b"{", b'{"host":"127.0.0.1","port":8080,"enabled":"false"}',
                     b'{"host":"127.0.0.1","port":-1,"enabled":true}', b" " * 2048):
            self.link.path.write_bytes(data)
            link = BrokerLink(self.directory)
            self.assertTrue(link.invalid_profile)
            self.assertEqual(link.status, "disabled")
            self.assertEqual(link.path.read_bytes(), data)

    def test_live_fix_and_address_changes_are_independent(self):
        position = {"status": "fix", "latitude": 10.123, "longitude": 20.456, "accuracyM": 3}
        desktop = DesktopSession(LocalBackground(self.root), position)
        desktop.receive(b"settings")
        desktop.handle({"action": "broker.connect", "host": "127.0.0.1", "port": "8080"})
        old = desktop.broker.session
        desktop.handle({"action": "broker.connect", "host": "127.0.0.2", "port": "9000"})
        desktop.receive(f"broker.ok {old} 1".encode())
        self.assertEqual(desktop.panel.broker_status, "connecting")
        desktop.receive(f"broker.ok {desktop.broker.session} 1".encode())
        self.assertEqual(desktop.panel.broker_status, "connected")
        desktop.handle({"action": "close"})
        view = json.loads(desktop.pending)
        self.assertTrue(position.items() <= view.items())
        self.assertEqual(json.loads(desktop.broker.path.read_bytes()),
                         {"host": "127.0.0.2", "port": 9000, "enabled": True})


if __name__ == "__main__":
    unittest.main()
