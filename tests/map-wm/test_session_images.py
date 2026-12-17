from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
import zlib

from PIL import Image, PngImagePlugin

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "app/map"))
from launch_session import select_background
from desktop_session import ASSETS, MAX_SOURCE_BYTES, DesktopSession, LocalBackground, prepare_image


class SessionImageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "operator screenshot"
        self.output = Path(tmp.name) / "background.png"

    def test_ready_png_remains_byte_identical(self):
        info = PngImagePlugin.PngInfo()
        info.add_text("description", "original screenshot")
        Image.new("RGB", (960, 640), "orange").save(self.source, "PNG", pnginfo=info)
        prepare_image(self.source, self.output)
        self.assertEqual(self.source.read_bytes(), self.output.read_bytes())

    def test_jpeg_rotates_and_keeps_all_four_edges(self):
        image = Image.new("RGB", (160, 80), "white")
        for bounds, color in [((0, 0, 16, 16), "red"), ((144, 0, 160, 16), "lime"),
                              ((0, 64, 16, 80), "blue"), ((144, 64, 160, 80), "yellow")]:
            image.paste(color, bounds)
        exif = Image.Exif()
        exif[274] = 6  # Rotate clockwise when displayed.
        image.save(self.source, "JPEG", quality=97, exif=exif)
        prepare_image(self.source, self.output)
        with Image.open(self.output) as output:
            self.assertEqual((output.format, output.size), ("PNG", (80, 160)))
            self.assertFalse(output.getexif())
            for point, rgb in [((2, 2), (0, 0, 255)), ((77, 2), (255, 0, 0)),
                               ((2, 157), (255, 255, 0)), ((77, 157), (0, 255, 0))]:
                actual = output.getpixel(point)[:3]
                self.assertTrue(all(abs(a - b) < 8 for a, b in zip(actual, rgb)), (point, actual))

    def test_nonstandard_png_keeps_alpha(self):
        Image.new("RGBA", (70, 115), (250, 100, 42, 0)).save(self.source, "PNG")
        prepare_image(self.source, self.output)
        with Image.open(self.output) as output:
            self.assertEqual(output.size, (70, 115))
            self.assertEqual(output.getpixel((0, 0))[3], 0)

    def test_rejects_broken_unsupported_and_animated_images(self):
        frame = Image.new("RGB", (16, 16), "red")
        frame.save(self.source, "PNG", save_all=True, append_images=[Image.new("RGB", (16, 16), "blue")])
        with self.assertRaisesRegex(ValueError, "single-frame"):
            prepare_image(self.source, self.output)
        frame.save(self.source, "GIF")
        with self.assertRaises(ValueError):
            prepare_image(self.source, self.output)
        frame.save(self.source, "JPEG")
        self.source.write_bytes(self.source.read_bytes()[:-25])
        with self.assertRaises(ValueError):
            prepare_image(self.source, self.output)
        self.assertFalse(self.output.exists())

    def test_rejects_excessive_sizes_before_decoding_pixels(self):
        def chunk(kind, data):
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

        for size in [(8193, 1), (4001, 4000)]:
            header = struct.pack(">IIBBBBB", *size, 8, 2, 0, 0, 0)
            self.source.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) +
                                    chunk(b"IDAT", b"") + chunk(b"IEND", b""))
            with self.assertRaisesRegex(ValueError, "8192 pixels per side or 16 megapixels"):
                prepare_image(self.source, self.output)
        with self.source.open("wb") as oversized:
            oversized.truncate(MAX_SOURCE_BYTES + 1)
        with self.assertRaisesRegex(ValueError, "24 MiB"):
            prepare_image(self.source, self.output)
        self.assertFalse(self.output.exists())


class DesktopSettingsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.original = self.root / "original.png"
        Image.new("RGB", (960, 640), "orange").save(self.original)
        self.bounds = {"latMin": 1.0, "latMax": 2.0, "lonMin": 3.0, "lonMax": 4.0}
        self.metadata = self.root / "map.json"
        self.record = dict(version=1, image=self.original.name, width=960, height=640, bounds=self.bounds)
        self.metadata.write_text(json.dumps(self.record))
        self.profile = self.root / "profile"
        self.background = self.load()

    def load(self):
        return LocalBackground(self.profile)

    def select(self, **options):
        args = dict(image=None, bounds=None, map=None, default_background=False, client_dir=self.profile)
        args.update(options)
        with patch("socket.socket", side_effect=AssertionError("unexpected network access")), \
                patch("subprocess.Popen", side_effect=AssertionError("unexpected external helper")):
            return select_background(SimpleNamespace(**args))

    def test_apply_and_reopen_without_source_file_or_partial_changes(self):
        replacement = self.root / "new.jpg"
        Image.new("RGB", (1920, 1280), "blue").save(replacement)
        fix = {"status": "fix", "latitude": 1.3, "longitude": 3.4, "accuracyM": 7}
        session = DesktopSession(self.background, fix)
        edit = dict(self.bounds, action="apply", file=str(replacement), latMax=5.0)
        session.handle(edit)
        view = json.loads(session.pending)
        self.assertEqual((view["latitude"], view["accuracyM"], view["latMax"]), (1.3, 7, 5.0))
        with Image.open(view["image"]) as image:
            self.assertEqual((image.format, image.size), ("PNG", (1920, 1280)))
        replacement.unlink()
        restored = self.load()
        self.assertEqual(restored.file, str(replacement))
        self.assertEqual(restored.view, self.background.view)
        session.handle(dict(edit, lonMin=90))
        self.assertTrue(session.error)
        self.assertEqual(self.load().view, restored.view)
        self.assertEqual(json.loads(session.pending), view)
        session.handle(dict(edit, latMax=6.0))
        self.assertFalse(session.error)
        self.assertEqual(self.load().view["latMax"], 6.0)
        self.assertNotIn("latitude", json.loads(restored.settings.read_bytes()))

    def test_existing_small_saved_image_with_missing_original_supports_bounds_edits(self):
        self.background.directory.mkdir(parents=True)
        shutil.copyfile(self.original, self.background.directory / "old.png")
        missing = str(self.root / "missing.jpg")
        self.background.settings.write_text(json.dumps(dict(self.bounds, image="old.png", file=missing)))
        restored = self.load()
        restored.apply(dict(self.bounds, file=missing, latMax=6), {"status": "background"})
        with Image.open(self.load().view["image"]) as image:
            self.assertEqual(image.size, (960, 640))
        self.assertEqual(self.load().view["latMax"], 6)

    def test_independent_profiles_restore_original_pixels_and_explicit_overrides(self):
        source = self.root / "detailed.png"
        image = Image.new("RGB", (2000, 1400), "white")
        image.putpixel((101, 101), (3, 5, 7))
        image.save(source)
        other = self.root / "other"
        first = self.select(image=source, bounds=[5, 6, 7, 8])
        second = self.select(map=self.metadata, client_dir=other)
        self.assertEqual(second.file, str(self.original))
        self.assertNotEqual(first.view["image"], second.view["image"])
        self.assertEqual(second.view["latMin"], 1)
        self.assertEqual(first.view["latMin"], 5)
        with Image.open(first.view["image"]) as native:
            self.assertEqual(native.size, image.size)
            self.assertEqual(native.getpixel((101, 101))[:3], (3, 5, 7))
        first.apply(dict(self.bounds, latMax=7, file=str(self.original)), {"status": "background"})
        self.assertEqual(self.select().view, first.view)
        override = self.select(image=source, bounds=[-2, 0, 0, 1])
        self.assertEqual(override.view["latMin"], -2)
        source.unlink()
        self.original.unlink()
        self.metadata.unlink()
        self.assertEqual(self.select().view, override.view)
        self.assertEqual(self.select(client_dir=other).view, second.view)
        default = self.select(default_background=True)
        self.assertEqual(default.file, str(ASSETS / "test-map.png"))
        self.assertEqual(self.select().view, default.view)
        self.assertEqual(self.select(client_dir=other).view, second.view)

    def test_latest_valid_legacy_file_survives_recalibration(self):
        missing = str(self.root / "missing.jpg")
        for index in range(3):
            directory = self.background.directory / f"map-{index}"
            directory.mkdir(parents=True)
            image = directory / "saved.png"
            if index < 2:
                shutil.copyfile(self.original, image)
            else:
                image.write_bytes(b"corrupted")
            settings = directory / "settings.json"
            settings.write_text(json.dumps(dict(self.bounds, latMax=index + 2, image=image.name, file=missing)))
            os.utime(settings, (index, index))
        restored = self.load()
        self.assertEqual(restored.view["latMax"], 3)
        self.assertEqual(restored.file, missing)
        self.assertFalse(restored.settings.exists())
        restored.apply(dict(self.bounds, file=missing, latMax=9), {"status": "background"})
        self.assertEqual(Path(restored.view["image"]).parent, restored.directory)
        self.assertEqual(self.select().view["latMax"], 9)

    def test_invalid_saved_profile_warns_and_preserves_user_files(self):
        current = self.select(map=self.metadata)
        settings = current.settings.read_bytes()
        Path(current.view["image"]).write_bytes(b"broken")
        restored = self.load()
        self.assertIn("Could not restore", restored.notice)
        self.assertEqual(restored.view, self.background.view)
        self.assertEqual(current.settings.read_bytes(), settings)
        self.assertEqual(self.select(map=self.metadata).view, current.view)
        self.assertFalse(self.load().notice)

    def test_reject_bad_descriptors_without_replacing_saved_background(self):
        original = self.select(map=self.metadata)
        for changes in ({"version": True}, {"version": 2}, {"height": 641}, {"width": 960.0},
                        {"image": None}, {"image": "missing.png"}, {"image": "https://example.test/map.png"},
                        {"unexpected": True}, {"bounds": None}, {"bounds": {"latMin": 0}},
                        {"bounds": dict(self.bounds, latMin=False)}, {"bounds": dict(self.bounds, latMax=91)},
                        {"bounds": dict(self.bounds, lonMin=4)}, {"bounds": dict(self.bounds, lonMax=float("nan"))},
                        {"bounds": dict(self.bounds, extra=5)}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.metadata.write_text(json.dumps({**self.record, **changes}))
                self.select(map=self.metadata)
        for data in (b"[]", b"{", b" " * 65537, b"{}{}"):
            with self.subTest(size=len(data)), self.assertRaises(ValueError):
                self.metadata.write_bytes(data)
                self.select(map=self.metadata)
        self.metadata.write_text(json.dumps(self.record))
        for size, fmt in [((960, 640), "JPEG"), ((960, 639), "PNG")]:
            Image.new("RGB", size).save(self.original, fmt)
            with self.assertRaisesRegex(ValueError, "960x640 PNG"):
                self.select(map=self.metadata)
        Image.new("RGB", (960, 640)).save(self.original)
        self.original.write_bytes(self.original.read_bytes() + b"extra")
        with self.assertRaisesRegex(ValueError, "PNG end"):
            self.select(map=self.metadata)
        self.assertEqual(self.select().view, original.view)

    def test_reject_invalid_image_bounds_before_changing_profile(self):
        original = self.select(map=self.metadata)
        for bounds in ([1, 1, 2, 3], [-100, 0, 0, 1], [1, 2, -181, 3],
                       [1, 2, 4, 3], [1, 2, 3, float("inf")]):
            with self.subTest(bounds=bounds), self.assertRaises(ValueError):
                self.select(image=self.original, bounds=bounds)
        self.assertEqual(self.select().view, original.view)

    def test_phone_controls_share_one_session_and_preserve_background(self):
        session = DesktopSession(self.background, {"status": "background"})
        receiver = SimpleNamespace(phone_host="127.0.0.1:42000", tunnel=Mock())
        events = []

        @contextmanager
        def connect(on_update):
            events.append("connect")
            on_update({"status": "waiting"})
            try:
                yield receiver
            finally:
                events.append("disconnect")

        with patch("desktop_session.live_phone_positions", connect), patch("desktop_session.open_phone_page") as reopen:
            session.handle({"action": "connect"})
            session.handle({"action": "openPhone"})
            receiver.tunnel.restore.assert_called_once_with()
            reopen.assert_called_once_with(receiver)
            session.handle({"action": "disconnect"})
        self.assertEqual(events, ["connect", "disconnect"])
        self.assertEqual(json.loads(session.pending), dict(self.background.view, cameraStatus="off",
                                                         brokerStatus="disabled", status="background"))
        self.assertIsNone(session.phone)
        with patch("desktop_session.live_phone_positions", side_effect=ValueError("ADB unavailable")):
            session.handle({"action": "connect"})
        self.assertEqual(session.error, "ADB unavailable")
        self.assertIsNone(session.phone)


if __name__ == "__main__":
    unittest.main()
