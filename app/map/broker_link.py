"""Desktop Broker preferences and retry schedule. The Map VM owns the socket."""

import ipaddress
import json
import os
from pathlib import Path
import secrets
import stat
import tempfile
import time


def endpoint(host, port):
    try:
        address = ipaddress.IPv4Address(host.strip() if isinstance(host, str) else "")
        if address.is_unspecified or address.is_multicast or address.is_reserved:
            raise ValueError
    except ValueError:
        raise ValueError("brokerBadHost") from None
    if isinstance(port, str):
        port = port.strip()
        if not (port.isascii() and port.isdecimal() and len(port) <= 5):
            raise ValueError("brokerBadPort")
        port = int(port)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("brokerBadPort")
    return str(address), port


class BrokerLink:
    def __init__(self, directory):
        self.path = directory / "broker.json"
        self.host, self.port = "127.0.0.1", 8080
        self.status = "disabled"
        self.session = ""
        self.delay = 1
        self.invalid_profile = False
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
            with os.fdopen(fd, "rb") as source:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise ValueError
                data = source.read(1025)
            if len(data) > 1024:
                raise ValueError
            saved = json.loads(data)
            if (not isinstance(saved, dict) or set(saved) != {"host", "port", "enabled"}
                    or type(saved["enabled"]) is not bool or type(saved["port"]) is not int):
                raise ValueError
            self.host, self.port = endpoint(saved["host"], saved["port"])
            if saved["enabled"]:
                self.start()
        except FileNotFoundError:
            pass
        except (OSError, ValueError, RecursionError):
            self.invalid_profile = True

    def configure(self, enabled, host=None, port=None):
        host, port = endpoint(host, port) if enabled else (self.host, self.port)
        if not enabled:
            # Stop the active session even if this profile has become read-only.
            self.session = ""
            self.status = "disabled"
        record = {"host": host, "port": port, "enabled": enabled}
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.path.parent) as temp:
            staged = Path(temp) / "broker.json"
            staged.write_text(json.dumps(record), encoding="utf-8")
            os.replace(staged, self.path)
        self.host, self.port = host, port
        self.invalid_profile = False
        self.delay = 1
        if enabled:
            self.status = "connecting"
            self.start()

    def start(self):
        if self.status == "disabled":
            self.status = "connecting"
        self.session = secrets.token_hex(12)
        self.sequence = 1
        self.awaiting = True
        self.due = time.monotonic() + 3

    def failed(self):
        self.session = ""
        self.status = "retrying"
        self.due = time.monotonic() + self.delay
        self.delay = min(8, self.delay * 2)

    def tick(self):
        """Return true when Map needs a new snapshot, including a new probe."""
        if self.status == "disabled" or time.monotonic() < self.due:
            return False
        if not self.session:
            self.start()
        elif self.awaiting:
            self.failed()
        else:
            self.sequence += 1
            self.awaiting = True
            self.due = time.monotonic() + 3
        return True

    def receive(self, packet):
        if not self.session:
            return False
        if packet == f"broker.lost {self.session}".encode():
            self.failed()
            return True
        if self.awaiting and packet == f"broker.ok {self.session} {self.sequence}".encode():
            changed = self.status != "connected"
            self.status = "connected"
            self.delay = 1
            self.awaiting = False
            self.due = time.monotonic() + 5
            return changed
        return False

    def fields(self):
        fields = {"brokerStatus": self.status}
        if self.session:
            fields.update(brokerSession=self.session, brokerHost=self.host,
                          brokerPort=self.port, brokerProbe=self.sequence)
        return fields
