"""Verify the opt-in background that follows the live phone fix (#192), without network access."""

import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "app/map"))
import auto_background
from auto_background import CROP, REQUEST, AutoBackground, download, plan, zoom_for
from desktop_session import DesktopSession, LocalBackground

# The 180x120 m background used in the first camera check (#192), zoom 18 at 59.96 N.
FIELD = {"latMin": 59.95622, "latMax": 59.95729, "lonMin": 30.30724, "lonMax": 30.31046}


def png(size=REQUEST, corner=(10, 20, 30, 255)):
    image = Image.new("RGBA", size, (200, 200, 200, 255))
    image.putpixel((CROP[0], CROP[1]), corner)
    data = io.BytesIO()
    image.save(data, format="PNG")
    return data.getvalue()


class GeometryTests(unittest.TestCase):
    def test_zoom_keeps_the_background_scale(self):
        self.assertEqual(zoom_for(FIELD), 18)
        wider = dict(FIELD, lonMax=FIELD["lonMin"] + 2 * (FIELD["lonMax"] - FIELD["lonMin"]))
        self.assertEqual(zoom_for(wider), 17)
        self.assertEqual(zoom_for({"latMin": -80, "latMax": 80, "lonMin": -180, "lonMax": 180}), 1)
        self.assertEqual(zoom_for(dict(FIELD, lonMax=FIELD["lonMin"] + 1e-9)), 21)

    def test_crop_is_centered_on_the_phone(self):
        for latitude, longitude, zoom in ((60.0178, 30.2361, 18), (-33.86, 151.21, 15), (0.0, 0.0, 3)):
            with self.subTest(latitude=latitude, zoom=zoom):
                (req_lat, req_lon), bounds = plan(latitude, longitude, zoom)
                x = auto_background._x
                y = auto_background._y
                self.assertAlmostEqual(x(longitude, zoom) - x(bounds["lonMin"], zoom), 300, places=6)
                self.assertAlmostEqual(y(latitude, zoom) - y(bounds["latMax"], zoom), 200, places=6)
                self.assertAlmostEqual(y(bounds["latMin"], zoom) - y(bounds["latMax"], zoom), 400, places=6)
                # The request center lies 25 pixels north-west of the phone; the crop keeps the logo.
                self.assertAlmostEqual(y(latitude, zoom) - y(req_lat, zoom), 25, places=6)
                self.assertAlmostEqual(x(longitude, zoom) - x(req_lon, zoom), 25, places=6)
                self.assertTrue(bounds["latMin"] < latitude < bounds["latMax"])

    def test_same_span_as_the_background(self):
        (_, _), bounds = plan(59.956707, 30.308314, 18)
        self.assertAlmostEqual(bounds["lonMax"] - bounds["lonMin"], FIELD["lonMax"] - FIELD["lonMin"], delta=2e-5)
        self.assertAlmostEqual(bounds["latMax"] - bounds["latMin"], FIELD["latMax"] - FIELD["latMin"], delta=2e-5)

    def test_rejects_points_without_a_plain_rectangle(self):
        for latitude, longitude in ((89.9, 0), (0, 179.9999), (0, -179.9999)):
            with self.subTest(latitude=latitude, longitude=longitude), self.assertRaises(ValueError):
                plan(latitude, longitude, 18)


class DownloadTests(unittest.TestCase):
    def setUp(self):
        guard = patch("socket.create_connection", side_effect=AssertionError("unexpected network access"))
        guard.start()
        self.addCleanup(guard.stop)
        transport = patch("urllib.request.urlopen")
        self.urlopen = transport.start()
        self.addCleanup(transport.stop)

    def test_requests_the_static_map_and_keeps_the_logo_corner(self):
        self.urlopen.return_value = io.BytesIO(png())
        data, bounds = download(60.0178, 30.2361, 18)
        url = urlsplit(self.urlopen.call_args.args[0])
        self.assertEqual(f"{url.scheme}://{url.netloc}{url.path}", "https://static-maps.yandex.ru/1.x/")
        query = parse_qs(url.query)
        self.assertEqual((query["z"], query["l"], query["size"]), (["18"], ["map"], ["650,450"]))
        lon, lat = map(float, query["ll"][0].split(","))
        expected_lat, expected_lon = plan(60.0178, 30.2361, 18)[0]
        self.assertAlmostEqual(lat, expected_lat, places=8)
        self.assertAlmostEqual(lon, expected_lon, places=8)
        self.assertGreater(self.urlopen.call_args.kwargs["timeout"], 0)
        self.assertEqual(bounds, plan(60.0178, 30.2361, 18)[1])
        with Image.open(io.BytesIO(data)) as image:
            self.assertEqual((image.format, image.size), ("PNG", (600, 400)))
            self.assertEqual(image.getpixel((0, 0)), (10, 20, 30, 255))

    def test_provider_failures(self):
        failures = [HTTPError(auto_background.URL, 403, "Forbidden", {}, None), URLError("offline"), TimeoutError()]
        for error in failures:
            self.urlopen.side_effect = error
            with self.subTest(error=type(error).__name__), self.assertRaises(ValueError):
                download(60.0, 30.0, 18)
        self.urlopen.side_effect = None
        for body in (b"not an image", png(size=(600, 450)), b"\x89PNG" + b"\0" * (2 << 20)):
            self.urlopen.return_value = io.BytesIO(body)
            with self.subTest(size=len(body)), self.assertRaises(ValueError):
                download(60.0, 30.0, 18)


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class AutoBackgroundTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.clock = Clock()
        self.calls = []
        self.reply = None

    def fetch(self, latitude, longitude, zoom):
        self.calls.append((latitude, longitude, zoom))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    def auto(self):
        return AutoBackground(self.root / "local-settings", fetch=self.fetch, clock=self.clock)

    def finish(self, auto):
        auto.thread.join(timeout=5)
        return auto.take()

    def test_downloads_only_for_a_live_fix_outside_the_background(self):
        auto = self.auto()
        inside = {"status": "fix", "latitude": 59.9567, "longitude": 30.3088, "accuracyM": 5}
        for position in (inside, {"status": "waiting"}, {"status": "background"},
                         {"status": "manual", "latitude": 60.0, "longitude": 30.0}):
            self.assertFalse(auto.check(FIELD, position), position)
        self.assertEqual(self.calls, [])
        self.reply = (png(), {"latMin": 1.0, "latMax": 2.0, "lonMin": 3.0, "lonMax": 4.0})
        self.assertTrue(auto.check(FIELD, dict(inside, latitude=60.0178, longitude=30.2361)))
        selection = self.finish(auto)
        self.assertEqual(self.calls, [(60.0178, 30.2361, 18)])
        self.assertEqual(selection, {"file": str(self.root / "local-settings/auto-background.png"),
                                     "latMin": 1.0, "latMax": 2.0, "lonMin": 3.0, "lonMax": 4.0})
        self.assertEqual(Path(selection["file"]).read_bytes(), png())

    def test_waits_a_minute_after_a_failure(self):
        auto = self.auto()
        outside = {"status": "fix", "latitude": 60.0178, "longitude": 30.2361, "accuracyM": 5}
        self.reply = ValueError("offline")
        with patch("sys.stderr", new_callable=io.StringIO) as stderr:
            self.assertTrue(auto.check(FIELD, outside))
            self.assertIsNone(self.finish(auto))
        self.assertIn("offline", stderr.getvalue())
        self.clock.now = 59
        self.assertFalse(auto.check(FIELD, outside))
        self.clock.now = 60
        self.reply = (png(), FIELD)
        self.assertTrue(auto.check(FIELD, outside))
        self.assertIsNotNone(self.finish(auto))
        self.assertEqual(len(self.calls), 2)


class SessionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        original = self.root / "field.png"
        Image.new("RGB", (600, 400), "orange").save(original)
        self.profile = self.root / "profile"
        self.background = LocalBackground(self.profile, {"file": str(original), **FIELD})

    def test_moves_and_saves_the_background_then_keeps_one_automatic_copy(self):
        replies = iter([(png(corner=(1, 2, 3, 255)), {"latMin": 60.017, "latMax": 60.019,
                                                       "lonMin": 30.233, "lonMax": 30.239}),
                        (png(corner=(4, 5, 6, 255)), {"latMin": 60.020, "latMax": 60.022,
                                                       "lonMin": 30.233, "lonMax": 30.239})])
        auto = AutoBackground(self.background.directory, fetch=lambda *point: next(replies))
        session = DesktopSession(self.background, {"status": "fix", "latitude": 60.0178,
                                                   "longitude": 30.2361, "accuracyM": 21}, auto=auto)
        manual = self.background.view["image"]
        with patch("sys.stderr", new_callable=io.StringIO):
            session.follow_phone()
            auto.thread.join(timeout=5)
            session.follow_phone()
        view = json.loads(session.pending)
        self.assertEqual((view["latMin"], view["lonMax"], view["latitude"]), (60.017, 30.239, 60.0178))
        saved = json.loads((self.background.directory / "settings.json").read_text())
        self.assertEqual((saved["file"], saved["latMin"]), (str(auto.source), 60.017))
        first = self.background.view["image"]
        self.assertTrue(Path(manual).is_file(), "the manually selected image stays in the profile")

        session.position = dict(session.position, latitude=60.021)
        with patch("sys.stderr", new_callable=io.StringIO):
            session.follow_phone()
            auto.thread.join(timeout=5)
            session.follow_phone()
        self.assertEqual(self.background.view["latMin"], 60.020)
        self.assertFalse(Path(first).exists(), "an older automatic map is removed")
        self.assertTrue(Path(manual).is_file())
        self.assertEqual(LocalBackground(self.profile).view, self.background.view)

    def test_waits_while_the_settings_panel_is_open(self):
        auto = AutoBackground(self.background.directory, fetch=lambda *point: self.fail("unexpected download"))
        session = DesktopSession(self.background, {"status": "fix", "latitude": 60.0178,
                                                   "longitude": 30.2361, "accuracyM": 21}, auto=auto)
        session.panel = object()
        session.follow_phone()
        self.assertIsNone(auto.thread)


if __name__ == "__main__":
    unittest.main()
