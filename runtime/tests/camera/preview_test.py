"""Exercise the host-selected camera preview through compiled .tc bytecode."""

import ctypes
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time


def native_window_close(vm, program, config):
    process = subprocess.Popen([vm, program, "--config", config], stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True)
    x11 = ctypes.CDLL("libX11.so.6")
    x11.XOpenDisplay.restype = ctypes.c_void_p
    display = ctypes.c_void_p(x11.XOpenDisplay(None))
    try:
        if not display:
            raise RuntimeError("could not open Xvfb display")
        deadline = time.monotonic() + 5
        samples = set()
        while len(samples) < 3:
            tree = subprocess.check_output(["xwininfo", "-root", "-tree"], text=True)
            handles = re.findall(r'(0x[0-9a-f]+) "TAC OS phone preview"', tree)
            if len(handles) == 1:
                window = ctypes.c_ulong(int(handles[0], 16))
                stats = subprocess.check_output(["xwininfo", "-id", handles[0]], text=True)
                if "Map State: IsViewable" in stats:
                    pixels = window_pixels(x11, display, window)
                    if pixels.count(pixels[:1]) < len(pixels):
                        samples.add(pixels)
            if process.poll() is not None or time.monotonic() >= deadline:
                raise RuntimeError("no moving preview in the WM window")
            time.sleep(0.04)
        # XGetImage allows undefined pixels in obscured regions. On this fresh
        # Xvfb server the camera window must be the only viewable drawable.
        for other in re.findall(r"^\s+(0x[0-9a-f]+) ", tree, re.MULTILINE):
            if other != handles[0]:
                info = subprocess.check_output(["xwininfo", "-id", other], text=True)
                assert "Map State: IsViewable" not in info, tree
        send_close(x11, display, window)
        out, err = process.communicate(timeout=5)
        assert process.returncode == 0 and out.strip() == "camera.preview status 0", (out, err)
        tree = subprocess.check_output(["xwininfo", "-root", "-tree"], text=True)
        assert '"TAC OS phone preview"' not in tree, tree
    finally:
        if display:
            x11.XCloseDisplay(display)
        if process.poll() is None:
            process.kill()
            process.wait()


def window_pixels(x11, display, window):
    # Public prefix of XImage through bytes_per_line. Capture the named drawable
    # directly, so changes in the X11 root or unrelated windows do not count.
    class XImage(ctypes.Structure):
        _fields_ = [("width", ctypes.c_int), ("height", ctypes.c_int),
                    ("xoffset", ctypes.c_int), ("format", ctypes.c_int),
                    ("data", ctypes.c_void_p), ("byte_order", ctypes.c_int),
                    ("bitmap_unit", ctypes.c_int), ("bitmap_bit_order", ctypes.c_int),
                    ("bitmap_pad", ctypes.c_int), ("depth", ctypes.c_int),
                    ("bytes_per_line", ctypes.c_int)]

    x11.XGetImage.restype = ctypes.POINTER(XImage)
    image = x11.XGetImage(display, window, 0, 0, 640, 480, ctypes.c_ulong(-1), 2)  # ZPixmap
    if not image:
        raise RuntimeError("XGetImage failed for the preview window")
    try:
        return ctypes.string_at(image.contents.data, image.contents.bytes_per_line * image.contents.height)
    finally:
        x11.XDestroyImage(image)


def send_close(x11, display, window):
    # ICCCM WM_DELETE_WINDOW as sent by the desktop's close button.
    class ClientMessage(ctypes.Structure):
        _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong),
                    ("send_event", ctypes.c_int), ("display", ctypes.c_void_p),
                    ("window", ctypes.c_ulong), ("message_type", ctypes.c_ulong),
                    ("format", ctypes.c_int), ("data", ctypes.c_long * 5)]

    class XEvent(ctypes.Union):
        _fields_ = [("message", ClientMessage), ("pad", ctypes.c_long * 24)]

    x11.XInternAtom.restype = ctypes.c_ulong
    protocol = x11.XInternAtom(display, b"WM_PROTOCOLS", 0)
    delete = x11.XInternAtom(display, b"WM_DELETE_WINDOW", 0)
    event = XEvent(message=ClientMessage(type=33, display=display, window=window.value,
                                         message_type=protocol, format=32))
    event.message.data[0] = delete
    x11.XSendEvent(display, window, 0, ctypes.c_long(0), ctypes.byref(event))
    x11.XFlush(display)


def main():
    compiler, vm, *wm = sys.argv[1:]
    with tempfile.TemporaryDirectory(prefix="tac-preview-", dir="/tmp") as directory:
        root = Path(directory)
        program = root / "preview.bc"

        def compile_source(source):
            subprocess.run([compiler, source, program], check=True, timeout=30)

        def run(settings, expected):
            config = root / "launch.json"
            config.write_text(json.dumps(settings))
            result = subprocess.run([vm, program, "--config", config], capture_output=True,
                                    text=True, timeout=12, check=True)
            if result.stdout.strip() != f"camera.preview status {expected}":
                raise AssertionError((result.stdout, result.stderr))
            return result.stderr

        if not wm:
            source = root / "without-window.tc"
            source.write_text('fun main() { runtime.log(text.concat("camera.preview status ", '
                              'text.fromInt(camera.preview()))); }')
            compile_source(source)
            assert "cameraPreviewSource" in run({}, -1)
            assert "WM window" in run({"cameraPreviewSource": "test-pattern"}, -1)
            return 0

        if not shutil.which("xwininfo"):
            print("X11 window close check needs xwininfo.")
            return 77
        if not shutil.which("gst-inspect-1.0") or any(
            subprocess.run(["gst-inspect-1.0", "--exists", plugin]).returncode
            for plugin in ("videotestsrc", "videoconvert", "videoscale", "ximagesink")
        ):
            print("Test-pattern preview needs installed GStreamer display plugins.")
            return 77
        compile_source(Path(__file__).resolve().parents[3] / "app/diagnostics/phone-preview.tc")
        commands, events = root / "wm", root / "events"
        server = subprocess.Popen([wm[0], "-backend", "sdl", "-socket", commands, "-events", events],
                                  env=dict(os.environ, SDL_VIDEODRIVER="x11"))
        try:
            deadline = time.monotonic() + 5
            while not (commands.is_socket() and events.is_socket()):
                if server.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("SDL Window Manager did not start")
                time.sleep(0.02)
            settings = {"wmSocket": str(commands), "wmEventSocket": str(events)}
            assert "capture node" in run(dict(settings, cameraPreviewSource="/dev/null"), -1)
            assert "capture node" in run(dict(settings, cameraPreviewSource=str(root / "missing-camera")), -1)
            assert "TEST MODE" in run(dict(settings, cameraPreviewSource="test-pattern"), 0)
            native_window_close(vm, program, root / "launch.json")
        finally:
            server.terminate()
            try:
                server.wait(timeout=3)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
    return 0


if __name__ == "__main__":
    sys.exit(main())
