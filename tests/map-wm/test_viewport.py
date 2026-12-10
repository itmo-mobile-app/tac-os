"""Verify local map navigation and phone accuracy without a display or hardware."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "app/map"))
from desktop_session import DesktopSession, LocalBackground
from map_viewport import Viewport
from team_profile import load_team


MAP = {"latMin": 59.999, "latMax": 60.001, "lonMin": 30, "lonMax": 30.004, "image": "example.png"}
FIX = {"status": "fix", "latitude": 60, "longitude": 30.002, "accuracyM": 20}


def event(kind, x, y, **kwargs):
    return json.dumps(dict(event=kind, x=x, y=y, **kwargs)).encode()


class ViewportTest(unittest.TestCase):
    def test_scale_and_horizontal_accuracy_use_local_latitude(self):
        area = Viewport()
        view = area.view(MAP, FIX)
        self.assertEqual((view["accuracyX"], view["accuracyY"]), (86, 57))
        for _ in range(3):
            self.assertTrue(area.handle(b"map.in"))
        zoomed = area.view(MAP, FIX)
        self.assertEqual((zoomed["accuracyX"], zoomed["accuracyY"]), (172, 115))
        self.assertEqual((zoomed["imageX"], zoomed["imageY"]), (-480, -320))
        self.assertNotIn("accuracyX", area.view(MAP, {"status": "stale"}))
        self.assertNotIn("accuracyX", area.view(MAP, {**FIX, "accuracyM": 0}))
        self.assertTrue(area.handle(b"map.fit"))
        self.assertEqual(area.view(MAP, FIX), view)
        self.assertFalse(area.handle(b"map.out"))

    def test_wheel_anchor_and_clamped_pan(self):
        area = Viewport()
        for _ in range(12):
            area.handle(event("pointer_wheel", 240, 160, dy=1))
        view = area.view(MAP, FIX)
        self.assertEqual((view["imageWidth"], view["imageHeight"]), (7680, 5120))
        self.assertEqual((view["imageX"], view["imageY"]), (-1680, -1120))
        self.assertTrue(view["outsideView"])
        self.assertNotIn("outsideView", area.view(MAP, {**FIX, "latitude": 71}))
        for dx, x, y in ((10000, 0, 0), (-10000, -6720, -4480)):
            self.assertTrue(area.handle(event("pointer_drag", 500, 300, dx=dx, dy=dx)))
            view = area.view(MAP, FIX)
            self.assertEqual((view["imageX"], view["imageY"]), (x, y))
        self.assertEqual((view["latMin"], view["lonMax"]), (MAP["latMin"], MAP["lonMax"]))
        for _ in range(10):
            area.handle(event("pointer_wheel", 400, 200, dy=-1))
        self.assertEqual(area.view(MAP, {"status": "background"}), MAP)

    def test_no_navigation_on_footer_or_malformed_input(self):
        area = Viewport()
        for packet in [b"{}", b"bad", b"[]", event("pointer_wheel", 100, 640, dy=1),
                       event("pointer_wheel", 1, 2, dy=True), event("pointer_drag", 1, 2, dy=4)]:
            self.assertFalse(area.handle(packet))
        self.assertFalse(area.handle(event("pointer_drag", 5, 6, dx=70, dy=20)))

    def test_profile_save_failure_and_recovery(self):
        with tempfile.TemporaryDirectory() as folder:
            background = LocalBackground(Path(folder))
            session = DesktopSession(background, {"status": "background"})
            session.show_settings()
            with patch("desktop_session.save_team", side_effect=PermissionError()):
                session.handle({"action": "team.select", "teamColor": "red"})
            self.assertTrue(session.panel.failed)
            self.assertIsNone(session.team)
            session.handle({"action": "team.select", "teamColor": "blue"})
            self.assertIsNone(session.panel)
            self.assertEqual(load_team(background.directory), "blue")
            self.assertEqual(json.loads(session.pending)["teamColor"], "blue")
            path = background.directory / "team.json"
            path.unlink()
            os.mkfifo(path)
            with self.assertRaises(ValueError):
                load_team(background.directory)


if __name__ == "__main__":
    unittest.main()
