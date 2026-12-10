"""Check two desktop clients against the real central node on a private 2048x800 Xvfb screen."""

from contextlib import ExitStack
import ctypes
import json
import os
from pathlib import Path
import re
import select
import socket
import subprocess
import sys
import tempfile

from PIL import ImageGrab

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "window-manager/backend/sdl"))
from fullscreen_x11_test import output, wait_for


CONNECTED = (0, 104, 88)
RETRYING = (164, 80, 18)


def windows():
    tree = output("xwininfo", "-root", "-tree")
    return set(re.findall(r'(0x[0-9a-f]+) "Session map(?: - [^"]+)?"', tree))


def stop(process):
    if process.poll() is None:
        process.terminate()
        process.wait(timeout=20)


def exercise(folder, build, wm):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        host, port = sock.getsockname()
    env = {**os.environ, "TACOS_BUILD_DIR": str(build), "TACOS_WM": str(wm),
           "TACOS_PYTHON": sys.executable, "SDL_VIDEODRIVER": "x11", "TMPDIR": str(folder),
           "HOME": str(folder), "XDG_CACHE_HOME": str(folder / "cache"), "XDG_DATA_HOME": str(folder / "data")}
    x11 = ctypes.CDLL("libX11.so.6")
    x11.XOpenDisplay.restype = ctypes.c_void_p
    with ExitStack() as stack:
        display = ctypes.c_void_p(x11.XOpenDisplay(None))
        assert display, "Xvfb display unavailable"
        stack.callback(x11.XCloseDisplay, display)

        def launch(*args, **kwargs):
            process = subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, **kwargs)
            stack.callback(stop, process)
            return process

        def start_server():
            server = launch(ROOT / "start-server", "--host", host, "--port", str(port),
                            "--data", folder / "db.json", stdout=subprocess.PIPE, text=True)
            with server.stdout:
                assert select.select([server.stdout], [], [], 10)[0], "server startup timed out"
                assert server.stdout.readline().strip() == f"Server ready. Broker {host}:{port}"
            return server

        def start_client(team, left):
            profile = folder / team
            settings = profile / "local-settings"
            settings.mkdir(parents=True)
            (settings / "broker.json").write_text(json.dumps({"host": host, "port": port, "enabled": True}))
            before = windows()
            client = launch(ROOT / "start-map", "--team-color", team, "--client-dir", profile)
            xid, = wait_for(f"new {team} Map window", lambda: windows() - before)
            wait_for(f"visible {team} window", lambda: "IsViewable" in output("xwininfo", "-id", xid))
            x11.XMoveWindow(display, ctypes.c_ulong(int(xid, 16)), left, 40)
            x11.XSync(display, 0)
            return client, xid, (left + 776, 40 + 654)

        def badges(color, *clients):
            if color == CONNECTED:
                assert server.poll() is None, "central node stopped"
            screen = ImageGrab.grab(xdisplay=os.environ["DISPLAY"])
            return all(screen.getpixel(point) == color for point in clients)

        server = start_server()
        first, red, left = start_client("red", 20)
        second, blue, right = start_client("blue", 1020)
        wait_for("both connected badges in one frame", lambda: badges(CONNECTED, left, right))
        assert windows() == {red, blue}
        stop(first)
        wait_for("only the second window to remain", lambda: windows() == {blue})
        wait_for("second client still connected", lambda: badges(CONNECTED, right))
        stop(server)
        assert server.returncode == 0
        wait_for("automatic retry after shutdown", lambda: badges(RETRYING, right))
        server = start_server()
        wait_for("automatic reconnection after restart", lambda: badges(CONNECTED, right))
        assert second.poll() is None and windows() == {blue}, "Map restarted during recovery"
        stop(second)
        stop(server)
        assert server.returncode == 0 and not list(folder.glob("tac-map-client-*"))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="tac-clients-", dir="/tmp") as directory:
        exercise(Path(directory), *map(Path, sys.argv[1:]))
