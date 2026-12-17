"""Local, opt-in USB camera thumbnail for the desktop Map."""

from contextlib import contextmanager, ExitStack
import os
from pathlib import Path
import re
import select
import shutil
import subprocess
import sys
import sysconfig
import threading
import time


# The phone streams FRAME; the Map window shows the THUMBNAIL preview, while
# the Analyzer uploads the full frame so that a team bracelet stays legible (#198).
FRAME = (1280, 720)
THUMBNAIL = (640, 360)
USB_SINK = "/dev/video42"


def full_frame(preview):
    """The JPEG of the full frame written next to the preview PNG."""
    return Path(preview).with_name("vision-frame.jpg")


def usb_tools():
    # The prepared Ubuntu guest unpacks these tools instead of installing them.
    # Keep their private libraries out of the VM and system GStreamer process.
    env = os.environ.copy()
    bundle = Path(__file__).resolve().parents[2] / "build/s23-tools"
    if not shutil.which("scrcpy") and (bundle / "camera-root/usr/bin/scrcpy").is_file():
        arch = sysconfig.get_config_var("MULTIARCH")
        lib = bundle / "camera-root/usr/lib" / arch
        env["PATH"] = os.pathsep.join(map(str, [bundle / "camera-root/usr/bin", bundle / "root/usr/bin", env["PATH"]]))
        libs = [lib, lib / "sdl2-classic", bundle / "root/usr/lib" / arch / "android"]
        if env.get("LD_LIBRARY_PATH"):
            libs.append(env["LD_LIBRARY_PATH"])
        env["LD_LIBRARY_PATH"] = os.pathsep.join(map(str, libs))
        env["SCRCPY_SERVER_PATH"] = str(bundle / "scrcpy-server-v3.3.4")
        env["SCRCPY_ICON_PATH"] = str(bundle / "camera-root/usr/share/icons/hicolor/256x256/apps/scrcpy.png")
    for executable in ("scrcpy", "v4l2-ctl", "adb"):
        if not shutil.which(executable, path=env["PATH"]):
            raise ValueError(f"{executable} is required for the Android USB camera")
    env["LC_ALL"] = "C"
    return env


@contextmanager
def capture_process(command, **kwargs):
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, **kwargs) as process:
        try:
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    process.kill()


def usb_control(command, env, stop, timeout=2):
    """Keep the settings and close actions responsive during USB checks."""
    if stop.is_set():
        raise InterruptedError
    with capture_process(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
        deadline = time.monotonic() + timeout
        while not stop.is_set():
            try:
                output, error = process.communicate(timeout=0.1)
                return subprocess.CompletedProcess(command, process.returncode, output, error)
            except subprocess.TimeoutExpired:
                if time.monotonic() >= deadline:
                    raise subprocess.TimeoutExpired(command, timeout) from None
    raise InterruptedError


def identify_usb_camera(stop, expected_serial=None):
    if not Path(USB_SINK).is_char_device():
        raise ValueError(f"missing USB camera loopback {USB_SINK}. Run ./tools/setup-ubuntu client once,"
                         " or sudo modprobe v4l2loopback if it is already installed")
    env = usb_tools()
    inspect = usb_control(["v4l2-ctl", "-d", USB_SINK, "--info"], env, stop)
    if inspect.returncode:
        raise ValueError(f"cannot inspect {USB_SINK}: {inspect.stderr.strip() or 'check camera permissions'}")
    info = inspect.stdout
    if not re.search(r"^\s*Driver name\s*:\s*v4l2 loopback\s*$", info, re.M):
        raise ValueError(f"{USB_SINK} is not a v4l2loopback device")
    # Driver-wide capabilities can list both directions on an idle output node.
    caps = re.split(r"^\s*Device Caps\s*:", info, maxsplit=1, flags=re.M)[-1]
    if not re.search(r"^\s+Video Output\s*$", caps, re.M) or re.search(r"^\s+Video Capture\s*$", caps, re.M):
        raise ValueError(f"{USB_SINK} must be an idle loopback with exclusive_caps=1")
    # Bind this preview to the original USB phone, even if a different device
    # appears between the ADB check and starting scrcpy.
    phone = usb_control(["adb", "-d", "get-serialno"], env, stop)
    serial = phone.stdout.strip()
    if phone.returncode or not serial or serial == "unknown" or any(c.isspace() for c in serial):
        raise ValueError("connect one USB phone and authorize USB debugging")
    if expected_serial is not None and serial != expected_serial:
        raise ValueError("waiting for the original USB phone")
    return env, serial


def start_usb_bridge(stack, stop, env, serial):
    if stop.is_set():
        raise InterruptedError
    bridge = stack.enter_context(capture_process([
        "scrcpy", "-s", serial, "--video-source=camera", "--camera-facing=back",
        f"--camera-size={FRAME[0]}x{FRAME[1]}",
        "--no-audio", "--no-control", "--no-window", f"--v4l2-sink={USB_SINK}"
    ], env=env, stdout=subprocess.DEVNULL))
    deadline = time.monotonic() + 10
    while not stop.is_set():
        if bridge.poll() is not None:
            raise ValueError("the Android camera bridge exited; check USB and authorize the phone")
        if usb_control(["v4l2-ctl", "-d", USB_SINK, "--get-fmt-video"], env, stop, timeout=1).returncode == 0:
            break
        if time.monotonic() >= deadline:
            raise ValueError("timed out waiting for the Android camera")
        stop.wait(0.1)
    return bridge


class PhoneCamera:
    def __init__(self, source, image, report, *, serial=None):
        self.source = source
        self.image = image
        self.report = report
        self.stop = threading.Event()
        self.serial = serial
        self.retry_delay = 1
        self.thread = threading.Thread(target=self.capture, name="map-camera")

    def start(self):
        self.thread.start()

    def close(self):
        self.stop.set()
        self.thread.join()

    def capture(self):
        while not self.stop.is_set():
            try:
                self.capture_stream()
                return
            except (OSError, ValueError, ImportError, subprocess.SubprocessError) as error:
                if self.stop.is_set():
                    return
                print(f"Map camera: {error}", file=sys.stderr, flush=True)
                self.report("error")
            # Only an identified Android phone can resume automatically.
            # Keep Retry and Stop available while waiting for the same phone.
            if self.serial is None or self.stop.wait(self.retry_delay):
                return
            self.retry_delay = min(8, self.retry_delay * 2)

    def capture_stream(self):
        try:
            with ExitStack() as stack:
                bridge = None
                device = self.source
                if not device:
                    env, self.serial = identify_usb_camera(self.stop, self.serial)
                    bridge = start_usb_bridge(stack, self.stop, env, self.serial)
                    device = USB_SINK
                if self.stop.is_set():
                    return
                if device == "test-pattern":
                    source = ["videotestsrc", "is-live=true", "pattern=ball",
                              "!", f"video/x-raw,width={FRAME[0]},height={FRAME[1]},framerate=8/1"]
                else:
                    path = Path(device).resolve()
                    if not re.fullmatch(r"/dev/video[0-9]+", str(path)) or not path.is_char_device():
                        raise ValueError("select an existing /dev/videoN cameraPreviewSource")
                    source = ["v4l2src", f"device={path}", "io-mode=mmap", "!", "decodebin"]
                capture = stack.enter_context(capture_process([
                    "gst-launch-1.0", "-q", *source, "!", "videorate", "drop-only=true", "!",
                    "videoscale", "add-borders=true", "!", "videoconvert", "!",
                    f"video/x-raw,format=RGB,width={FRAME[0]},height={FRAME[1]},pixel-aspect-ratio=1/1,framerate=8/1",
                    "!", "fdsink", "fd=1",
                ], stdout=subprocess.PIPE))
                self.read_frames(capture, bridge)
        finally:
            # A stopped camera must not leave a frame for the next upload.
            full_frame(self.image).unlink(missing_ok=True)
            if self.image.exists():
                # A draw already queued in WM can still open this exact path after a stop.
                from PIL import Image
                self.replace_preview(Image.new("RGB", (1, 1)))

    def replace_frame(self, frame):
        from PIL import Image

        staged = full_frame(self.image).with_suffix(".tmp")
        frame.save(staged, format="JPEG", quality=90)
        os.replace(staged, full_frame(self.image))
        self.replace_preview(frame.resize(THUMBNAIL, Image.Resampling.BILINEAR))

    def replace_preview(self, frame):
        staged = self.image.with_suffix(".tmp")
        frame.save(staged, format="PNG", compress_level=1)
        os.replace(staged, self.image)

    def read_frames(self, capture, bridge):
        from PIL import Image

        # Width in RGB bytes is a multiple of GStreamer's four-byte row alignment.
        frame_size = FRAME[0] * FRAME[1] * 3
        raw = bytearray()
        deadline = time.monotonic() + 5
        while not self.stop.is_set():
            if bridge is not None and bridge.poll() is not None:
                raise ValueError("the USB camera disconnected")
            if time.monotonic() >= deadline:
                raise ValueError("no camera frame received for five seconds")
            readable, _, _ = select.select([capture.stdout], [], [], 0.1)
            if not readable:
                continue
            chunk = os.read(capture.stdout.fileno(), frame_size - len(raw))
            if not chunk:
                raise ValueError("the local video stream ended")
            raw.extend(chunk)
            if len(raw) == frame_size:
                self.replace_frame(Image.frombytes("RGB", FRAME, bytes(raw)))
                if self.stop.is_set():
                    return
                self.retry_delay = 1
                self.report("live")
                raw.clear()
                deadline = time.monotonic() + 5
