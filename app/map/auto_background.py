"""Opt-in, single-flight Static API background refresh for live phone fixes."""

from dataclasses import dataclass
import io
import math
import os
from pathlib import Path
import queue
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request


RADIUS = 6378137.0
ECCENTRICITY = math.sqrt(0.0066943799901413165)  # WGS84, EPSG:3395
SIZE = (650, 450)
NOTICE_HEIGHT = 30
OUTPUT = (960, 640)
MAX_RESPONSE = 3 << 20
RETRY_SECONDS = 60.0
BOUND_KEYS = ("latMin", "latMax", "lonMin", "lonMax")
ENDPOINT = "https://static-maps.yandex.ru/v1"


class BackgroundError(ValueError):
    """A diagnostic safe to log: never includes the request URL or API key."""


def project(latitude, longitude):
    if not (math.isfinite(latitude) and math.isfinite(longitude) and
            -85 <= latitude <= 85 and -180 <= longitude <= 180):
        raise BackgroundError("automatic maps require latitude within [-85, 85] and longitude within [-180, 180]")
    phi = math.radians(latitude)
    sine = math.sin(phi)
    return (RADIUS * math.radians(longitude),
            RADIUS * (math.atanh(sine) - ECCENTRICITY * math.atanh(ECCENTRICITY * sine)))


def unproject(x, y):
    t = math.exp(-y / RADIUS)
    phi = math.pi / 2 - 2 * math.atan(t)
    for _ in range(12):
        ratio = (1 - ECCENTRICITY * math.sin(phi)) / (1 + ECCENTRICITY * math.sin(phi))
        phi = math.pi / 2 - 2 * math.atan(t * ratio ** (ECCENTRICITY / 2))
    return math.degrees(phi), math.degrees(x / RADIUS)


def local_scale(latitude):
    phi = math.radians(latitude)
    return math.sqrt(1 - ECCENTRICITY ** 2 * math.sin(phi) ** 2) / math.cos(phi)


def ground_span(view):
    west, south = project(view["latMin"], view["lonMin"])
    east, north = project(view["latMax"], view["lonMax"])
    if not (east > west and north > south):
        raise BackgroundError("automatic map bounds must form a nonempty north-up rectangle")
    scale = local_scale((view["latMin"] + view["latMax"]) / 2)
    return (east - west) / scale, (north - south) / scale


def contains(view, latitude, longitude):
    return (view["latMin"] <= latitude <= view["latMax"] and
            view["lonMin"] <= longitude <= view["lonMax"])


@dataclass(frozen=True)
class MapPlan:
    latitude: float
    longitude: float
    request_latitude: float
    zoom: int
    resolution: float
    bounds: dict
    crop: tuple


def make_plan(view, latitude, longitude):
    center_x, center_y = project(latitude, longitude)
    width, height = ground_span(view)
    # EPSG:3395 units are projected metres. Correct their local scale so moving
    # to another latitude retains the original approximate ground footprint.
    width *= local_scale(latitude)
    height *= local_scale(latitude)
    required_resolution = max(width / SIZE[0], height / (SIZE[1] - NOTICE_HEIGHT))
    zoom = min(21, math.floor(math.log2(2 * math.pi * RADIUS / (256 * required_resolution))))
    if zoom < 0:
        raise BackgroundError("map coverage is too large for Static API")
    resolution = 2 * math.pi * RADIUS / (256 * 2 ** zoom)
    south, west = unproject(center_x - width / 2, center_y - height / 2)
    north, east = unproject(center_x + width / 2, center_y + height / 2)
    if not (-85 <= south < north <= 85 and -180 <= west < east <= 180):
        raise BackgroundError("automatic map would cross the supported latitude or antimeridian limit")
    # Keep the geographic crop above the provider's bottom notice strip. Bias
    # the API center south; the final geographic footprint is centered on GPS.
    request_latitude, _ = unproject(center_x, center_y - NOTICE_HEIGHT * resolution / 2)
    cy = (SIZE[1] - NOTICE_HEIGHT) / 2
    crop = (SIZE[0] / 2 - width / (2 * resolution), cy - height / (2 * resolution),
            SIZE[0] / 2 + width / (2 * resolution), cy + height / (2 * resolution))
    return MapPlan(latitude, longitude, request_latitude, zoom, resolution,
                   dict(latMin=south, latMax=north, lonMin=west, lonMax=east), crop)


def fetch_map(plan):
    key = os.environ.get("YANDEX_STATIC_API_KEY", "").strip()
    if not key:
        raise BackgroundError("set YANDEX_STATIC_API_KEY to enable Static API downloads")
    query = urllib.parse.urlencode({"apikey": key, "ll": f"{plan.longitude:.12f},{plan.request_latitude:.12f}",
                                   "z": plan.zoom, "size": f"{SIZE[0]},{SIZE[1]}",
                                   "lang": "ru_RU", "maptype": "map"})
    request = urllib.request.Request(ENDPOINT + "?" + query, headers={"User-Agent": "tac-os-map/1"})
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            if response.status != 200 or response.headers.get("Content-Type", "").split(";")[0].strip().lower() != "image/png":
                raise BackgroundError("Static API returned a non-PNG response")
            payload = bytearray()
            deadline = time.monotonic() + 20
            while True:
                chunk = response.read1(min(65536, MAX_RESPONSE + 1 - len(payload)))
                payload.extend(chunk)
                if len(payload) > MAX_RESPONSE or time.monotonic() > deadline:
                    raise BackgroundError("Static API response exceeds the size or time limit")
                if not chunk:
                    return bytes(payload)
    except urllib.error.HTTPError as error:
        raise BackgroundError(f"Static API HTTP error {error.code}") from None
    except (OSError, ValueError) as error:
        if isinstance(error, BackgroundError):
            raise
        raise BackgroundError("Static API network request failed") from None


def prepare_map(payload, plan):
    from PIL import Image

    if len(payload) > MAX_RESPONSE:
        raise BackgroundError("Static API PNG exceeds 3 MiB")
    try:
        with Image.open(io.BytesIO(payload), formats=["PNG"]) as original:
            if original.size != SIZE or getattr(original, "n_frames", 1) != 1:
                raise BackgroundError("Static API PNG has unexpected dimensions or frames")
            original.verify()
        with Image.open(io.BytesIO(payload), formats=["PNG"]) as original:
            original.load()
            source = original.convert("RGB")
        if not payload.endswith(b"\0\0\0\0IEND\xaeB`\x82"):
            raise BackgroundError("Static API PNG is incomplete")
    except (OSError, SyntaxError, EOFError, Image.DecompressionBombError) as error:
        raise BackgroundError("Static API returned an invalid PNG") from error

    # Existing .tc projection is linear in latitude. Rectify the Mercator raster
    # in 64 narrow bands rather than passing incorrect lat/lon bounds to Map.
    _, request_y = project(plan.request_latitude, plan.longitude)
    source_top = request_y + SIZE[1] * plan.resolution / 2
    mesh = []
    left, _, right, _ = plan.crop
    for top in range(0, OUTPUT[1], 10):
        bottom = top + 10
        lat_top = plan.bounds["latMax"] - (plan.bounds["latMax"] - plan.bounds["latMin"]) * top / OUTPUT[1]
        lat_bottom = plan.bounds["latMax"] - (plan.bounds["latMax"] - plan.bounds["latMin"]) * bottom / OUTPUT[1]
        y_top = (source_top - project(lat_top, plan.longitude)[1]) / plan.resolution
        y_bottom = (source_top - project(lat_bottom, plan.longitude)[1]) / plan.resolution
        mesh.append(((0, top, OUTPUT[0], bottom), (left, y_top, left, y_bottom, right, y_bottom, right, y_top)))
    image = source.transform(OUTPUT, Image.Transform.MESH, mesh, Image.Resampling.BICUBIC)
    # Crop the geographic content, not away the attribution. Retain the complete
    # provider notice band, visibly composited over the bottom of the map.
    notice = source.crop((0, SIZE[1] - NOTICE_HEIGHT, SIZE[0], SIZE[1]))
    height = round(NOTICE_HEIGHT * OUTPUT[0] / SIZE[0])
    notice = notice.resize((OUTPUT[0], height), Image.Resampling.LANCZOS)
    image.paste(notice, (0, OUTPUT[1] - height))
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


class AutoBackground:
    def __init__(self, *, fetch=None, clock=time.monotonic, warn=None):
        self.fetch, self.clock = fetch or fetch_map, clock
        self.warn = warn or (lambda message: print("auto-background: " + message, file=sys.stderr))
        self.results = queue.Queue(maxsize=1)
        self.running = False
        self.closed = False
        self.retry_at = 0.0

    def fail(self, message):
        self.retry_at = self.clock() + RETRY_SECONDS
        self.warn(message + "; previous background retained; retry no sooner than 60 seconds")

    def tick(self, background, position):
        if self.closed:
            return False
        basis = tuple(background.view[key] for key in ("image", *BOUND_KEYS))
        try:
            old_basis, plan, payload, error = self.results.get_nowait()
        except queue.Empty:
            pass
        else:
            self.running = False
            if error is not None:
                self.fail(error)
            elif (old_basis == basis and position.get("status") == "fix" and
                  not contains(background.view, position["latitude"], position["longitude"]) and
                  contains(plan.bounds, position["latitude"], position["longitude"])):
                try:
                    with tempfile.TemporaryDirectory(prefix="tac-auto-background-") as temporary:
                        source = Path(temporary) / "yandex-map.png"
                        source.write_bytes(payload)
                        background.apply({"file": str(source), **plan.bounds}, position)
                    return True
                except (OSError, ValueError):
                    self.fail("could not save the downloaded background")
            # Ignore a response superseded by a manual selection or newer fix.
        if self.running or self.clock() < self.retry_at or position.get("status") != "fix":
            return False
        latitude, longitude = position.get("latitude"), position.get("longitude")
        if type(latitude) not in (int, float) or type(longitude) not in (int, float):
            return False
        if contains(background.view, latitude, longitude):
            return False
        try:
            plan = make_plan(background.view, latitude, longitude)
        except (ValueError, OverflowError):
            self.fail("current coverage or phone position is unsupported by Static API")
            return False
        self.running = True
        threading.Thread(target=self.download, args=(basis, plan), daemon=True,
                         name="map-auto-background").start()
        return False

    def download(self, basis, plan):
        payload, error = None, None
        try:
            payload = prepare_map(self.fetch(plan), plan)
        except BackgroundError as failure:
            error = str(failure)
        except Exception:
            # Do not expose a URL, key, response body or phone coordinates.
            error = "Static API download or image decoding failed"
        if not self.closed:
            self.results.put_nowait((basis, plan, payload, error))

    def close(self):
        self.closed = True  # Daemon worker has bounded I/O and never writes profiles.
