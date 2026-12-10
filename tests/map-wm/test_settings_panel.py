"""Exercise the controls drawn inside the existing Map window."""

from contextlib import ExitStack
import io
import json
from pathlib import Path
import tempfile
import unittest
import sys
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "app" / "map"))

from desktop_session import DesktopSession, LocalBackground
from launch_session import initial_view, select_team
from settings_panel import SettingsPanel
from team_profile import load_team, save_team


BOUNDS = {"latMax": 60.02, "latMin": 60.01, "lonMin": 30.23, "lonMax": 30.24}


def key(panel, name):
    return panel.event({"event": "key_press", "key": name})


def enter(panel, text):
    return panel.event({"event": "text_input", "text": text})


class PanelTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.source = self.directory / "площадка.png"
        Image.new("RGB", (4, 3), "red").save(self.source)
        self.panel = SettingsPanel(str(self.source), BOUNDS)

    def test_edit_cursor_select_paste_validate_apply(self):
        self.panel.click(260, 255)
        key(self.panel, "select_all")
        enter(self.panel, "8,0")
        self.assertIsNone(self.panel.click(135, 382))
        self.assertTrue(self.panel.failed)
        self.panel.click(260, 255)
        key(self.panel, "select_all")
        enter(self.panel, "60,023")
        key(self.panel, "left")
        key(self.panel, "delete")
        key(self.panel, "home")
        key(self.panel, "right")
        key(self.panel, "backspace")
        enter(self.panel, "6")
        self.assertEqual(self.panel.values["latMax"], "60,02")
        self.assertEqual(key(self.panel, "enter"), {"action": "apply", "file": str(self.source), **BOUNDS})
        key(self.panel, "tab")
        enter(self.panel, "60.001")
        self.assertEqual(self.panel.values["latMin"], "60.001")
        key(self.panel, "shift_tab")
        self.assertEqual(self.panel.focus, "latMax")
        self.assertEqual(key(self.panel, "escape"), {"action": "close"})

    def test_file_picker_navigation_pagination_and_cancel(self):
        album = self.directory / "Карты"
        album.mkdir()
        (album / "hidden.txt").touch()
        for n in range(10):
            (album / f"map-{n}.png").touch()
        self.panel.click(842, 182)
        self.panel.click(220, 185)
        self.assertEqual(self.panel.directory, album)
        self.assertEqual(len(self.panel.entries), 10)
        self.panel.click(290, 580)
        key(self.panel, "enter")
        self.assertEqual(self.panel.values["file"], str(album / "map-9.png"))
        self.panel.click(842, 182)
        self.panel.click(140, 110)
        self.assertEqual(self.panel.directory, self.directory)
        self.assertIsNone(key(self.panel, "escape"))
        self.assertIsNone(self.panel.directory)
        self.assertEqual(self.panel.values["file"], str(album / "map-9.png"))

    def test_present_full_resolution_panel_in_same_session(self):
        bg = LocalBackground(self.directory)
        bg.apply(dict(BOUNDS, file=str(self.source)), {})
        session = DesktopSession(bg, {"status": "background"}, team="blue")
        session.panel_image = self.directory / "panel.png"
        with patch("desktop_session.subprocess.Popen", side_effect=AssertionError("unexpected helper window")):
            session.receive(b"settings")
            self.assertIsNotNone(session.panel)
            session.panel.render(session.panel_image)
            session.update_map()
            self.assertEqual(json.loads(session.pending)["settingsPanel"], str(session.panel_image))
            with Image.open(session.panel_image) as saved:
                self.assertEqual(saved.size, (1920, 1336))
                self.assertNotEqual(saved.getpixel((4, 4)), saved.getpixel((4, 400)))
            session.notify_phone()
            self.assertFalse(session.panel.dirty)
            session.receive(b'{"event":"key_press","key":"escape"}')
            self.assertIsNone(session.panel)
            self.assertNotIn("settingsPanel", json.loads(session.pending))

    def test_phone_buttons_follow_connection_state(self):
        self.assertEqual(self.panel.click(148, 571), {"action": "connect"})
        self.assertIsNone(self.panel.click(378, 571))
        self.panel.phone("fix", "http://127.0.0.1:12345/")
        self.assertIsNone(self.panel.click(148, 571))
        self.assertEqual(self.panel.click(378, 571), {"action": "openPhone"})
        self.assertEqual(self.panel.click(587, 571), {"action": "disconnect"})

    def test_team_picker_is_the_first_frame_and_exposes_only_team_controls(self):
        background = LocalBackground(self.directory)
        team = select_team(background.directory, None, desktop=True)
        self.assertIsNone(team)
        with ExitStack() as resources:
            view = json.loads(initial_view(background, {"status": "background"}, team, resources))
            self.assertNotIn("teamColor", view)
            path = Path(view["settingsPanel"])
            with Image.open(path) as image:
                self.assertEqual(image.getpixel((120 * 2, 325 * 2)), (36, 94, 170))
                self.assertEqual(image.getpixel((540 * 2, 325 * 2)), (180, 63, 66))
        self.assertFalse(path.exists())
        self.panel.team(None)
        self.assertEqual(self.panel.buttons(), ["blue", "red"])
        self.assertIsNone(key(self.panel, "escape"))
        self.assertIsNone(self.panel.click(148, 571))
        self.assertIsNone(self.panel.click(615, 45))
        key(self.panel, "right")
        self.assertEqual(key(self.panel, "enter"), {"action": "team.select", "teamColor": "red"})
        self.assertEqual(self.panel.click(269, 325), {"action": "team.select", "teamColor": "blue"})

    def test_team_change_and_back_keep_unsaved_background_draft(self):
        self.panel.team("blue")
        self.panel.click(260, 255)
        key(self.panel, "select_all")
        enter(self.panel, "60.987")
        self.panel.click(405, 45)
        self.assertEqual(self.panel.focus, "blue")
        self.assertIsNone(key(self.panel, "escape"))
        self.assertEqual(self.panel.values["latMax"], "60.987")
        key(self.panel, "enter")
        key(self.panel, "tab")
        self.assertEqual(key(self.panel, "enter"), {"action": "team.select", "teamColor": "red"})

    def test_local_team_persistence_override_and_isolation(self):
        background = LocalBackground(self.directory)
        profile = background.directory
        save_team(profile, "red")
        self.assertEqual(json.loads((profile / "team.json").read_bytes()), {"teamColor": "red"})
        self.assertIsNone(load_team(self.directory / "another"))
        self.assertEqual(select_team(profile, "blue", desktop=True), "blue")
        team = select_team(profile, None, desktop=True)
        self.assertEqual(team, "red")
        with ExitStack() as resources:
            view = json.loads(initial_view(background, {"status": "background"}, team, resources))
            self.assertEqual(view["teamColor"], "red")
            self.assertNotIn("settingsPanel", view)
        with self.assertRaises(ValueError):
            save_team(profile, "green")
        with patch("team_profile.os.replace", side_effect=OSError("read only")), self.assertRaises(OSError):
            save_team(profile, "blue")
        self.assertEqual(load_team(profile), "red")
        save_team(profile, "blue")
        self.assertEqual(select_team(profile, None, desktop=False), "blue")

    def test_invalid_team_profile_warns_and_reopens_choice(self):
        for data in (b"{}", b"?" * 300, b'{"teamColor":"green"}', b'{"teamColor":"red","extra":0}'):
            with self.subTest(data=data), patch.object(sys, "stderr", new_callable=io.StringIO) as errors:
                path = self.directory / "team.json"
                path.write_bytes(data)
                self.assertIsNone(select_team(self.directory, None, desktop=True))
                self.assertIn("team.json", errors.getvalue())
                self.assertEqual(path.read_bytes(), data)

    def test_network_page_keeps_map_and_address_edits_separate(self):
        panel = self.panel
        panel.broker("192.168.1.20", 8080, "disabled")
        panel.click(260, 255)
        key(panel, "select_all")
        enter(panel, "60,025")
        self.assertIsNone(panel.click(615, 45))
        self.assertEqual(panel.focus, "host")
        self.assertTrue(panel.selected)
        self.assertEqual(panel.values["port"], "8080")
        self.assertIsNone(panel.click(350, 260))
        self.assertIsNone(panel.click(148, 571))  # Phone controls are on the other page.
        enter(panel, "192.168.1.21")
        key(panel, "tab")
        enter(panel, "9999")
        panel.broker("192.168.1.20", 8080, "retrying")
        self.assertEqual(panel.cursor, 4)
        self.assertEqual(panel.focus, "port")
        expected = {"action": "broker.connect", "host": "192.168.1.21", "port": "9999"}
        self.assertEqual(key(panel, "enter"), expected)
        self.assertEqual(panel.click(150, 260), expected)
        panel.broker("192.168.1.21", 9999, "connected")
        self.assertEqual(panel.click(350, 260), {"action": "broker.disconnect"})
        self.assertIsNone(key(panel, "escape"))
        self.assertEqual(panel.focus, "network")
        self.assertEqual(panel.click(135, 382), {"action": "apply", "file": str(self.source),
                                                **BOUNDS, "latMax": 60.025})
        panel.click(615, 45)
        self.assertEqual(panel.values["host"], "192.168.1.21")
        self.assertIsNone(panel.click(835, 45))
        self.assertEqual(key(panel, "escape"), {"action": "close"})

    def test_keyboard_network_navigation_and_status_rendering(self):
        panel = self.panel
        output = self.directory / "network.png"
        key(panel, "shift_tab")
        key(panel, "shift_tab")
        self.assertEqual(panel.focus, "network")
        for status, color in [("disabled", (73, 97, 106)), ("connecting", (35, 99, 163)),
                              ("retrying", (164, 80, 18)), ("connected", (0, 104, 88))]:
            with self.subTest(status=status):
                panel.broker("127.0.0.1", 8080, status)
                self.assertTrue(panel.dirty)
                panel.render(output)
                with Image.open(output) as image:
                    self.assertEqual(image.getpixel((493 * 2, 45 * 2)), color)
                key(panel, "enter")
                self.assertEqual(panel.focus, "host")
                self.assertEqual("broker.disconnect" in panel.buttons(), status != "disabled")
                panel.render(output)
                panel.broker("127.0.0.1", 8080, status)
                self.assertFalse(panel.dirty)
                with Image.open(output) as image:
                    self.assertEqual(image.getpixel((94 * 2, 358 * 2)), color)
                self.assertIsNone(key(panel, "escape"))


if __name__ == "__main__":
    unittest.main()
