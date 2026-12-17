"""Host controls for a running session Map. The VM owns the map window."""

from collections import deque
import hashlib
import io
import json
import os
from pathlib import Path
import select
import signal
import shutil
import socket
import subprocess
import sys
import tempfile

from broker_link import BrokerLink
from phone_position import live_phone_positions, open_phone_page
from phone_camera import USB_SINK, PhoneCamera, full_frame
from team_profile import save_team
from map_viewport import Viewport


BOUND_KEYS = ("latMin", "latMax", "lonMin", "lonMax")
ASSETS = Path(__file__).resolve().parent / "assets"
MAP_SIZE = (960, 640)
MAX_SOURCE_BYTES = 24 << 20
MAX_SOURCE_PIXELS = 16_000_000
MAX_SOURCE_EDGE = 8192


def bounds_from(data):
    if not isinstance(data, dict):
        raise ValueError("Bounds must be an object.")
    values = [data.get(key) for key in BOUND_KEYS]
    if any(type(value) not in (int, float) for value in values):
        raise ValueError("Bounds must be four numbers.")
    south, north, west, east = values
    if not (-90 <= south < north <= 90 and -180 <= west < east <= 180):
        raise ValueError("Expected −90 ≤ south < north ≤ 90 and −180 ≤ west < east ≤ 180.")
    return dict(zip(BOUND_KEYS, values))


def encoded_view(background, position):
    packet = json.dumps({**background, **position}, ensure_ascii=False, allow_nan=False,
                        separators=(",", ":")).encode()
    if len(packet) > 8192:
        raise ValueError("Map update exceeds 8192 bytes. Choose a shorter client profile path.")
    return packet


def read_object(path):
    if not path.is_file():
        raise ValueError(f"Select a regular JSON file: {path}")
    with path.open("rb") as source:
        data = source.read(65537)
    if len(data) > 65536:
        raise ValueError(f"Map configuration exceeds 64 KiB: {path}")
    try:
        record = json.loads(data)
    except (ValueError, RecursionError) as error:
        raise ValueError(f"Invalid JSON in {path}: {error}") from error
    if not isinstance(record, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return record


def read_map(path):
    """Resolve the PNG relative to its version-1 descriptor."""
    record = read_object(path)
    if set(record) != {"version", "image", "width", "height", "bounds"}:
        raise ValueError(f"Expected version, image, width, height and bounds in {path}")
    if type(record["version"]) is not int or record["version"] != 1:
        raise ValueError(f"Expected map version 1 in {path}")
    size = record["width"], record["height"]
    if any(type(n) is not int for n in size) or size != MAP_SIZE:
        raise ValueError(f"Expected map dimensions 960x640 in {path}")
    if not isinstance(record["image"], str) or not record["image"]:
        raise ValueError(f"Missing map PNG path in {path}")
    bounds = bounds_from(record["bounds"])
    if record["bounds"].keys() != bounds.keys():
        raise ValueError(f"Unexpected map bounds field in {path}")
    return {"file": str((path.parent / record["image"]).resolve()), **bounds}


def prepare_image(source, destination=None, *, descriptor=False):
    """Validate a saved PNG or prepare one oriented, full-resolution local copy."""
    try:
        from PIL import Image, ImageOps
    except ImportError as error:
        raise ValueError("Local map images require Pillow (install Pillow==12.1.1)") from error
    if not source.is_file():
        raise ValueError(f"Select a regular PNG or JPEG file: {source}")
    # A JPEG can expand into a larger RGBA PNG when saved in the profile.
    limit = MAX_SOURCE_BYTES if destination is not None else 64 << 20
    with source.open("rb") as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"Source image exceeds {limit >> 20} MiB: {source}")
    try:
        with Image.open(io.BytesIO(data), formats=["PNG", "JPEG"]) as image:
            if max(image.size) > MAX_SOURCE_EDGE or image.width * image.height > MAX_SOURCE_PIXELS:
                raise ValueError("Source image exceeds 8192 pixels per side or 16 megapixels")
            if getattr(image, "n_frames", 1) != 1:
                raise ValueError("Select a single-frame image")
            if descriptor and (image.format != "PNG" or image.size != MAP_SIZE):
                raise ValueError(f"Map descriptor requires a 960x640 PNG: {source}")
            if destination is None and image.format != "PNG":
                raise ValueError(f"Invalid saved PNG: {source}")
            if image.format == "PNG" and not data.endswith(b"\0\0\0\0IEND\xaeB`\x82"):
                raise ValueError(f"Invalid PNG end: {source}")
            image.verify()
        with Image.open(io.BytesIO(data), formats=["PNG", "JPEG"]) as image:
            image.load()
            if destination is None:
                return
            if image.format == "PNG" and image.getexif().get(274, 1) == 1:
                destination.write_bytes(data)
            elif descriptor:
                raise ValueError(f"Map descriptor requires an unrotated PNG: {source}")
            else:
                oriented = ImageOps.exif_transpose(image).convert("RGBA")
                oriented.info.clear()
                oriented.save(destination, format="PNG")
    except (Image.DecompressionBombError, SyntaxError, EOFError, OSError) as error:
        raise ValueError(f"Could not prepare {source}: {error}") from error


class LocalBackground:
    def __init__(self, client_dir, selection=None, *, descriptor=False):
        self.directory = client_dir.resolve() / "local-settings"
        self.settings = self.directory / "settings.json"
        self.notice = ""
        self.file = None
        if selection is not None:
            self.apply(selection, {}, descriptor=descriptor)
            return
        if self.settings.is_file():
            candidates = [self.settings]
        else:
            # Older clients saved one profile per original map. Keep using the
            # newest working copy until the next edit creates the flat profile.
            legacy = (path for path in self.directory.glob("*/settings.json") if path.is_file())
            candidates = sorted(legacy, key=lambda path: path.stat().st_mtime_ns, reverse=True)
        for path in candidates:
            try:
                saved = read_object(path)
                image = (path.parent / saved["image"]).resolve()
                if image.parent != path.parent or not isinstance(saved["file"], str) or not saved["file"]:
                    raise ValueError("Invalid image in the saved Map settings.")
                bounds = bounds_from(saved)
                prepare_image(image)
                self.view = {"image": str(image), **bounds}
                self.file = saved["file"]
                self.notice = ""
                return
            except (OSError, TypeError, KeyError, ValueError) as error:
                self.notice = f"Could not restore the saved background: {error}"
        default = read_map(ASSETS / "test-map.json")
        self.file = default["file"]
        self.view = {"image": self.file, **bounds_from(default)}

    def apply(self, message, position, *, descriptor=False):
        bounds = bounds_from(message)
        source = Path(message["file"]).expanduser().resolve()
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.TemporaryDirectory(dir=self.directory) as temporary:
            staged = Path(temporary) / "background.png"
            if str(source) == self.file and not source.is_file():
                shutil.copyfile(self.view["image"], staged)
            else:
                prepare_image(source, staged, descriptor=descriptor)
            digest = hashlib.sha256()
            with staged.open("rb") as png:
                while block := png.read(1 << 20):
                    digest.update(block)
            image = self.directory / (digest.hexdigest() + ".png")
            view = {"image": str(image), **bounds}
            encoded_view(view, position)
            saved = {"file": str(source), "image": image.name, **bounds}
            settings = Path(temporary) / "pending.json"
            settings.write_text(json.dumps(saved, ensure_ascii=False, allow_nan=False), encoding="utf-8")
            os.replace(staged, image)
            os.replace(settings, self.settings)
        self.view, self.file = view, saved["file"]


def require_phone_camera(source):
    """The Analyzer pairs the preview image with the phone's heading, so only the USB phone fits."""
    if source and str(Path(source).resolve()) != USB_SINK:
        raise ValueError("the Analyzer needs the USB phone camera; the phone heading describes only that camera")


class AnalyzerProcess:
    """Run the Analyzer (.tc) while the camera preview is live and the operator has tagged a team
    (#199), and forward the latest phone pose."""

    def __init__(self, vm, program, directory, observer, camera_source):
        require_phone_camera(camera_source)
        self.vm, self.program, self.directory = vm, program, Path(directory)
        self.observer = observer
        self.proc = None
        self.host = None
        self.pose = None
        self.team = None
        self.stopped = False

    def start(self, image, team):
        app = {"observerId": self.observer, "cycles": 0, "poseSource": "host", "team": team}
        launch = {"ipcSocket": str(self.directory / "ipc.sock"), "app": app}
        config = self.directory / "analyzer.json"
        with os.fdopen(os.open(config, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as target:
            json.dump(launch, target, separators=(",", ":"))
        # Uploads still need the user's own TACOS_VISION_ALLOW_UPLOAD=1.
        env = {**os.environ, "TACOS_VISION_IMAGE": str(image)}
        self.host, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.host.setblocking(False)
        # Its own process group, so closing also stops the VM's vision helper.
        with child:
            self.proc = subprocess.Popen([self.vm, self.program, "--config", str(config)], stdin=child, env=env,
                                         start_new_session=True)

    def sync(self, live, image, pose, team):
        """Run only while the camera is live and `team` is tagged, restart with a new team, report an
        unexpected exit once and forward pose changes."""
        if self.proc is not None and self.proc.poll() is not None:
            print(f"Map: Analyzer stopped with status {self.proc.returncode}", file=sys.stderr)
            self.close()
            self.stopped = True
        if not live or team is None:
            self.close()
            self.stopped = False
        elif self.proc is not None and team != self.team:
            self.close()
        if live and team is not None and self.proc is None and not self.stopped:
            try:
                self.start(image, team)
                self.team = team
            except (OSError, ValueError) as error:
                print(f"Map: cannot start the Analyzer: {error}", file=sys.stderr)
                self.close()
                self.stopped = True
        if self.proc is not None and pose != self.pose:
            try:
                self.host.send(json.dumps(pose, allow_nan=False, separators=(",", ":")).encode())
            except (BlockingIOError, BrokenPipeError, ConnectionResetError):
                return  # Retry on the next tick; an exit is reported then.
            self.pose = pose

    def close(self):
        if self.proc is not None:
            # tacvm does not forward SIGTERM to its helper; signal the whole group.
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                os.killpg(self.proc.pid, signal.SIGKILL)
                self.proc.wait()
            self.proc = None
        if self.host is not None:
            self.host.close()
            self.host = None
        self.pose = None


class DesktopSession:
    def __init__(self, background, position, camera_source=None, *, team=None, analyzer=None, auto=None):
        self.background = background
        self.analyzer = analyzer
        self.auto = auto
        self.team = team
        self.viewport = Viewport()
        self.broker = BrokerLink(background.directory)
        self.position = position
        self.offline_position = position
        self.phone = None
        self.phone_context = None
        self.phone_updates = deque(maxlen=1)
        self.camera_source = camera_source
        self.camera = None
        self.camera_status = "off"
        self.camera_image = None
        self.camera_updates = deque(maxlen=1)
        # The team the operator tags for every person the camera sees, or None (#199).
        self.camera_team = None
        self.panel = None
        self.panel_image = None
        self.pending = None
        self.error = background.notice

    def show_settings(self):
        from settings_panel import SettingsPanel

        if self.panel is None:
            self.stop_camera()
            self.panel = SettingsPanel(self.background.file, bounds_from(self.background.view))
            self.panel.team(self.team)
            self.notify_phone()
            self.panel.broker(self.broker.host, self.broker.port, self.broker.status)
            if self.error:
                self.panel.show_message(self.error, failed=True)
            elif self.broker.invalid_profile:
                self.panel.show_message(self.panel.labels["brokerBadProfile"], failed=True)

    def broker_changed(self):
        if self.panel is not None:
            self.panel.broker(self.broker.host, self.broker.port, self.broker.status)
        self.update_map()

    def configure_broker(self, message):
        try:
            self.broker.configure(message["action"] == "broker.connect", message.get("host"), message.get("port"))
        except ValueError as error:
            self.panel.show_message(self.panel.labels[str(error)], failed=True)
        except OSError:
            label = "brokerStopUnsaved" if message["action"] == "broker.disconnect" else "brokerSaveFailed"
            self.panel.show_message(self.panel.labels[label], failed=True)
            self.broker_changed()
        else:
            self.panel.show_message("")
            self.broker_changed()

    def notify_phone(self):
        if self.panel is not None:
            self.panel.phone(self.position["status"] if self.phone else "disconnected",
                             f"http://{self.phone.phone_host}/" if self.phone else "")

    def connect_phone(self):
        if self.phone is not None:
            self.reopen_phone()
            return
        context = live_phone_positions(self.phone_updates.append)
        receiver = context.__enter__()
        self.phone_context, self.phone = context, receiver
        self.position = {"status": "waiting"}
        self.update_map()
        self.notify_phone()

    def reopen_phone(self):
        if self.phone is None:
            raise ValueError("Connect the phone first.")
        self.phone.tunnel.restore()
        open_phone_page(self.phone)

    def disconnect_phone(self):
        if self.phone is not None:
            self.phone_context.__exit__(None, None, None)
            self.phone_context = self.phone = None
            self.phone_updates.clear()
            self.position = self.offline_position
            self.update_map()
        self.notify_phone()

    def start_camera(self):
        if self.camera_status in ("starting", "live"):
            return
        previous = self.camera
        self.stop_camera()
        self.camera = PhoneCamera(self.camera_source, self.camera_image, self.camera_updates.append,
                                  serial=previous.serial if previous else None)
        self.camera.start()
        self.camera_status = "starting"
        self.update_map()

    def tag_team(self, team):
        """A sticky button: pressing the active team releases it, the other team replaces it."""
        if self.analyzer is None or self.camera_status != "live":
            return
        self.camera_team = None if self.camera_team == team else team
        print(f"Map: tagging {self.camera_team} targets" if self.camera_team else "Map: tagging stopped",
              file=sys.stderr)
        self.update_map()

    def stop_camera(self):
        self.camera_team = None
        if self.camera is not None:
            self.camera.close()
            self.camera = None
            self.camera_updates.clear()
            self.camera_status = "off"
            self.update_map()

    def update_map(self):
        view = self.viewport.view(self.background.view, self.position)
        view.update(cameraStatus=self.camera_status, **self.broker.fields())
        if self.team is not None:
            view["teamColor"] = self.team
        if self.camera_status == "live":
            view["cameraFrame"] = str(self.camera_image)
            if self.analyzer is not None:
                view["cameraTeam"] = self.camera_team or "off"
        if self.panel is not None:
            view = {**view, "settingsPanel": str(self.panel_image)}
        # The phone heading only steers the Analyzer; Map shows no compass.
        position = {key: value for key, value in self.position.items() if key != "headingDeg"}
        self.pending = encoded_view(view, position)

    def follow_phone(self):
        """With --auto-background, move the background to a live phone fix outside it (#192)."""
        if self.auto is None or self.panel is not None:
            return
        selection = self.auto.take()
        if selection is None:
            self.auto.check(bounds_from(self.background.view), self.position)
            return
        previous_image, previous_file = self.background.view["image"], self.background.file
        try:
            self.background.apply(selection, self.position)
        except (OSError, ValueError) as error:
            self.auto.failed(error)
            return
        if previous_file == selection["file"] and previous_image != self.background.view["image"]:
            # Only the newest automatic map stays in the profile.
            Path(previous_image).unlink(missing_ok=True)
        self.viewport = Viewport()
        self.update_map()
        print("Map: moved the background to the phone's position", file=sys.stderr)

    def handle(self, message):
        self.error = ""
        try:
            action = message["action"]
            if action == "apply":
                self.background.apply(message, self.position)
                self.viewport = Viewport()
                self.update_map()
                if self.panel:
                    self.panel.show_message(self.panel.labels["applied"])
            elif action == "team.select" and self.panel is not None:
                try:
                    save_team(self.background.directory, message["teamColor"])
                except (OSError, ValueError):
                    self.panel.show_message(self.panel.labels["teamSaveFailed"], failed=True)
                    return
                self.team = message["teamColor"]
                self.panel = None
                self.update_map()
            elif action in ("broker.connect", "broker.disconnect") and self.panel is not None:
                self.configure_broker(message)
            elif action == "connect":
                self.connect_phone()
            elif action == "openPhone":
                self.reopen_phone()
            elif action == "disconnect":
                self.disconnect_phone()
            elif action == "close":
                self.panel = None
                self.update_map()
            else:
                raise ValueError("Unknown Map settings action.")
            if self.panel and action in ("connect", "openPhone", "disconnect"):
                self.panel.show_message("")
        except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as error:
            self.error = str(error)
            self.notify_phone()
            if self.panel:
                self.panel.show_message(self.error, failed=True)

    def receive(self, packet):
        if packet.startswith(b"broker."):
            if self.broker.receive(packet):
                self.broker_changed()
        elif packet == b"settings":
            self.show_settings()
        elif packet == b"camera.start" and self.panel is None:
            self.start_camera()
        elif packet == b"camera.stop" and self.panel is None:
            self.stop_camera()
        elif packet in (b"camera.team red", b"camera.team blue") and self.panel is None:
            self.tag_team(packet.split()[1].decode())
        elif self.panel is None:
            if self.viewport.handle(packet):
                self.update_map()
        else:
            try:
                event = json.loads(packet)
                if isinstance(event, dict):
                    action = self.panel.event(event)
                    if action:
                        self.handle(action)
            except (OSError, ValueError, RuntimeError) as error:
                self.panel.show_message(str(error), failed=True)

    def run(self, command, config_fd, auto_connect):
        host, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with tempfile.TemporaryDirectory(prefix="tacos-settings-") as directory, host, child, \
                subprocess.Popen(command, stdin=child, pass_fds=(config_fd,)) as vm:
            self.panel_image = Path(directory) / "panel.png"
            self.camera_image = Path(directory) / "camera.png"
            child.close()
            host.setblocking(False)
            try:
                if self.team is None:
                    self.show_settings()
                self.update_map()
                if auto_connect:
                    self.handle({"action": "connect"})
                    if self.error:
                        self.show_settings()
                while vm.poll() is None:
                    if self.broker.tick():
                        self.broker_changed()
                    if self.camera_updates:
                        self.camera_status = self.camera_updates.pop()
                        self.update_map()
                    if self.analyzer is not None:
                        live = self.camera_status == "live"
                        # The Analyzer uploads the full frame, not the window's preview (#198).
                        self.analyzer.sync(live, full_frame(self.camera_image), self.position, self.camera_team)
                    if self.phone_updates and self.phone is not None:
                        previous = self.position
                        self.position = self.phone_updates.pop()
                        if self.panel is None:
                            # Only the Analyzer uses the heading: a heading change leaves the Map view as it is.
                            if ({**previous, "headingDeg": None} !=
                                    {**self.position, "headingDeg": None}):
                                self.update_map()
                        elif self.position["status"] != previous["status"]:
                            self.notify_phone()
                    self.follow_phone()
                    update = self.pending or (self.panel is not None and self.panel.dirty)
                    readable, _, _ = select.select([host], [host] if update else [], [], 0.075)
                    if readable:
                        # Keep key presses ordered and coalesce the resulting screen repaints.
                        closed = False
                        for _ in range(128):
                            try:
                                packet = host.recv(8192)
                            except BlockingIOError:
                                break
                            except ConnectionResetError:
                                closed = True
                                break
                            if not packet:
                                closed = True
                                break
                            self.receive(packet)
                        if closed:
                            break
                    if self.panel is not None and self.panel.dirty:
                        self.panel.render(self.panel_image)
                        self.update_map()
                    if self.pending:
                        try:
                            host.send(self.pending)
                        except BlockingIOError:
                            pass
                        except (BrokenPipeError, ConnectionResetError):
                            break
                        else:
                            self.pending = None
                return vm.wait(timeout=3)
            finally:
                if vm.poll() is None:
                    vm.terminate()
                    try:
                        vm.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        vm.kill()
                self.panel = None
                if self.analyzer is not None:
                    self.analyzer.close()
                self.stop_camera()
                self.disconnect_phone()


def run_desktop_map(command, config_fd, background, position, auto_connect, camera_source=None, *, team,
                    analyzer=None, auto=None):
    def terminate(signum, frame):
        raise SystemExit(128 + signum)

    previous = {sig: signal.signal(sig, terminate) for sig in (signal.SIGTERM, signal.SIGHUP)}
    try:
        session = DesktopSession(background, position, camera_source, team=team, analyzer=analyzer, auto=auto)
        return session.run(command, config_fd, auto_connect)
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
