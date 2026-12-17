"""Receive the operator's own browser-approved phone location over USB loopback."""

from contextlib import contextmanager
from functools import partial
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import math
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import threading
import time


PHONE_ERRORS = {
    "denied": "Allow location for the phone browser and this page, then run Map again.",
    "unavailable": "Enable Location on the phone and open the page in a browser with location access.",
    "timeout": "The phone could not obtain a location in time. Move to a clearer spot and retry.",
    "stale": "The phone returned an old location. Request a fresh reading.",
}

LIVE_FIX_SECONDS = 30
LIVE_LINK_SECONDS = 10
HEADING_SECONDS = 5
USB_RETRY_SECONDS = 5


def _adb(*args, serial=None):
    selector = ["-s", serial] if serial is not None else ["-d"]
    try:
        proc = subprocess.run(["adb", *selector, *args], capture_output=True, text=True, timeout=10)
    except FileNotFoundError as error:
        raise ValueError("Phone position requires adb on PATH in the Linux guest.") from error
    except subprocess.TimeoutExpired as error:
        raise ValueError("ADB timed out. Check the phone's USB connection to the guest.") from error
    if proc.returncode:
        raise ValueError("ADB failed. Connect one phone to the guest and authorize USB debugging.")
    if args[0] == "shell" and any(word in proc.stdout + proc.stderr for word in ("Error:", "Exception")):
        raise ValueError("Could not open the location page. Unlock the phone and select a browser.")
    return proc.stdout.strip()


class _UsbTunnel:
    def __init__(self, guest_port):
        # Select a physical USB device at startup and retain its identity
        # across reconnects, even if a different phone is plugged in.
        serial = _adb("get-serialno")
        if not serial or serial == "unknown" or any(ch.isspace() for ch in serial):
            raise ValueError("ADB did not identify the USB phone. Reconnect it and authorize USB debugging.")
        self.adb = partial(_adb, serial=serial)
        self.guest = f"tcp:{guest_port}"
        self.phone_port = self.adb("reverse", "tcp:0", self.guest)
        if not (self.phone_port.isascii() and self.phone_port.isdecimal() and 0 < int(self.phone_port) < 65536):
            raise ValueError("ADB did not allocate a phone port. Update Android platform tools and retry.")
        self.phone = f"tcp:{self.phone_port}"

    def destination(self):
        for line in self.adb("reverse", "--list").splitlines():
            fields = line.split()
            if len(fields) >= 2 and fields[-2] == self.phone:
                return fields[-1]
        return None

    def restore(self):
        destination = self.destination()
        if destination is None:
            self.adb("reverse", "--no-rebind", self.phone, self.guest)
        elif destination != self.guest:
            raise ValueError(f"Phone port {self.phone_port} is in use by another USB tunnel.")

    def close(self):
        if self.destination() == self.guest:
            self.adb("reverse", "--remove", self.phone)


def _decode_position(body):
    if not isinstance(body, dict):
        raise ValueError("Expected a phone location object.")
    numbers = []
    for field, minimum, maximum in (("latitude", -90, 90), ("longitude", -180, 180),
                                    ("accuracy", 0, 2**31 - 1)):
        value = body.get(field)
        if type(value) not in (float, int) or not minimum <= value <= maximum:
            raise ValueError(f"Invalid phone location field: {field}.")
        numbers.append(value)
    latitude, longitude, radius = numbers
    return float(latitude), float(longitude), math.ceil(radius)


class _PositionRequest(BaseHTTPRequestHandler):
    timeout = 2

    def log_message(self, format, *args):
        pass  # The page URL contains the single-use token.

    def _valid_page(self):
        return self.path == self.server.page_path and self.headers.get("Host") == self.server.phone_host

    def do_GET(self):
        # A manually typed phone address has no referring site. Keep the
        # capability URL on-device and only redirect a top-level navigation.
        if (self.path == "/" and self.headers.get("Host") == self.server.phone_host
                and self.headers.get("Sec-Fetch-Mode") == "navigate"
                and self.headers.get("Sec-Fetch-Site") == "none"):
            self.send_response(302)
            self.send_header("Location", self.server.page_path)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if not self._valid_page():
            self.send_error(404)
            return
        page = self.server.page
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; "
                         "style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(page)

    def do_POST(self):
        if not self._valid_page() or self.headers.get("Origin") != "http://" + self.server.phone_host:
            self.send_error(403)
            return
        if self.headers.get_content_type() != "application/json":
            self.send_error(415)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 1024:
                raise ValueError("Invalid phone response size.")
            self.accept(json.loads(self.rfile.read(length)))
        except (ValueError, RecursionError):
            self.invalid()
            self.send_error(400, "Invalid phone response")
            return
        self.send_response(204)
        self.end_headers()

    def accept(self, body):
        if isinstance(body, dict) and "error" in body:
            self.server.result = ValueError(PHONE_ERRORS.get(str(body["error"]), "Phone location failed."))
        else:
            self.server.result = _decode_position(body)

    def invalid(self):
        self.server.result = ValueError("The browser sent an invalid phone position.")


@contextmanager
def _phone_page(handler, filename, prompt):
    page = Path(__file__).with_name(filename).read_bytes()
    with HTTPServer(("127.0.0.1", 0), handler) as server:
        server.tunnel = _UsbTunnel(server.server_port)

        def terminate(signum, frame):
            raise SystemExit(128 + signum)

        handle_term = (threading.current_thread() is threading.main_thread()
                       and signal.getsignal(signal.SIGTERM) == signal.SIG_DFL)
        try:
            if handle_term:
                signal.signal(signal.SIGTERM, terminate)
            server.page = page
            server.page_path = "/" + secrets.token_urlsafe(24)
            server.phone_host = f"127.0.0.1:{server.tunnel.phone_port}"
            server.result = None
            open_phone_page(server)
            print(prompt, file=sys.stderr, flush=True)
            print(f"If the page is not visible, type http://{server.phone_host}/ in Chrome on the phone.",
                  file=sys.stderr, flush=True)
            yield server
        finally:
            try:
                server.tunnel.close()
            except ValueError as error:
                print(f"Could not release the phone USB port: {error}", file=sys.stderr)
            finally:
                if handle_term:
                    signal.signal(signal.SIGTERM, signal.SIG_DFL)


def open_phone_page(server):
    url = f"http://{server.phone_host}{server.page_path}"
    server.tunnel.adb("shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", url)


def read_phone_position():
    """Return the phone's latitude, longitude and reported accuracy rounded up in meters."""
    prompt = "On the phone, tap Share my location once and allow location access."
    with _phone_page(_PositionRequest, "phone-position.html", prompt) as server:
        deadline = time.monotonic() + 120
        while server.result is None:
            server.timeout = deadline - time.monotonic()
            if server.timeout <= 0:
                raise ValueError("The phone did not share a position within two minutes. Unlock it and retry.")
            server.handle_request()
        if isinstance(server.result, ValueError):
            raise server.result
        return server.result


class _LiveState:
    def __init__(self, publish):
        self.publish = publish
        self.sequence = -1
        self.timestamp = -1
        self.deadline = None
        self.last_contact = None
        self.fix = None
        self.heading_deadline = None
        self.status = "waiting"
        self.publish({"status": "waiting"})

    def set_status(self, status):
        self.deadline = None
        self.fix = None
        self.heading_deadline = None
        if self.status != status:
            self.status = status
            self.publish({"status": status})

    def update_heading(self, body, now, new_fix=False):
        # A compass sample can change the displayed fix but never its lifetime.
        heading, age = body.get("headingDeg"), body.get("headingAgeMs")
        previous = self.fix.pop("headingDeg", None)
        self.heading_deadline = None
        if (type(heading) is int and 0 <= heading < 360 and type(age) is int
                and 0 <= age < HEADING_SECONDS * 1000):
            self.fix["headingDeg"] = heading
            self.heading_deadline = now + HEADING_SECONDS - age / 1000
        if new_fix or previous != self.fix.get("headingDeg"):
            self.publish(self.fix.copy())

    def accept(self, body):
        if not isinstance(body, dict):
            raise ValueError("Expected a phone event.")
        sequence = body.get("sequence")
        if type(sequence) is not int or not 0 <= sequence < 2**53:
            raise ValueError("Invalid phone event sequence.")
        if sequence <= self.sequence:
            return  # A final stop can arrive before an in-flight fix.
        status = body.get("status")
        now = time.monotonic()
        if status == "fix":
            lat, lon, radius = _decode_position(body)
            timestamp, age_ms = body.get("timestamp"), body.get("ageMs")
            if type(timestamp) not in (float, int) or not 0 <= timestamp < 2**53:
                raise ValueError("Invalid phone sample timestamp.")
            if type(age_ms) not in (float, int) or not 0 <= age_ms < 2**53:
                raise ValueError("Invalid phone sample age.")
            if timestamp > self.timestamp:
                self.timestamp = timestamp
                remaining = LIVE_FIX_SECONDS - age_ms / 1000
                if remaining > 0:
                    self.deadline = now + remaining
                    self.status = "fix"
                    self.fix = {"status": "fix", "latitude": lat, "longitude": lon, "accuracyM": radius}
                    self.update_heading(body, now, new_fix=True)
                else:
                    self.set_status("stale")
        elif status in ("waiting", "stopped", "denied", "unavailable", "stale"):
            self.set_status(status)
        elif status == "heartbeat":
            if self.fix is not None and now < self.deadline:
                self.update_heading(body, now)
        else:
            raise ValueError("Unknown phone event.")
        self.sequence = sequence
        self.last_contact = now

    def expire(self):
        now = time.monotonic()
        if self.status not in ("fix", "waiting") or self.last_contact is None:
            return
        if now - self.last_contact >= LIVE_LINK_SECONDS or (self.deadline is not None and now >= self.deadline):
            self.set_status("stale")
        elif self.heading_deadline is not None and now >= self.heading_deadline:
            self.update_heading({}, now)


class _LiveRequest(_PositionRequest):
    def accept(self, body):
        self.server.live_state.accept(body)

    def invalid(self):
        # A malformed request cannot change the last accepted position or its expiry.
        pass


@contextmanager
def live_phone_positions(on_update):
    """Deliver the latest state to a fast, thread-safe callback while this context is open."""
    prompt = "On the phone, tap Start sharing and allow location access. Keep the page visible."
    with _phone_page(_LiveRequest, "phone-position-live.html", prompt) as server:
        server.live_state = _LiveState(on_update)
        server.timeout = 0.25
        finished = threading.Event()

        def listen():
            while not finished.is_set():
                server.handle_request()
                server.live_state.expire()

        def reconnect():
            last_error = None
            while not finished.wait(USB_RETRY_SECONDS):
                contact = server.live_state.last_contact
                if contact is not None and time.monotonic() - contact < LIVE_LINK_SECONDS:
                    continue  # Recent browser traffic already proves that the tunnel is up.
                try:
                    server.tunnel.restore()
                    last_error = None
                except ValueError as error:
                    if str(error) != last_error:
                        last_error = str(error)
                        print(f"Waiting to restore phone USB connection: {error}", file=sys.stderr)

        worker = threading.Thread(target=listen, name="phone-position")
        monitor = threading.Thread(target=reconnect, name="phone-usb-reconnect")
        worker.start()
        try:
            monitor.start()
            try:
                yield server
            finally:
                finished.set()
                monitor.join()
        finally:
            finished.set()
            worker.join()
