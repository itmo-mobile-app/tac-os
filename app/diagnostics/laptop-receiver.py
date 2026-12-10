"""List receiver candidates visible to this Linux guest and optionally check gpsd fix status."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys


def inventory():
    devices = Path("/dev")
    iio = Path("/sys/bus/iio/devices")
    groups = {
        "GNSS device nodes": devices.glob("gnss[0-9]*"),
        "USB serial candidates": [*devices.glob("ttyUSB[0-9]*"), *devices.glob("ttyACM[0-9]*")],
        "IIO magnetometer candidates": (p for p in iio.glob("iio:device*")
                                        if any(p.glob("in_magn_*"))),
    }
    for label, paths in groups.items():
        print(f"{label}: {', '.join(sorted(str(p) for p in paths)) or 'none visible'}")


def check_receiver(device):
    path = Path(device)
    resolved = path.resolve()
    if not path.is_relative_to("/dev") or not resolved.is_relative_to("/dev") or not resolved.is_char_device():
        raise ValueError("select an existing local character device under /dev")
    # Select the same local receiver in gpsd and in the returned reports.
    # A serial adapter by itself gives no evidence of a satellite fix.
    try:
        result = subprocess.run(
            ["gpspipe", "-w", "-x", "5", "-n", "32", f"127.0.0.1:2947:{path}"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=7, check=True,
        )
    except FileNotFoundError:
        raise ValueError("gpspipe is unavailable in the guest (package gpsd-clients)") from None
    except subprocess.TimeoutExpired:
        raise ValueError("local gpsd did not respond in time") from None
    except (OSError, subprocess.CalledProcessError):
        raise ValueError("could not check the receiver through local gpsd") from None

    now = datetime.now(timezone.utc)
    ready = False
    for line in result.stdout.splitlines():
        try:
            msg = json.loads(line)
        except (UnicodeDecodeError, ValueError):
            continue
        if not isinstance(msg, dict):
            continue
        if msg.get("class") == "ERROR":
            raise ValueError("local gpsd rejected the receiver request")
        kind = msg.get("class")
        if kind not in ("TPV", "DEVICE"):
            continue
        name = msg.get("device") if kind == "TPV" else msg.get("path")
        if not isinstance(name, str) or not name.startswith("/dev/") or Path(name).resolve() != resolved:
            continue
        if kind == "DEVICE":
            if not msg.get("activated"):
                ready = False
            continue
        ready = False
        if msg.get("mode") not in (2, 3) or not isinstance(msg.get("time"), str):
            continue
        try:
            timestamp = datetime.fromisoformat(msg["time"].replace("Z", "+00:00"))
            if timestamp.tzinfo is not None:
                ready = -2 <= (now - timestamp).total_seconds() <= 15
        except ValueError:
            continue
    if not ready:
        raise ValueError("no recent 2D or 3D fix confirmed for the selected receiver")
    print("Local gpsd reports a recent 2D or 3D fix for the selected receiver.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gpsd-device", metavar="/dev/DEVICE",
                        help="check a receiver managed by the guest's local gpsd")
    args = parser.parse_args()
    inventory()
    if args.gpsd_device:
        try:
            check_receiver(args.gpsd_device)
        except (OSError, ValueError) as error:
            print(f"Receiver check: {error}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
