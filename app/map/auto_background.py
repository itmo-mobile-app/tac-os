"""Opt-in background that follows the live phone fix (#192).

When the phone leaves the local background, the desktop session downloads a Yandex static map
around it at the same scale and applies it like a manual selection.
"""

from collections import deque
import http.client
import io
import math
from pathlib import Path
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request


URL = "https://static-maps.yandex.ru/1.x/"
# Yandex maps use the WGS84 ellipsoid in EPSG:3395 (elliptical Mercator), not EPSG:3857.
RADIUS, ECCENTRICITY = 6378137.0, 0.0818191908426
REQUEST = (650, 450)  # the Static API v1 maximum
# A 600x400 (3:2) crop that keeps the Yandex logo and copyright in the bottom right corner.
CROP = (50, 50, 650, 450)
ZOOMS = range(0, 22)
MAX_BYTES = 2 << 20
TIMEOUT_SECONDS = 10
RETRY_SECONDS = 60


def _world(zoom):
    return 256 * 2 ** zoom


def _x(lon, zoom):
    return (lon + 180) / 360 * _world(zoom)


def _lon(x, zoom):
    return x / _world(zoom) * 360 - 180


def _y(lat, zoom):
    phi = math.radians(lat)
    e = ECCENTRICITY * math.sin(phi)
    mercator = math.log(math.tan(math.pi / 4 + phi / 2) * ((1 - e) / (1 + e)) ** (ECCENTRICITY / 2))
    return (0.5 - mercator / (2 * math.pi)) * _world(zoom)


def _lat(y, zoom):
    t = math.exp((y / _world(zoom) - 0.5) * 2 * math.pi)
    phi = math.pi / 2 - 2 * math.atan(t)
    for _ in range(20):
        e = ECCENTRICITY * math.sin(phi)
        phi = math.pi / 2 - 2 * math.atan(t * ((1 - e) / (1 + e)) ** (ECCENTRICITY / 2))
    return math.degrees(phi)


def zoom_for(bounds):
    """The zoom whose 600-pixel crop is closest to the background's east-west span."""
    span = bounds["lonMax"] - bounds["lonMin"]
    width = CROP[2] - CROP[0]
    zoom = round(math.log2(width * 360 / (256 * span)))
    return min(max(zoom, ZOOMS.start), ZOOMS.stop - 1)


def plan(latitude, longitude, zoom):
    """The request center and the crop's WGS84 bounds for a crop centered on the point."""
    x, y = _x(longitude, zoom), _y(latitude, zoom)
    left, top = x - (CROP[0] + CROP[2]) / 2, y - (CROP[1] + CROP[3]) / 2
    bounds = {"latMin": _lat(top + CROP[3], zoom), "latMax": _lat(top + CROP[1], zoom),
              "lonMin": _lon(left + CROP[0], zoom), "lonMax": _lon(left + CROP[2], zoom)}
    if not (-85 < bounds["latMin"] < bounds["latMax"] < 85 and -180 <= bounds["lonMin"] < bounds["lonMax"] <= 180):
        raise ValueError("The phone is too close to a pole or the antimeridian for an automatic map.")
    return (_lat(top + REQUEST[1] / 2, zoom), _lon(left + REQUEST[0] / 2, zoom)), bounds


def download(latitude, longitude, zoom):
    """Return a 600x400 PNG centered on the point and its bounds."""
    try:
        from PIL import Image
    except ImportError as error:
        raise ValueError("Automatic backgrounds require Pillow (install Pillow==12.1.1)") from error
    (lat, lon), bounds = plan(latitude, longitude, zoom)
    query = urllib.parse.urlencode({"ll": f"{lon:.9f},{lat:.9f}", "z": zoom, "l": "map",
                                    "size": f"{REQUEST[0]},{REQUEST[1]}", "lang": "ru_RU"})
    try:
        with urllib.request.urlopen(f"{URL}?{query}", timeout=TIMEOUT_SECONDS) as response:
            data = response.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as error:
        raise ValueError(f"Yandex static map request failed (HTTP {error.code})") from error
    except (OSError, http.client.HTTPException) as error:
        raise ValueError(f"Yandex static map request failed: {error}") from error
    if len(data) > MAX_BYTES:
        raise ValueError("Yandex static map exceeds 2 MiB")
    try:
        with Image.open(io.BytesIO(data), formats=["PNG", "JPEG", "GIF"]) as image:
            if image.size != REQUEST:
                raise ValueError(f"Yandex returned a {image.width}x{image.height} map, expected 650x450")
            crop = image.convert("RGBA").crop(CROP)
    except (Image.DecompressionBombError, SyntaxError, EOFError, OSError) as error:
        raise ValueError(f"Yandex returned an unreadable map: {error}") from error
    png = io.BytesIO()
    crop.save(png, format="PNG")
    return png.getvalue(), bounds


def inside(bounds, latitude, longitude):
    return (bounds["latMin"] <= latitude <= bounds["latMax"]
            and bounds["lonMin"] <= longitude <= bounds["lonMax"])


class AutoBackground:
    """Downloads one map at a time in the background; the session applies the result."""

    def __init__(self, directory, fetch=download, clock=time.monotonic):
        self.source = Path(directory) / "auto-background.png"
        self.fetch, self.clock = fetch, clock
        self.results = deque(maxlen=1)
        self.thread = None
        self.retry_at = None

    def check(self, bounds, position):
        """Start a download when a live phone fix lies outside the background."""
        if position.get("status") != "fix" or (self.thread is not None and self.thread.is_alive()):
            return False
        if self.results or (self.retry_at is not None and self.clock() < self.retry_at):
            return False
        latitude, longitude = position["latitude"], position["longitude"]
        if inside(bounds, latitude, longitude):
            return False
        zoom = zoom_for(bounds)

        def run():
            try:
                self.results.append(self.fetch(latitude, longitude, zoom))
            except ValueError as error:
                self.results.append(error)

        self.thread = threading.Thread(target=run, name="tacos-auto-background", daemon=True)
        self.thread.start()
        return True

    def take(self):
        """The finished download as an `apply` selection, or None. Writes the PNG to the profile."""
        if not self.results:
            return None
        result = self.results.pop()
        try:
            if isinstance(result, Exception):
                raise result
            png, bounds = result
            self.source.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            staged = self.source.with_suffix(".tmp")
            staged.write_bytes(png)
            staged.replace(self.source)
        except (OSError, ValueError) as error:
            self.failed(error)
            return None
        self.retry_at = None
        return {"file": str(self.source), **bounds}

    def failed(self, error):
        """Keep the current background and wait before the next attempt."""
        self.retry_at = self.clock() + RETRY_SECONDS
        print(f"Map: automatic background unavailable, retrying in {RETRY_SECONDS} s: {error}", file=sys.stderr)
