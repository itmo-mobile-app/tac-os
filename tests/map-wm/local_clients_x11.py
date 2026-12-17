"""Exercise two independent Map profiles on a private X11 display."""

from contextlib import ExitStack
import ctypes
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile

from PIL import Image, ImageGrab

from in_window_settings_x11 import REPO, output, wait_for


def launch(stack, *args, env):
    p = subprocess.Popen([REPO / "start-map", *args], env=env, start_new_session=True)

    def cleanup():
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait(timeout=5)

    stack.callback(cleanup)
    return p


def windows():
    return set(re.findall(r'(0x[0-9a-f]+) "Session map"', output("xwininfo", "-root", "-tree")))


def pick_blue(xid):
    x11 = ctypes.CDLL("libX11.so.6")
    xtst = ctypes.CDLL("libXtst.so.6")
    x11.XOpenDisplay.restype = ctypes.c_void_p
    display = ctypes.c_void_p(x11.XOpenDisplay(None))
    assert display
    try:
        info = output("xwininfo", "-id", xid)
        x, y = (int(re.search(rf"Absolute upper-left {axis}:\s*(-?\d+)", info)[1]) for axis in ("X", "Y"))
        wait_for("first-run team picker", lambda: ImageGrab.grab(xdisplay=os.environ["DISPLAY"]).getpixel(
                 (x + 120, y + 325)) == (36, 94, 170))
        assert xtst.XTestFakeMotionEvent(display, -1, x + 269, y + 325, 0)
        for pressed in (1, 0):
            assert xtst.XTestFakeButtonEvent(display, 1, pressed, 0)
        x11.XSync(display, 0)
    finally:
        x11.XCloseDisplay(display)


def shows_background(xid, color, marker):
    info = output("xwininfo", "-id", xid)
    if "Map State: IsViewable" not in info:
        return False
    x, y = (int(re.search(rf"Absolute upper-left {axis}:\s*(-?\d+)", info)[1]) for axis in ("X", "Y"))
    screen = ImageGrab.grab(xdisplay=os.environ["DISPLAY"])
    return (screen.getpixel((x + 240, y + 150)) == color
            and (marker is None or screen.getpixel((x + marker[0] + 4, y + marker[1])) == (56, 46, 135)))


def exercise(folder, build, wm):
    # The same test position should appear at different points in each view.
    red = (153, 45, 93)
    blue = (25, 82, 140)
    first_picture = folder / "venue.png"
    second_picture = folder / "another venue.png"
    Image.new("RGB", (960, 640), red).save(first_picture)
    Image.new("RGB", (1440, 960), blue).save(second_picture)
    bounds = {"latMin": 1, "latMax": 3, "lonMin": 3, "lonMax": 7}
    descriptor = folder / "map.json"
    descriptor.write_text(json.dumps({"version": 1, "image": first_picture.name, "width": 960, "height": 640,
                                      "bounds": bounds}))
    env = {**os.environ, "TACOS_BUILD_DIR": str(build), "TACOS_WM": str(wm), "TACOS_PYTHON": sys.executable,
           "SDL_VIDEODRIVER": "x11", "XDG_DATA_HOME": str(folder / "data")}
    with ExitStack() as stack:
        def start(team, color, marker, *args):
            runtime = folder / f"{team}-runtime"
            runtime.mkdir(exist_ok=True)
            client_env = {**env, "TMPDIR": str(runtime)}
            # Blue uses the user's default profile. Red opts into a separate one.
            profile = ["--client-dir", folder / team, "--team-color", team] if team == "red" else []
            position = ["--test-position", "2", "4"] if marker is not None else []
            before = windows()
            proc = launch(stack, *profile, *position, *args, env=client_env)
            xid, = wait_for(f"the {team} Map window", lambda: windows() - before)
            if team == "blue" and args:
                pick_blue(xid)
                path = folder / "data/tac-os/map/local-settings/team.json"
                wait_for("saved team", path.exists)
                assert json.loads(path.read_bytes()) == {"teamColor": "blue"}
            wait_for(f"the {team} picture and marker", lambda: shows_background(xid, color, marker))
            sockets = [path for path in runtime.rglob("*") if path.is_socket()]
            assert {path.name for path in sockets} == {"wm", "events"}, sockets

            def stop():
                proc.terminate()
                proc.wait(timeout=5)
                wait_for(f"the {team} window to close", lambda: xid not in windows())
                assert all(not path.exists() for path in sockets)

            return xid, stop

        first, stop_first = start("red", red, (240, 320), "--map", descriptor)
        second, stop_second = start("blue", blue, (720, 480), "--image", second_picture,
                                    "--bounds", "1", "5", "1", "5")
        assert first != second
        descriptor.unlink()
        first_picture.unlink()
        second_picture.unlink()
        stop_first()
        wait_for("the surviving client's map", lambda: shows_background(second, blue, (720, 480)))
        stop_second()

        # A fresh process must restore its own pixels and bounds without the inputs.
        _, stop_first = start("red", red, (240, 320))
        stop_first()
        _, stop_second = start("blue", blue, (720, 480))
        stop_second()
        # A plain ./start-map must reopen the saved image without any arguments.
        _, stop_default = start("blue", blue, None)
        stop_default()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="tac-local-") as directory:
        exercise(Path(directory), *map(Path, sys.argv[1:]))
