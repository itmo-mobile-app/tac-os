"""Deterministic Static API geometry and desktop scheduling checks; no network."""
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "app/map"))
from auto_background import (AutoBackground, BackgroundError, MapPlan, NOTICE_HEIGHT, OUTPUT,
                             RADIUS, SIZE, contains, fetch_map, ground_span, make_plan,
                             prepare_map, project, unproject)
from desktop_session import DesktopSession, LocalBackground


BOUNDS = dict(latMin=59.949, latMax=59.951, lonMin=30.308, lonMax=30.314)
FIX = dict(status="fix", latitude=60.02, longitude=30.32, accuracyM=5)


def response_image():
    image = Image.new("RGB", SIZE, (80, 120, 200))
    image.paste((12, 220, 34), (0, SIZE[1] - NOTICE_HEIGHT, SIZE[0], SIZE[1]))
    output = io.BytesIO()
    image.save(output, "PNG")
    return output.getvalue()


class GeometryTests(unittest.TestCase):
    def test_epsg3395_known_values_and_roundtrip(self):
        x, y = project(60, 30)
        self.assertAlmostEqual(x, 3339584.723798207, places=5)
        self.assertAlmostEqual(y, 8362698.548500747, places=5)
        # Spherical EPSG:3857 would give y about 8399737.89, a 37 km error.
        for lat, lon in [(0, 0), (60, 30), (-45, 170), (85, -179)]:
            back = unproject(*project(lat, lon))
            self.assertAlmostEqual(back[0], lat, places=10)
            self.assertAlmostEqual(back[1], lon, places=10)

    def test_center_coverage_zoom_and_crop(self):
        before = ground_span(BOUNDS)
        for latitude in (0, 30, 60, -70):
            plan = make_plan(BOUNDS, latitude, 50)
            actual = ground_span(plan.bounds)
            for want, got in zip(before, actual):
                self.assertAlmostEqual(want, got, delta=want * 0.000001)
            west, south = project(plan.bounds["latMin"], plan.bounds["lonMin"])
            east, north = project(plan.bounds["latMax"], plan.bounds["lonMax"])
            center = unproject((west + east) / 2, (south + north) / 2)
            self.assertAlmostEqual(center[0], latitude, places=9)
            self.assertAlmostEqual(center[1], 50, places=9)
            left, top, right, bottom = plan.crop
            self.assertGreaterEqual(left, -0.000001)
            self.assertGreaterEqual(top, -0.000001)
            self.assertLessEqual(right, SIZE[0] + 0.000001)
            self.assertLessEqual(bottom, SIZE[1] - NOTICE_HEIGHT + 0.000001)
            self.assertLess(plan.request_latitude, latitude)
            # The next larger zoom cannot fit the whole requested footprint.
            self.assertTrue((right - left) * 2 > SIZE[0] or
                            (bottom - top) * 2 > SIZE[1] - NOTICE_HEIGHT)
            self.assertAlmostEqual(plan.resolution, 2 * 3.141592653589793 * RADIUS / (256 * 2 ** plan.zoom))

    def test_unsupported_positions_and_extents_fail_explicitly(self):
        for latitude, longitude in [(90, 0), (float("nan"), 0), (0, 181), (0, 180)]:
            with self.subTest(latitude=latitude), self.assertRaises(BackgroundError):
                make_plan(BOUNDS, latitude, longitude)

    def test_geographic_crop_retains_notice_band(self):
        plan = make_plan(BOUNDS, FIX["latitude"], FIX["longitude"])
        with Image.open(io.BytesIO(prepare_map(response_image(), plan))) as actual:
            self.assertEqual(actual.size, OUTPUT)
            self.assertEqual(actual.getpixel((480, 320)), (80, 120, 200))
            self.assertEqual(actual.getpixel((480, 639)), (12, 220, 34))
        for payload in [b"not an image", response_image()[:-8]]:
            with self.assertRaises(BackgroundError):
                prepare_map(payload, plan)
        data = io.BytesIO()
        Image.new("RGB", (649, 450)).save(data, "PNG")
        with self.assertRaises(BackgroundError):
            prepare_map(data.getvalue(), plan)

    def test_nonuniform_raster_keeps_landmark_orientation_and_latitude_mapping(self):
        plan = make_plan(BOUNDS, 60.02, 30.32)
        source = Image.new("RGB", SIZE)
        for y in range(SIZE[1]):
            for x in range(SIZE[0]):
                source.putpixel((x, y), (round(x * 255 / SIZE[0]), round(y * 255 / SIZE[1]), 0))
        encoded = io.BytesIO()
        source.save(encoded, "PNG")
        with Image.open(io.BytesIO(prepare_map(encoded.getvalue(), plan))) as actual:
            left, _, right, _ = plan.crop
            source_top = project(plan.request_latitude, plan.longitude)[1] + SIZE[1] * plan.resolution / 2
            for x, y in [(120, 80), (480, 320), (840, 560)]:
                longitude_pixel = left + x / OUTPUT[0] * (right - left)
                latitude = plan.bounds["latMax"] - y / OUTPUT[1] * (plan.bounds["latMax"] - plan.bounds["latMin"])
                latitude_pixel = (source_top - project(latitude, plan.longitude)[1]) / plan.resolution
                expected = round(longitude_pixel * 255 / SIZE[0]), round(latitude_pixel * 255 / SIZE[1]), 0
                self.assertTrue(all(abs(a - b) <= 2 for a, b in zip(actual.getpixel((x, y)), expected)))

    def test_http_request_uses_v1_lon_lat_key_and_size(self):
        from urllib.parse import parse_qs, urlparse
        from unittest.mock import MagicMock
        plan = make_plan(BOUNDS, 60.02, 30.32)
        response = MagicMock()
        response.__enter__.return_value = response
        response.status = 200
        response.headers = {"Content-Type": "image/png"}
        response.read1.side_effect = [response_image(), b""]
        with patch.dict("os.environ", {"YANDEX_STATIC_API_KEY": "TEST_SECRET"}), \
                patch("urllib.request.urlopen", return_value=response) as request:
            self.assertEqual(fetch_map(plan), response_image())
        url = urlparse(request.call_args.args[0].full_url)
        self.assertEqual((url.scheme, url.netloc, url.path), ("https", "static-maps.yandex.ru", "/v1"))
        fields = parse_qs(url.query)
        self.assertEqual(fields["apikey"], ["TEST_SECRET"])
        self.assertEqual(fields["size"], ["650,450"])
        self.assertEqual(float(fields["ll"][0].split(",")[0]), plan.longitude)
        self.assertEqual(request.call_args.kwargs["timeout"], 8)

    def test_http_errors_and_wrong_content_are_sanitized(self):
        import urllib.error
        from unittest.mock import MagicMock
        plan = make_plan(BOUNDS, 60.02, 30.32)
        with patch.dict("os.environ", {"YANDEX_STATIC_API_KEY": "TEST_SECRET"}):
            for error in [OSError("secret TEST_SECRET"), urllib.error.HTTPError(
                    "https://example.test?apikey=TEST_SECRET", 403, "secret", {}, None)]:
                with patch("urllib.request.urlopen", side_effect=error), self.assertRaises(BackgroundError) as caught:
                    fetch_map(plan)
                self.assertNotIn("TEST_SECRET", str(caught.exception))
            response = MagicMock()
            response.__enter__.return_value = response
            response.status = 200
            response.headers = {"Content-Type": "text/html"}
            with patch("urllib.request.urlopen", return_value=response), self.assertRaises(BackgroundError):
                fetch_map(plan)
            response.read1.assert_not_called()
        with patch.dict("os.environ", {"YANDEX_STATIC_API_KEY": ""}), \
                patch("urllib.request.urlopen") as request, self.assertRaises(BackgroundError):
            fetch_map(plan)
        request.assert_not_called()


class ControllerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name).resolve()
        self.background = LocalBackground(self.directory)
        self.now = 10.0
        self.warnings = []
        self.position = FIX.copy()

    def controller(self, fetch):
        auto = AutoBackground(fetch=fetch, clock=lambda: self.now, warn=self.warnings.append)
        self.addCleanup(auto.close)
        return auto

    def finish(self, auto):
        deadline = time.monotonic() + 2
        while auto.results.empty() and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertFalse(auto.results.empty(), "fake worker did not finish")
        return auto.tick(self.background, self.position)

    def test_only_live_outside_fixes_start_work_and_edges_are_inside(self):
        fetch = unittest.mock.Mock(return_value=response_image())
        auto = self.controller(fetch)
        for status in ("manual", "test", "phone", "waiting", "stale", "denied", "unavailable"):
            auto.tick(self.background, {**FIX, "status": status})
        for lat, lon in [(59.949, 30.308), (59.951, 30.314), (59.95, 30.311)]:
            auto.tick(self.background, dict(status="fix", latitude=lat, longitude=lon))
        fetch.assert_not_called()
        auto.tick(self.background, FIX)
        self.assertTrue(self.finish(auto))
        self.assertEqual(fetch.call_count, 1)
        auto.tick(self.background, FIX)
        self.assertEqual(fetch.call_count, 1)
        self.assertTrue(contains(self.background.view, FIX["latitude"], FIX["longitude"]))
        self.assertEqual(LocalBackground(self.directory).view, self.background.view)

    def test_network_and_save_failure_keep_previous_until_full_minute(self):
        self.background.apply({"file": self.background.file, **BOUNDS}, {"status": "background"})
        for fail_save in (False, True):
            with self.subTest(fail_save=fail_save):
                fetch = unittest.mock.Mock(return_value=response_image())
                if not fail_save:
                    fetch.side_effect = OSError("TEST_SECRET")
                auto = self.controller(fetch)
                previous = self.background.view.copy()
                previous_record = self.background.settings.read_bytes()
                auto.tick(self.background, FIX)
                if fail_save:
                    with patch.object(self.background, "apply", side_effect=OSError("disk error")):
                        self.assertFalse(self.finish(auto))
                else:
                    self.assertFalse(self.finish(auto))
                self.assertEqual(self.background.view, previous)
                self.assertEqual(self.background.settings.read_bytes(), previous_record)
                self.assertNotIn("TEST_SECRET", " ".join(self.warnings))
                self.now += 59.9
                auto.tick(self.background, FIX)
                self.assertEqual(fetch.call_count, 1)
                self.now += 0.1
                auto.tick(self.background, FIX)
                self.finish(auto)
                self.assertEqual(fetch.call_count, 2)
                auto.close()

    def test_one_worker_does_not_block_window_and_manual_change_wins(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        fetch = unittest.mock.Mock(side_effect=lambda plan: (gate.wait(2), response_image())[1])
        auto = self.controller(fetch)
        started = time.monotonic()
        for _ in range(10):
            auto.tick(self.background, FIX)
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertEqual(fetch.call_count, 1)
        self.background.view = {**self.background.view, **make_plan(BOUNDS, 60, 30).bounds}
        manual = self.background.view.copy()
        gate.set()
        self.assertFalse(self.finish(auto))
        self.assertEqual(self.background.view, manual)

    def test_close_discards_late_response_without_profile_write(self):
        gate = threading.Event()
        auto = self.controller(lambda plan: (gate.wait(2), response_image())[1])
        auto.tick(self.background, FIX)
        auto.close()
        gate.set()
        self.assertFalse(auto.tick(self.background, FIX))
        self.assertFalse(self.background.settings.exists())

    def test_newer_far_fix_discards_obsolete_response(self):
        auto = self.controller(lambda plan: response_image())
        auto.tick(self.background, FIX)
        self.position = dict(status="fix", latitude=60.5, longitude=30.7)
        previous = self.background.view.copy()
        self.assertFalse(self.finish(auto))
        self.assertEqual(self.background.view, previous)
        self.assertTrue(self.finish(auto))
        self.assertTrue(contains(self.background.view, 60.5, 30.7))

    def test_expired_fix_discards_completed_download(self):
        auto = self.controller(lambda plan: response_image())
        auto.tick(self.background, FIX)
        self.position = {"status": "stale"}
        previous = self.background.view.copy()
        self.assertFalse(self.finish(auto))
        self.assertEqual(self.background.view, previous)

    def test_disabled_desktop_never_constructs_network_controller(self):
        with patch("auto_background.AutoBackground", side_effect=AssertionError("unexpected opt-in")):
            desktop = DesktopSession(self.background, FIX)
            desktop.refresh_background()
        self.assertIsNone(desktop.auto_background)

    def test_desktop_applies_new_frame_in_same_host_session(self):
        auto = self.controller(lambda plan: response_image())
        with patch("auto_background.AutoBackground", return_value=auto):
            desktop = DesktopSession(self.background, FIX, auto_background=True)
        auto.tick(self.background, FIX)
        deadline = time.monotonic() + 2
        while auto.results.empty() and time.monotonic() < deadline:
            time.sleep(0.005)
        desktop.viewport.level = 2
        desktop.refresh_background()
        self.assertEqual(desktop.viewport.level, 0)
        view = json.loads(desktop.pending)
        self.assertEqual(view["status"], "fix")
        self.assertTrue(contains(view, FIX["latitude"], FIX["longitude"]))
        self.assertEqual(LocalBackground(self.directory).view["image"], view["image"])

    def test_settings_panel_defers_applying_background(self):
        auto = self.controller(lambda plan: response_image())
        with patch("auto_background.AutoBackground", return_value=auto):
            desktop = DesktopSession(self.background, FIX, auto_background=True)
        desktop.panel = object()
        with patch.object(auto, "tick", side_effect=AssertionError("settings are being edited")):
            desktop.refresh_background()


if __name__ == "__main__":
    unittest.main()
