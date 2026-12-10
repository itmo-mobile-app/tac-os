"""Transient navigation for a north-up desktop map, in logical window pixels."""

import json
import math


WIDTH, HEIGHT = 960, 640
SCALES = (1, 1.25, 1.5, 2, 3, 4, 6, 8)


class Viewport:
    def __init__(self):
        self.level = self.left = self.top = 0

    def handle(self, packet):
        old = self.level, self.left, self.top
        x, y = WIDTH // 2, HEIGHT // 2
        if packet == b"map.fit":
            self.level = self.left = self.top = 0
            return self.level != old[0]
        if packet in (b"map.in", b"map.out"):
            step = 1 if packet == b"map.in" else -1
        else:
            try:
                event = json.loads(packet)
                x, y, dy = event["x"], event["y"], event["dy"]
                if not all(type(v) is int for v in (x, y, dy)) or not (0 <= x < WIDTH and 0 <= y < HEIGHT):
                    return False
                if event["event"] == "pointer_drag" and type(event.get("dx")) is int:
                    self.left -= event["dx"]
                    self.top -= dy
                    step = 0
                elif event["event"] == "pointer_wheel" and dy in (-1, 1):
                    step = dy
                else:
                    return False
            except (KeyError, TypeError, ValueError, RecursionError):
                return False
        self.level = max(0, min(len(SCALES) - 1, self.level + step))
        scale = SCALES[self.level]
        # Keep the source pixel under the pointer stationary during zoom.
        ratio = scale / SCALES[old[0]]
        self.left = max(0, min(round(WIDTH * (scale - 1)), round((self.left + x) * ratio) - x))
        self.top = max(0, min(round(HEIGHT * (scale - 1)), round((self.top + y) * ratio) - y))
        return old != (self.level, self.left, self.top)

    def view(self, background, position):
        view = background.copy()
        width = round(WIDTH * SCALES[self.level])
        height = round(HEIGHT * SCALES[self.level])
        south, north = background["latMin"], background["latMax"]
        west, east = background["lonMin"], background["lonMax"]
        lon_step = (east - west) / width
        lat_step = (north - south) / height
        if self.level:
            view.update(imageX=-self.left, imageY=-self.top, imageWidth=width, imageHeight=height,
                        lonMin=west + self.left * lon_step, lonMax=east - (width - WIDTH - self.left) * lon_step,
                        latMax=north - self.top * lat_step, latMin=south + (height - HEIGHT - self.top) * lat_step)
            if view["latMin"] >= view["latMax"] or view["lonMin"] >= view["lonMax"]:
                # Extreme subpixel bounds cannot be represented at this zoom.
                self.level = self.left = self.top = 0
                return self.view(background, position)
            if "latitude" in position:
                lat, lon = position["latitude"], position["longitude"]
                if (south <= lat <= north and west <= lon <= east
                        and not (view["latMin"] <= lat <= view["latMax"] and view["lonMin"] <= lon <= view["lonMax"])):
                    view["outsideView"] = True
        if position.get("status") in ("fix", "phone") and position["accuracyM"] > 0:
            # Approximate local meters per degree. Cap extreme radii well
            # beyond the viewport before converting to the WM's integer units.
            meters = position["accuracyM"]
            cosine = math.cos(math.radians(position["latitude"]))
            view["accuracyX"] = round(min(65536, meters / max(1e-10, lon_step * 111320 * cosine)))
            view["accuracyY"] = round(min(65536, meters / max(1e-10, lat_step * 111320)))
        return view
