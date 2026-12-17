"""Navigate an enlarged test map using the real SDL and Runtime input path."""

from pathlib import Path
import sys

from in_window_settings_x11 import run_scenario, wait_for


def verify_navigation(window, orange):
    def point(x, y):
        wait_for(f"local marker at {x},{y}", lambda: window.pixel(x + 4, y) == (56, 46, 135))
        assert window.clients() == [window.xid]

    point(480, 320)
    window.click(240, 160, button=4)
    point(540, 360)
    assert window.pixel(484, 320) == orange
    window.click(320, 280, drag_to=(380, 320))
    point(600, 400)
    window.click(34, 362)
    point(480, 320)
    window.click(34, 274)
    window.click(260, 250, drag_to=(210, 210))
    point(430, 280)
    window.click(34, 318)
    point(480, 320)
    window.click(240, 160, button=4)
    point(540, 360)
    window.click(240, 160, button=5)
    point(480, 320)
    # Move the marker under the usual minus button and use the displaced controls.
    for _ in range(3):
        window.click(34, 274)
    window.click(720, 320, drag_to=(274, 320))
    point(34, 320)
    window.click(926, 362)
    point(480, 320)
    # The toolbar and its click targets must move together as well.
    for _ in range(3):
        window.click(34, 274)
    window.click(500, 480, drag_to=(288, 194))
    point(268, 34)
    window.click(34, 98)
    wait_for("gear moved below the marker", lambda: window.pixel(240, 150) != orange)
    window.key("Escape")
    point(268, 34)
    window.key("Alt_L", "F4")
    assert window.app.wait(timeout=5) == 0


if __name__ == "__main__":
    run_scenario(verify_navigation, *map(Path, sys.argv[1:]), launch_args=("--test-position", "15", "35"))
