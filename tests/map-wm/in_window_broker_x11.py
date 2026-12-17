"""Verify the desktop Map connection and every outgoing byte on private Xvfb."""

import json
import os
from pathlib import Path
import re
import select
import socket
import sys

from PIL import ImageGrab

from in_window_settings_x11 import run_scenario, wait_for


DISABLED = (73, 97, 106)
CONNECTING = (35, 99, 163)
CONNECTED = (0, 104, 88)
RETRYING = (164, 80, 18)


def subscription(stream):
    line = stream.readline(128)
    match = re.fullmatch(rb"SUB (health\.map\.[0-9a-f]{24})\n", line)
    assert match, f"unexpected subscription {line!r}"
    return match[1]


def echo(sock, stream, topic, sequence):
    # Exact framing also excludes coordinates, map paths and other payloads.
    probe = topic + b' {"seq":' + str(sequence).encode() + b'}\n'
    assert stream.readline(128) == b"PUB " + probe, "unexpected data on the health connection"
    sock.sendall(b"MSG " + probe)


def verify_broker(window, orange):
    profile = window.cache / "local-settings" / "broker.json"

    def network_page(color):
        window.click(34, 34)
        wait_for("network control in settings", lambda: window.pixel(493, 45) == color)
        window.click(615, 45)
        wait_for("network page", lambda: window.pixel(94, 358) == color)

    def map_view(color):
        window.key("Escape")
        wait_for("return to settings", lambda: window.pixel(493, 45) == color)
        window.key("Escape")
        wait_for("map status", lambda: window.pixel(240, 150) == orange and window.pixel(776, 654) == color)
        assert window.pixel(484, 320) == (56, 46, 135), "the local GPS marker disappeared"
        assert window.clients() == [window.xid]

    def check_local_preview(status):
        frames = set()

        def moving():
            screen = ImageGrab.grab(xdisplay=os.environ["DISPLAY"])
            if screen.getpixel(window.physical(776, 654)) != status:
                return False
            assert screen.getpixel(window.physical(484, 320)) == (56, 46, 135)
            preview = screen.crop((*window.physical(628, 48), *window.physical(940, 220)))
            if preview.getcolors(1) is None:
                frames.add(preview.resize((100, 54)).tobytes())
            return len(frames) >= 3

        wait_for("moving local preview, GPS marker and expected connection status", moving)
        assert window.clients() == [window.xid]

    # Use a non-default loopback address so both fields must be applied.
    with socket.create_server(("127.0.0.2", 0)) as server:
        server.settimeout(8)
        host, port = server.getsockname()
        network_page(DISABLED)
        assert not profile.exists()
        # Opening the page selects the host. Tab selects the entire port.
        for char in host:
            window.key("period" if char == "." else char)
        window.key("Tab")
        wait_for("selected port field", lambda: window.pixel(714, 180) == (199, 233, 221))
        for char in str(port):
            window.key(char)
        window.click(150, 260)
        wait_for("saved network profile", profile.is_file)
        assert json.loads(profile.read_bytes()) == {"host": host, "port": port, "enabled": True}
        wait_for("pending broker check", lambda: window.pixel(94, 358) == CONNECTING)

        first, _ = server.accept()
        first.settimeout(8)
        with first, first.makefile("rb") as stream:
            original = subscription(stream)
            echo(first, stream, original, 1)
            wait_for("confirmed connection", lambda: window.pixel(94, 358) == CONNECTED)
            map_view(CONNECTED)
            window.click(118, 34)
            check_local_preview(CONNECTED)
            echo(first, stream, original, 2)
            # Retain the read half to verify all bytes up to the client's EOF.
            first.shutdown(socket.SHUT_WR)
            assert stream.read(1) == b"", "unexpected traffic before reconnecting"
        wait_for("retry after connection loss", lambda: window.pixel(776, 654) == RETRYING)
        check_local_preview(RETRYING)

        second, _ = server.accept()
        second.settimeout(8)
        with second, second.makefile("rb") as stream:
            replacement = subscription(stream)
            assert original != replacement, "reused the previous session"
            echo(second, stream, replacement, 1)
            wait_for("automatic reconnection", lambda: window.pixel(776, 654) == CONNECTED)
            check_local_preview(CONNECTED)
            network_page(CONNECTED)
            window.click(350, 260)
            wait_for("manual disconnection", lambda: window.pixel(94, 358) == DISABLED)
            assert stream.read(1) == b"", "unexpected traffic before disconnecting"
        assert json.loads(profile.read_bytes()) == {"host": host, "port": port, "enabled": False}
        map_view(DISABLED)
        assert not select.select([server], [], [], 1.5)[0], "manual disconnect did not cancel retries"
    window.key("Alt_L", "F4")
    assert window.app.wait(timeout=5) == 0


if __name__ == "__main__":
    run_scenario(verify_broker, *map(Path, sys.argv[1:]), config_fields={"cameraPreviewSource": "test-pattern"},
                 launch_args=("--test-position", "15", "35"))
