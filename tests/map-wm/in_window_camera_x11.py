"""Check the local camera and Map together in one native client on private Xvfb."""

import os
import signal
import sys
from pathlib import Path

from PIL import ImageGrab

from in_window_settings_x11 import run_scenario, wait_for


def test_sources(launcher_pid):
    sources = []
    for task in Path(f"/proc/{launcher_pid}/task").glob("*/children"):
        try:
            children = task.read_text().split()
        except FileNotFoundError:
            continue
        for pid in children:
            try:
                args = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
            except FileNotFoundError:
                continue
            if Path(os.fsdecode(args[0])).name == "gst-launch-1.0" and b"videotestsrc" in args:
                sources.append(int(pid))
    return sources


def verify_camera(window, orange):
    # This fix projects to (768, 96), under the default camera panel. The
    # panel should move to the bottom right and leave the marker visible.
    def camera_region(screen):
        return screen.crop((*window.physical(628, 444), *window.physical(940, 616)))

    def moving_picture():
        samples = set()

        def changed():
            screen = ImageGrab.grab(xdisplay=os.environ["DISPLAY"])
            # The map and its local test-position marker must still be visible
            # in the very same frame as the moving test pattern.
            if screen.getpixel(window.physical(240, 150)) != orange:
                return False
            if screen.getpixel(window.physical(772, 96)) != (56, 46, 135):
                return False
            # Leave out the panel border, heading and controls.
            preview = camera_region(screen)
            if preview.getcolors(1) is None:
                samples.add(preview.resize((100, 54)).tobytes())
            return len(samples) >= 3

        wait_for("moving camera frames over the map beside the local position marker", changed)
        assert window.clients() == [window.xid], "camera opened a second window"

    def map_only():
        screen = ImageGrab.grab(xdisplay=os.environ["DISPLAY"])
        region = camera_region(screen)
        return region.getcolors(1) == [(region.width * region.height, orange)]

    wait_for("map before camera activation", map_only)
    assert not test_sources(window.app.pid)
    window.click(118, 34)
    moving_picture()
    # End only the disposable source started by this launcher, as if USB
    # had disconnected. Recover through the same Retry button as a user.
    source, = test_sources(window.app.pid)
    os.kill(source, signal.SIGTERM)
    wait_for("retry button after stream loss", lambda: window.pixel(734, 565) == (0, 104, 88))
    assert window.pixel(240, 150) == orange
    window.click(784, 565)
    moving_picture()
    window.key("F11")
    wait_for("fullscreen", window.fullscreen)
    moving_picture()
    window.click(118, 34)
    wait_for("map after stopping the camera", map_only)
    assert not test_sources(window.app.pid), "capture still active in map-only mode"
    assert window.fullscreen()
    window.click(118, 34)
    moving_picture()
    window.click(34, 34)
    wait_for("in-window settings", lambda: window.pixel(240, 150) != orange)
    assert not test_sources(window.app.pid), "settings retained the capture process"
    assert window.clients() == [window.xid]
    window.key("Escape")
    wait_for("map after closing settings", lambda: window.pixel(240, 150) == orange and map_only())
    window.click(118, 34)
    moving_picture()
    source, = test_sources(window.app.pid)
    window.key("Alt_L", "F4")  # Close while frames are still arriving.
    assert window.app.wait(timeout=5) == 0
    assert not Path(f"/proc/{source}").exists(), "capture outlived Map"
    wait_for("the camera and map window closing together", lambda: not window.clients())


if __name__ == "__main__":
    run_scenario(verify_camera, *map(Path, sys.argv[1:]), config_fields={"cameraPreviewSource": "test-pattern"},
                 launch_args=("--test-position", "18.5", "38"))
