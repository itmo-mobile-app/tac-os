"""Run with python3 fullscreen_x11_test.py /path/to/wm-server-sdl.

Needs xvfb-run, xauth, JWM, xwininfo, xprop, libXtst and Pillow with XCB.
"""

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
import time
from contextlib import contextmanager

from PIL import Image, ImageGrab


def wait_for(description, check):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(0.05)
    raise AssertionError(f"Timed out waiting for {description}")


@contextmanager
def running(*args):
    process = subprocess.Popen(args)
    try:
        yield process
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def output(*args):
    return subprocess.check_output(args, text=True, timeout=3)


def connect(path):
    conn = socket.socket(socket.AF_UNIX)
    conn.settimeout(5)
    conn.connect(str(path))
    return conn


def exercise(root, x11, xtst, display):
    screen_size = ImageGrab.grab(xdisplay=os.environ["DISPLAY"]).size

    def command(name, **fields):
        with connect(root / "wm") as conn, conn.makefile("rb") as replies:
            conn.sendall((json.dumps(dict(command=name, **fields)) + "\n").encode())
            result = json.loads(replies.readline())
            assert result["ok"], (name, result)
            return result

    def keypress(*names):
        codes = [x11.XKeysymToKeycode(display, x11.XStringToKeysym(key.encode())) for key in names]
        for pressed, keys in ((1, codes), (0, reversed(codes))):
            for code in keys:
                assert code and xtst.XTestFakeKeyEvent(display, code, pressed, 0)
        x11.XSync(display, 0)

    def window_rect():
        info = output("xwininfo", "-id", xid)
        return tuple(int(re.search(rf"{field}:\s+(-?\d+)", info)[1]) for field in
                     ["Absolute upper-left X", "Absolute upper-left Y", "Width", "Height"])

    check_gestures = False

    def sync_pointer():
        x11.XSync(display, 0)
        if check_gestures:
            # XSync only drains the X server. Reasserting the existing subscription
            # also polls SDL before the next synthetic warp or button press.
            command("ENABLE_POINTER_EVENTS")

    def click(x, y, button=1):
        assert xtst.XTestFakeMotionEvent(display, -1, x, y, 0)
        sync_pointer()
        for pressed in (1, 0):
            assert xtst.XTestFakeButtonEvent(display, button, pressed, 0)
        sync_pointer()

    def drag(x, y, end_x, end_y):
        assert xtst.XTestFakeMotionEvent(display, -1, x, y, 0)
        sync_pointer()
        assert xtst.XTestFakeButtonEvent(display, 1, 1, 0)
        for i in range(1, 13):
            assert xtst.XTestFakeMotionEvent(
                display, -1, x + (end_x - x) * i // 12, y + (end_y - y) * i // 12, 0)
        assert xtst.XTestFakeButtonEvent(display, 1, 0, 0)
        sync_pointer()

    def click_title_bar_square():
        x, y, width, _ = window_rect()
        # JWM's test theme puts the 24px maximize/restore control at the
        # right of the 24px title bar, outside the application's drawable.
        click(x + width - 12, y - 12)

    def check_compositor():
        hint = output("xprop", "-id", xid, "_NET_WM_BYPASS_COMPOSITOR").strip()
        assert not hint.endswith("= 1"), f"SDL requested desktop compositor bypass: {hint}"

    def cover_and_uncover():
        x, y, width, height = window_rect()
        # A native X11 child obscures the SDL surface and generates Expose on removal.
        left, top = width // 2, height // 2
        bounds = (x + left, y + top, x + left + 32, y + top + 32)

        def patch_is(color):
            patch = ImageGrab.grab(xdisplay=os.environ["DISPLAY"]).crop(bounds)
            return patch.getcolors(1) == [(32 * 32, color)]

        x11.XCreateSimpleWindow.restype = ctypes.c_ulong
        cover = x11.XCreateSimpleWindow(display, ctypes.c_ulong(int(xid, 16)),
                                        left, top, 32, 32, 0, 0, 0xFF00FF)
        try:
            x11.XMapRaised(display, ctypes.c_ulong(cover))
            x11.XSync(display, 0)
            wait_for("the native cover", lambda: patch_is((255, 0, 255)))
        finally:
            x11.XDestroyWindow(display, ctypes.c_ulong(cover))
            x11.XSync(display, 0)
        wait_for("the previously presented pixels under the cover", lambda: patch_is(blue))

    def check_frame(mode, pending_presented=False):
        state = output("xprop", "-id", xid, "_NET_WM_STATE")
        if ("_NET_WM_STATE_FULLSCREEN" in state) != (mode == "fullscreen"):
            return False
        if mode != "fullscreen" and any((atom in state) != (mode == "maximized") for atom in
                                       ("_NET_WM_STATE_MAXIMIZED_HORZ", "_NET_WM_STATE_MAXIMIZED_VERT")):
            return False
        x, y, w, h = window_rect()
        if mode == "fullscreen" and (x, y, w, h) != (0, 0, *screen_size):
            return False
        if mode == "windowed" and (x, y, w, h) != initial_rect:
            return False
        if mode == "maximized" and (y < 24 or w * h <= initial_rect[2] * initial_rect[3]):
            return False
        screen = ImageGrab.grab(xdisplay=os.environ["DISPLAY"])
        # Fit the entire logical canvas, including its 28px footer.
        scale = min(w / 960, h / 668)
        width, height = round(960 * scale), round(668 * scale)
        left = x + (w - width) // 2
        top = y + (h - height) // 2
        background = green if pending_presented else blue
        bottom = green if pending_presented else red
        samples = {(x + w // 2, y + h // 2): background,
                   (left + 2, top + 2): background, (left + width - 3, top + 2): background,
                   (x + w // 2, top + round(637 * scale)): background,
                   (x + w // 2, top + round(643 * scale)): bottom,
                   (left + 2, top + height - 3): bottom, (left + width - 3, top + height - 3): bottom}
        # The old fullscreen overlay occupied this part of the drawable.
        # Every pixel in this patch should show only content or letterboxing.
        for right in (16, 34, 48):
            for down in (16, 34, 48):
                px, py = x + w - right, y + down
                samples[px, py] = background if left <= px < left + width and top <= py < top + height else (0, 0, 0)
        if w - width >= 6:
            samples[left - 3, y + h // 2] = (0, 0, 0)
            samples[left + width + 2, y + h // 2] = (0, 0, 0)
        if h - height >= 6:
            samples[x + w // 2, top - 3] = (0, 0, 0)
            samples[x + w // 2, top + height + 2] = (0, 0, 0)
        return all(0 <= px < screen.width and 0 <= py < screen.height and screen.getpixel((px, py)) == rgb
                   for (px, py), rgb in samples.items())

    blue, red, green = (40, 80, 160), (220, 60, 80), (40, 190, 70)
    Image.new("RGB", (1, 1), red).save(root / "footer.png")
    # One source column per physical fullscreen pixel. A 960-pixel intermediate
    # loses these alternating stripes even if its final resize uses smoothing.
    full_width = min(screen_size[0], screen_size[1] * 960 // 668)
    stripes = Image.new("L", (full_width, 1))
    stripes.putdata([255 * (col % 2) for col in range(full_width)])
    stripes.save(root / "stripes.png")
    with connect(root / "events") as events, events.makefile("rb") as messages:
        assert json.loads(messages.readline())["ok"]
        command("CREATE", title="Fullscreen test", width=960, height=668)
        command("BEGIN_FRAME", color=dict(zip("rgba", (*blue, 255))))
        command("DRAW_IMAGE", image_path=str(root / "footer.png"), x=0, y=640, width=960, height=28)
        command("DRAW_IMAGE", image_path=str(root / "stripes.png"), x=0, y=96, width=960, height=12)
        command("PRESENT")
        (root / "stripes.png").unlink()
        command("SHOW")
        found = wait_for("the SDL window", lambda: re.search(
            r'(0x[0-9a-f]+) "Fullscreen test"', output("xwininfo", "-root", "-tree")))
        xid = found[1]
        wait_for("JWM to focus the window", lambda: "_NET_WM_STATE_FOCUSED" in
                 output("xprop", "-id", xid, "_NET_WM_STATE"))
        initial_rect = window_rect()
        if screen_size[0] >= 960 and screen_size[1] >= 668:
            assert initial_rect[2:] == (960, 668), initial_rect
        def expect(mode, pending_presented=False):
            try:
                wait_for(f"the {mode} frame", lambda: check_frame(mode, pending_presented))
            except AssertionError:
                print(f"Initial geometry {initial_rect}, current geometry {window_rect()}.",
                      output("xprop", "-id", xid, "_NET_WM_STATE"), flush=True)
                raise

        expect("windowed")
        check_compositor()
        x, y, width, height = initial_rect
        click(x + width // 2, y + height // 2)
        click(x + width // 2, y + height // 2, 4)
        drag(x + 100, y + 100, x + 110, y + 120)
        assert not select.select([events], [], [], 0.15)[0], "pointer event delivered before opt-in"
        command("ENABLE_POINTER_EVENTS")
        lease = command("PREVIEW_SURFACE")["preview_lease"]
        click(x + width // 3, y + height // 3)
        click(x + width // 3, y + height // 3, 5)
        drag(x + 120, y + 130, x + 100, y + 100)
        assert not select.select([events], [], [], 0.15)[0], "pointer event delivered during preview"
        command("RELEASE_PREVIEW", preview_lease=lease)
        # Changing the drawing buffer must not expose a partial frame on resize.
        command("BEGIN_FRAME", color=dict(zip("rgba", (*green, 255))))
        cover_and_uncover()
        click_title_bar_square()
        expect("maximized")
        maximized_rect = window_rect()
        click_title_bar_square()
        expect("windowed")
        click_title_bar_square()
        expect("maximized")
        command("SET_TEXT_INPUT", enabled=True)
        click(x + 120, y + 130, 4)
        keypress("b")
        assert json.loads(messages.readline()) == {
            "ok": True, "event": "text_input", "window_id": "map", "text": "b"}
        keypress("Shift_L", "Tab")
        assert json.loads(messages.readline())["key"] == "shift_tab"
        keypress("F11")
        expect("fullscreen")
        check_compositor()
        if full_width > 960:
            left = (screen_size[0] - full_width) // 2
            row = (screen_size[1] - full_width * 668 // 960) // 2 + 102 * full_width // 960
            screen = ImageGrab.grab(xdisplay=os.environ["DISPLAY"]).convert("L")
            observed = screen.crop((left, row, left + full_width, row + 1)).tobytes()
            error = sum(abs(actual - expected) for actual, expected in zip(observed, stripes.tobytes())) / full_width
            assert error < 35, f"fullscreen lost source detail (mean stripe error {error:.1f} of 255)"
        keypress("Escape")
        assert json.loads(messages.readline())["key"] == "escape"
        expect("fullscreen")
        command("SET_TEXT_INPUT", enabled=False)
        keypress("b")
        assert not select.select([events], [], [], 0.15)[0], "text delivered after editing stopped"
        keypress("Escape")
        expect("maximized")
        assert window_rect() == maximized_rect
        click_title_bar_square()
        expect("windowed")
        for key, mode in (("Escape", "windowed"), ("F11", "fullscreen"), ("F11", "windowed"),
                          ("F11", "fullscreen"), ("Escape", "windowed"), ("F11", "fullscreen")):
            keypress(key)
            expect(mode)
        command("PRESENT")
        expect("fullscreen", pending_presented=True)
        width, height = screen_size
        view_w = min(width, height * 960 // 668)
        view_h = min(height, width * 668 // 960)
        left, top = (width - view_w) // 2, (height - view_h) // 2
        check_gestures = True
        if left or top:
            click(0, 0)  # Letterbox.
            click(0, 0, 4)
            drag(0, 0, width // 2, height // 2)
            assert not select.select([events], [], [], 0)[0], "pointer event from a letterbox gesture"
        for px, py in ((0, 0), (view_w * 2 // 3, view_h - 1)):
            click(left + px, top + py)
            event = json.loads(messages.readline())
            assert event == {"ok": True, "event": "pointer_click", "window_id": "map",
                             "x": px * 960 // view_w, "y": py * 668 // view_h}, event
        px, py = view_w * 2 // 3, view_h // 4
        logical_x, logical_y = px * 960 // view_w, py * 668 // view_h
        for button, delta in ((4, 1), (5, -1)):
            click(left + px, top + py, button)
            event = json.loads(messages.readline())
            assert event == {"ok": True, "event": "pointer_wheel", "window_id": "map",
                             "x": logical_x, "y": logical_y, "dy": delta}, event
        end_x, end_y = view_w // 4, view_h // 2
        drag(left + px, top + py, left + end_x, top + end_y)
        # SDL can split one OS gesture between several polling intervals.
        while (logical_x, logical_y) != (end_x * 960 // view_w, end_y * 668 // view_h):
            event = json.loads(messages.readline())
            assert event["event"] == "pointer_drag" and event["window_id"] == "map", event
            logical_x += event["dx"]
            logical_y += event["dy"]
            assert (logical_x, logical_y) == (event["x"], event["y"]), event
        # A spurious release click would arrive before the close event.
        keypress("Alt_L", "F4")
        event = json.loads(messages.readline())
        assert (event["event"], event["window_id"]) == ("window_close", "map"), event
        command("QUIT")


def run_test(server):
    x11 = ctypes.CDLL("libX11.so.6")
    xtst = ctypes.CDLL("libXtst.so.6")
    x11.XOpenDisplay.restype = ctypes.c_void_p
    display = ctypes.c_void_p(x11.XOpenDisplay(None))
    if not display:
        raise RuntimeError("Cannot open Xvfb display")
    try:
        with tempfile.TemporaryDirectory(prefix="tac-fullscreen-") as directory:
            root = Path(directory)
            config = root / "jwmrc"
            config.write_text('<JWM><WindowStyle><Height>24</Height></WindowStyle>'
                              '<TitleButtonOrder>tm</TitleButtonOrder><Key mask="A" key="F4">close</Key></JWM>')
            with running("jwm", "-f", config):
                wait_for("JWM", lambda: "0x" in output("xprop", "-root", "_NET_SUPPORTING_WM_CHECK"))
                with running(server, "-backend", "sdl", "-socket", root / "wm", "-events", root / "events") as wm:
                    wait_for("WM sockets", lambda: (root / "events").is_socket() and (root / "wm").is_socket())
                    exercise(root, x11, xtst, display)
                    assert wm.wait(timeout=3) == 0
    finally:
        x11.XCloseDisplay(display)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--inside-xvfb":
        run_test(sys.argv[2])
    elif len(sys.argv) == 2:
        for size in ("1280x800", "1024x800", "800x640"):
            print(f"Verifying SDL fullscreen on a {size} Xvfb desktop", flush=True)
            subprocess.run(["xvfb-run", "-a", "-s", f"-screen 0 {size}x24 -nolisten tcp",
                            sys.executable, __file__, "--inside-xvfb", sys.argv[1]],
                           env=dict(os.environ, SDL_VIDEODRIVER="x11", LC_ALL="C"), check=True, timeout=60)
    else:
        sys.exit(__doc__)
