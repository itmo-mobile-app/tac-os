import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "app/map"))
from launch_session import lookup_ip_position, main


class IpPositionTests(unittest.TestCase):
    def setUp(self):
        network_guard = patch("socket.create_connection", side_effect=AssertionError("unexpected network access"))
        network_guard.start()
        self.addCleanup(network_guard.stop)
        transport = patch("urllib.request.urlopen")
        self.urlopen = transport.start()
        self.addCleanup(transport.stop)

    def lookup(self, response):
        self.urlopen.return_value = io.BytesIO(json.dumps(response).encode())
        return lookup_ip_position()

    def test_requests_current_network_and_decodes_geojs_strings(self):
        self.assertEqual(self.lookup({"latitude": "-34.5", "longitude": "0", "accuracy": 35}), (-34.5, 0, 35))
        self.urlopen.assert_called_once()
        args, kwargs = self.urlopen.call_args
        self.assertEqual(getattr(args[0], "full_url", args[0]), "https://ipv4.geojs.io/v1/ip/geo.json")
        self.assertGreater(kwargs["timeout"], 0)

    def test_numeric_bounds_and_unknown_accuracy(self):
        for accuracy in ({}, {"accuracy": None}, {"accuracy": 0}):
            with self.subTest(accuracy=accuracy):
                self.assertEqual(self.lookup({"latitude": 90, "longitude": -180, **accuracy}), (90, -180, None))

    def test_invalid_coordinates_and_response_shapes(self):
        for response in ([], {}, {"latitude": "0"}, {"longitude": "0"},
                         {"latitude": True, "longitude": 0}, {"latitude": 0, "longitude": None},
                         {"latitude": "-90.01", "longitude": 0}, {"latitude": 0, "longitude": 181},
                         {"latitude": "NaN", "longitude": 0}, {"latitude": 0, "longitude": "Infinity"},
                         {"latitude": 10 ** 400, "longitude": 0}):
            with self.subTest(response=response), self.assertRaises(ValueError):
                self.lookup(response)

    def test_malformed_accuracy(self):
        for radius in (False, True, -4, 1.5, "12", 2 ** 31):
            with self.subTest(radius=radius), self.assertRaises(ValueError):
                self.lookup({"latitude": 0, "longitude": 0, "accuracy": radius})

    def test_invalid_and_oversized_bodies(self):
        # Valid JSON followed by excessive padding would pass an unbounded parser.
        for body in (b"not JSON", b"\xff", b'{"latitude":0,"longitude":0}' + b" " * (1 << 20)):
            self.urlopen.return_value = io.BytesIO(body)
            with self.subTest(size=len(body)), self.assertRaises(ValueError):
                lookup_ip_position()

    def test_provider_timeout_or_error(self):
        for error in (TimeoutError(), URLError("network unreachable"),
                      HTTPError("https://ipv4.geojs.io/v1/ip/geo.json", 429, "Too Many Requests", {}, None)):
            self.urlopen.side_effect = error
            with self.subTest(error=type(error).__name__), self.assertRaises(ValueError):
                lookup_ip_position()

    def test_failed_lookup_does_not_select_background(self):
        self.urlopen.side_effect = URLError("network unreachable")
        argv = ["launch_session.py", "--client-dir", ".",
                "--team-color", "red", "--default-background", "--ip-position",
                "--", sys.executable, __file__]
        with patch.object(sys, "argv", argv), patch("launch_session.select_background") as select_background, \
             patch.object(sys, "stderr", new_callable=io.StringIO) as stderr, self.assertRaises(SystemExit) as error:
            main()
        self.assertEqual(error.exception.code, 1)
        self.assertIn("GeoJS", stderr.getvalue())
        select_background.assert_not_called()


if __name__ == "__main__":
    unittest.main()
