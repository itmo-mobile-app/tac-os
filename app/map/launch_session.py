"""Run the Map bytecode with this Linux client's local background and settings."""

import argparse
from collections import deque
from contextlib import ExitStack
import http.client
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

from auto_background import AutoBackground
from desktop_session import (ASSETS, BOUND_KEYS, AnalyzerProcess, LocalBackground, encoded_view,
                             read_map, run_desktop_map)
from team_profile import COLORS, load_team


MAP = Path(__file__).resolve().parent
BUILD = Path(os.environ.get("TACOS_BUILD_DIR", MAP.parents[1] / "build/platform-check")).resolve()


def lookup_ip_position():
    """Return the network exit's approximate center and the provider's radius in km."""
    url = "https://ipv4.geojs.io/v1/ip/geo.json"
    limit = 16 * 1024
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            payload = response.read(limit + 1)
    except urllib.error.HTTPError as error:
        raise ValueError(f"GeoJS IP lookup failed (HTTP {error.code})") from error
    except (OSError, http.client.HTTPException) as error:
        raise ValueError(f"GeoJS IP lookup failed: {error}") from error
    if len(payload) > limit:
        raise ValueError("GeoJS response exceeds 16 KiB")
    try:
        data = json.loads(payload)
    except (ValueError, RecursionError) as error:
        raise ValueError("GeoJS returned invalid JSON") from error
    if not isinstance(data, dict):
        raise ValueError("expected a GeoJS location object")

    def coordinate(field, maximum):
        raw = data.get(field)
        if isinstance(raw, bool) or not isinstance(raw, (str, float, int)):
            raise ValueError(f"GeoJS response has no valid {field}")
        try:
            value = float(raw)
        except (ValueError, OverflowError) as error:
            raise ValueError(f"invalid GeoJS {field}") from error
        if not -maximum <= value <= maximum:
            raise ValueError(f"GeoJS {field} must be within [-{maximum}, {maximum}]")
        return value

    latitude = coordinate("latitude", 90)
    longitude = coordinate("longitude", 180)
    radius = data.get("accuracy")
    if radius is not None and (type(radius) is not int or not 0 <= radius <= 2**31 - 1):
        raise ValueError("invalid GeoJS accuracy radius in kilometers")
    return latitude, longitude, radius or None


def run_live_map(command, config_fd):
    """Keep only the latest phone update for this Map process."""
    from phone_position import live_phone_positions

    updates = deque(maxlen=1)
    sender, reader = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)

    def terminate(signum, frame):
        raise SystemExit(128 + signum)

    with sender, reader:
        sender.setblocking(False)
        old_term = signal.signal(signal.SIGTERM, terminate)
        old_hup = signal.signal(signal.SIGHUP, terminate)
        try:
            with live_phone_positions(updates.append):
                proc = subprocess.Popen(command, stdin=reader, pass_fds=(config_fd,))
                try:
                    reader.close()
                    pending = None
                    while proc.poll() is None:
                        if updates:
                            pending = json.dumps(updates.pop(), allow_nan=False, separators=(",", ":")).encode()
                        if pending is not None:
                            try:
                                sender.send(pending)
                                pending = None
                            except BlockingIOError:
                                pass  # Keep the latest state while Map is busy.
                            except (BrokenPipeError, ConnectionResetError):
                                try:
                                    proc.wait(timeout=1)
                                except subprocess.TimeoutExpired as error:
                                    raise ValueError("Map closed its live position input") from error
                                break
                        try:
                            proc.wait(timeout=0.1)
                        except subprocess.TimeoutExpired:
                            pass
                    code = proc.wait()
                    return code if code >= 0 else 128 - code
                finally:
                    if proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            proc.wait()
        finally:
            signal.signal(signal.SIGHUP, old_hup)
            signal.signal(signal.SIGTERM, old_term)


def select_background(args):
    if args.image is not None:
        selection = {"file": str(args.image), **dict(zip(BOUND_KEYS, args.bounds))}
        return LocalBackground(args.client_dir, selection)
    if args.map is not None or args.default_background:
        selection = read_map(args.map or ASSETS / "test-map.json")
        return LocalBackground(args.client_dir, selection, descriptor=True)
    return LocalBackground(args.client_dir)


def select_team(directory, override, desktop):
    if override is not None:
        return override
    try:
        team = load_team(directory)
    except (OSError, ValueError) as error:
        print(f"Map: cannot restore the local team: {error}", file=sys.stderr)
        team = None
    if team is None and not desktop:
        if not sys.stdin.isatty():
            raise ValueError("supply --team-color red or --team-color blue")
        while team not in COLORS:
            team = input("Your team (red/blue): ").strip().lower()
    return team


def initial_view(background, position, team, resources):
    view = {**background.view, "cameraStatus": "off"}
    if team is None:
        from settings_panel import SettingsPanel

        # Show the picker from the first frame, before the host's first update.
        temp = resources.enter_context(tempfile.TemporaryDirectory(prefix="tacos-team-"))
        path = Path(temp) / "panel.png"
        panel = SettingsPanel(background.file, background.view)
        panel.team(None)
        panel.render(path)
        view["settingsPanel"] = str(path)
    else:
        view["teamColor"] = team
    return encoded_view(view, position).decode()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wm-socket-dir", type=Path, metavar="DIR",
                        help="directory containing this client's wm and events sockets")
    parser.add_argument("--client-dir", required=True, type=Path, help="local Map profile directory")
    parser.add_argument("--config", type=Path, metavar="HOST.json",
                        help="use this VM's host settings, including its WM sockets")
    parser.add_argument("--team-color", choices=COLORS,
                        help="override this profile's team color for one launch")
    parser.add_argument("--no-settings", action="store_true",
                        help="run the session without the in-window settings menu")
    position = parser.add_mutually_exclusive_group()
    position.add_argument("--manual-position", nargs=2, type=float, metavar=("LAT", "LON"),
                          help="show your manually entered position in this window")
    position.add_argument("--test-position", nargs=2, type=float, metavar=("LAT", "LON"),
                          help="show a fixed test position in this window")
    position.add_argument("--ip-position", action="store_true",
                          help="look up this connection's approximate location once via GeoJS")
    position.add_argument("--phone-position", action="store_true",
                          help="request one location from the USB-connected Android phone for this window")
    position.add_argument("--live-phone-position", action="store_true",
                          help="show the connected phone's movement live in this Map window over USB")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--image", type=Path, metavar="PNG_OR_JPEG",
                           help="save a local image at its original resolution, with --bounds")
    selection.add_argument("--map", type=Path, metavar="MAP.json",
                           help="save a local 960x640 PNG and bounds from a version-1 descriptor")
    selection.add_argument("--default-background", action="store_true",
                           help="reset this profile to the bundled map and bounds")
    parser.add_argument("--bounds", nargs=4, type=float,
                        metavar=("SOUTH", "NORTH", "WEST", "EAST"))
    parser.add_argument("--observer-id", metavar="ID",
                        help="desktop: run the Analyzer as this observer while the camera preview is live; "
                             "its Observations appear on the map and go to the connected Broker")
    parser.add_argument("--auto-background", action="store_true",
                        help="desktop: when the live phone fix leaves the background, download a Yandex "
                             "static map around it at the same scale and save it in this profile")
    parser.add_argument("vm_args", nargs=argparse.REMAINDER,
                        help="optional: -- tacvm map.bc [--config host.json]")
    args = parser.parse_args()
    desktop = not args.no_settings and bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    if (args.image is None) != (args.bounds is None):
        parser.error("--image and --bounds must be supplied together")
    if args.observer_id is not None and not desktop:
        parser.error("--observer-id needs the desktop settings window")
    if args.auto_background and not desktop:
        parser.error("--auto-background needs the desktop settings window")
    if args.observer_id is not None and not args.observer_id.strip():
        parser.error("--observer-id must not be empty")
    if args.observer_id is not None and len(args.observer_id.encode("utf-8", "surrogateescape")) > 64:
        parser.error("--observer-id must have at most 64 UTF-8 bytes")
    coordinates = args.manual_position or args.test_position
    source_label = "manual" if args.manual_position else "test"
    if coordinates is not None:
        latitude, longitude = coordinates
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            parser.error("position must be finite WGS84 latitude [-90, 90] and longitude [-180, 180]")
    command = args.vm_args
    if command[:1] == ["--"]:
        command = command[1:]
    if not command:
        command = [str(BUILD / "vm/tacvm"), str(BUILD / "tests/map-tc/map.bc")]
    if len(command) not in (2, 4) or (len(command) == 4 and command[2] != "--config"):
        parser.error("expected tacvm map.bc [--config host.json]")
    if len(command) == 4 and args.config is not None:
        parser.error("supply only one host config")
    host_config = command[3] if len(command) == 4 else args.config

    try:
        if not shutil.which(command[0]):
            raise ValueError(f"VM executable unavailable: {command[0]}")
        if not Path(command[1]).is_file():
            raise ValueError(f"Map bytecode unavailable: {command[1]}")
        config = {}
        if host_config is not None:
            with open(host_config, "rb") as source:
                data = source.read(65537)
            if len(data) > 65536:
                raise ValueError("host config exceeds 64 KiB")
            config = json.loads(data)
            if not isinstance(config, dict):
                raise ValueError("host config must be an object")
            if "cameraPreviewSource" in config and not isinstance(config["cameraPreviewSource"], str):
                raise ValueError("cameraPreviewSource must be a string")
        if args.wm_socket_dir is not None:
            config.update(wmSocket=str(args.wm_socket_dir / "wm"),
                          wmEventSocket=str(args.wm_socket_dir / "events"))

        accuracy_km = None
        accuracy_m = None
        if args.ip_position:
            latitude, longitude, accuracy_km = lookup_ip_position()
            coordinates = (latitude, longitude)
            source_label = "ip"
        elif args.phone_position:
            from phone_position import read_phone_position

            latitude, longitude, accuracy_m = read_phone_position()
            coordinates = (latitude, longitude)
            source_label = "phone"

        background = select_background(args)
        if background.notice:
            print(f"Map: {background.notice}", file=sys.stderr)
        team = select_team(background.directory, args.team_color, desktop)
        config["app"] = {"image": background.view["image"], "uiDirectory": "", "teamColor": team or ""}
        if coordinates is not None or args.live_phone_position:
            config["app"].update({key: background.view[key] for key in BOUND_KEYS})
        if args.live_phone_position:
            config["app"].update(ownPositionSource="phone-live", liveAssets=str(MAP / "assets/map-ui"))
        elif coordinates is not None:
            config["app"].update(ownPositionSource=source_label, ownLatitude=coordinates[0], ownLongitude=coordinates[1])
            if accuracy_km is not None:
                config["app"]["ownAccuracyKm"] = accuracy_km
            if accuracy_m is not None:
                config["app"]["ownAccuracyM"] = accuracy_m
        if desktop:
            position = {"status": "background"}
            if coordinates is not None:
                position.update(status=source_label, latitude=coordinates[0], longitude=coordinates[1])
                if accuracy_m is not None:
                    position["accuracyM"] = accuracy_m
                if accuracy_km is not None:
                    position["accuracyKm"] = accuracy_km
        # The VM opens this private, seekable config before starting the app.
        with ExitStack() as resources, tempfile.TemporaryFile() as source:
            if desktop:
                config["app"].update(settingsAssets=str(ASSETS / "map-ui"),
                                     initialView=initial_view(background, position, team, resources))
            analyzer = None
            if args.observer_id is not None:
                program = BUILD / "tests/analyzer-tc/analyzer.bc"
                if not program.is_file():
                    raise ValueError(f"Analyzer bytecode unavailable: {program}")
                private = resources.enter_context(tempfile.TemporaryDirectory(prefix="tac-analyzer-"))
                analyzer = AnalyzerProcess(command[0], str(program), private, args.observer_id,
                                           config.get("cameraPreviewSource"))
                config["ipcSocket"] = str(Path(private) / "ipc.sock")
                config["app"]["tacticalMarks"] = "on"
            launch = json.dumps(config, ensure_ascii=False, separators=(",", ":")).encode()
            if len(launch) > 65536:
                raise ValueError("resulting VM launch config exceeds 64 KiB")
            source.write(launch)
            source.seek(0)
            vm = [*command[:2], "--config", f"/proc/self/fd/{source.fileno()}"]
            if desktop:
                auto = AutoBackground(background.directory) if args.auto_background else None
                parser.exit(run_desktop_map(vm, source.fileno(), background, position, args.live_phone_position,
                                            config.get("cameraPreviewSource"), team=team, analyzer=analyzer,
                                            auto=auto))
            if args.live_phone_position:
                parser.exit(run_live_map(vm, source.fileno()))
            os.set_inheritable(source.fileno(), True)
            os.execvp(command[0], vm)
    except (EOFError, OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"map session: {error}\n")


if __name__ == "__main__":
    main()
