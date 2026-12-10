"""Exercise settings in the compiled Map on a private Xvfb desktop with JWM."""

import ctypes
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from contextlib import ExitStack
from types import SimpleNamespace

from PIL import Image, ImageGrab

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "window-manager/backend/sdl"))
from fullscreen_x11_test import output, running, wait_for


def exercise(check, display, folder, wm, vm, bytecode, config_fields, launch_args):
    x11 = ctypes.CDLL("libX11.so.6")
    xtst = ctypes.CDLL("libXtst.so.6")

    def key(*names):
        codes = [x11.XKeysymToKeycode(display, x11.XStringToKeysym(n.encode())) for n in names]
        assert all(codes), names
        for pressed, keys in [(1, codes), (0, reversed(codes))]:
            for code in keys:
                assert xtst.XTestFakeKeyEvent(display, code, pressed, 0)
        x11.XSync(display, 0)

    config = folder / "host.json"
    config.write_text(json.dumps({"wmSocket": str(folder / "wm"), "wmEventSocket": str(folder / "events"),
                                  **config_fields}))
    images = folder / "images"
    images.mkdir()
    source = images / "original.png"
    orange = (247, 126, 14)
    Image.new("RGB", (960, 640), orange).save(source)
    cache = folder / "cache"
    with ExitStack() as stack:
        jwmrc = folder / "jwmrc"
        jwmrc.write_text('<JWM><Key mask="A" key="F4">close</Key></JWM>')
        stack.enter_context(running("jwm", "-f", jwmrc))
        wait_for("JWM", lambda: "0x" in output("xprop", "-root", "_NET_SUPPORTING_WM_CHECK"))
        stack.enter_context(running(wm, "-backend", "sdl", "-socket", folder / "wm", "-events", folder / "events"))
        wait_for("WM sockets", lambda: (folder / "wm").is_socket() and (folder / "events").is_socket())
        app = stack.enter_context(running(sys.executable, "-B", REPO / "app/map/launch_session.py",
            "--config", config, "--client-dir", cache,
            "--image", source, "--bounds", "10", "20", "30", "40", "--team-color", "blue", *launch_args, "--", vm, bytecode))

        def clients():
            return re.findall(r"0x[0-9a-f]+", output("xprop", "-root", "_NET_CLIENT_LIST"))

        def find_map():
            windows = clients()
            if len(windows) == 1 and "Session map" in output("xprop", "-id", windows[0], "_NET_WM_NAME"):
                return windows[0]

        xid = wait_for("one mapped Map client", find_map)

        def viewport():
            text = output("xwininfo", "-id", xid)
            x, y, w, h = [int(re.search(rf"{k}:\s*(-?\d+)", text)[1]) for k in
                          ("Absolute upper-left X", "Absolute upper-left Y", "Width", "Height")]
            s = min(w / 960, h / 668)
            return x + (w - s * 960) / 2, y + (h - s * 668) / 2, s

        def physical(x, y):
            left, top, scale = viewport()
            return round(left + x * scale), round(top + y * scale)

        def click(x, y, button=1, drag_to=None):
            assert xtst.XTestFakeMotionEvent(display, -1, *physical(x, y), 0)
            assert xtst.XTestFakeButtonEvent(display, button, 1, 0)
            if drag_to:
                assert xtst.XTestFakeMotionEvent(display, -1, *physical(*drag_to), 0)
            assert xtst.XTestFakeButtonEvent(display, button, 0, 0)
            x11.XSync(display, 0)

        def pixel(x, y):
            point = physical(x, y)
            return ImageGrab.grab(xdisplay=os.environ["DISPLAY"]).getpixel(point)

        def fullscreen():
            return "_NET_WM_STATE_FULLSCREEN" in output("xprop", "-id", xid, "_NET_WM_STATE")

        wait_for("orange map", lambda: pixel(240, 150) == orange)
        # SDL/X11 may consume the first button press as the window takes focus.
        click(240, 150)
        wait_for("JWM to focus Map", lambda: "_NET_WM_STATE_FOCUSED" in
                 output("xprop", "-id", xid, "_NET_WM_STATE"))
        window = SimpleNamespace(physical=physical, click=click, key=key, pixel=pixel, clients=clients,
                                 fullscreen=fullscreen, xid=xid, app=app, cache=cache, source=source)
        check(window, orange)


def verify_settings(window, orange):
    green = (11, 140, 62)
    selected = window.source.parent / "карта.png"
    Image.new("RGB", (1440, 960), green).save(selected)
    window.click(34, 34)
    wait_for("settings in Map", lambda: window.pixel(240, 150) != orange)
    assert window.clients() == [window.xid]
    window.key("F11")
    wait_for("fullscreen settings", window.fullscreen)
    assert window.clients() == [window.xid]
    window.click(842, 182)  # Browse in the same fullscreen window.
    window.click(220, 225)  # Select the second file in the fixture directory.
    window.click(260, 255)
    window.key("Control_L", "a")
    for name in ("2", "5", "comma", "5"):
        window.key(name)
    window.click(134, 382)

    def applied():
        for path in window.cache.rglob("settings.json"):
            saved = json.loads(path.read_bytes())
            if saved["latMax"] == 25.5 and saved["file"] == str(selected):
                return True

    wait_for("saved coordinate typed through WM", applied)
    assert window.clients() == [window.xid]
    window.key("Escape")
    wait_for("selected map after leaving settings", lambda: window.pixel(240, 150) == green)
    assert window.fullscreen(), "closing the panel changed the Map window mode"
    window.key("Escape")
    wait_for("windowed map", lambda: not window.fullscreen())
    window.click(34, 34)
    wait_for("settings after fullscreen", lambda: window.pixel(240, 150) != green)
    window.click(405, 45)
    wait_for("team picker", lambda: window.pixel(540, 325) == (180, 63, 66))
    window.click(691, 325)
    wait_for("changed team badge", lambda: window.pixel(225, 34) == (255, 121, 117))
    assert json.loads((window.cache / "local-settings/team.json").read_bytes()) == {"teamColor": "red"}
    assert window.clients() == [window.xid]
    window.key("Alt_L", "F4")
    assert window.app.wait(timeout=5) == 0


def run_scenario(check, wm, vm, bytecode, config_fields=None, launch_args=()):
    lib = ctypes.CDLL("libX11.so.6")
    lib.XOpenDisplay.restype = ctypes.c_void_p
    connection = ctypes.c_void_p(lib.XOpenDisplay(None))
    assert connection, "run on an isolated Xvfb display"
    try:
        with tempfile.TemporaryDirectory(prefix="tac-settings-") as directory:
            exercise(check, connection, Path(directory), wm, vm, bytecode, config_fields or {}, launch_args)
    finally:
        lib.XCloseDisplay(connection)


if __name__ == "__main__":
    run_scenario(verify_settings, *map(Path, sys.argv[1:]))
