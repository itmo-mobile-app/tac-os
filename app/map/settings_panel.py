"""Settings screen for the logical 960x668 Map window."""

from functools import lru_cache
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


SCALE = 2
WIDTH, HEIGHT = 960, 668
INK = "#152e36"
MUTED = "#49616a"
LINE = "#b5c6c8"
ACCENT = "#006858"
PAPER = "#ffffff"
BACKDROP = "#f4f8f6"

FIELDS = {
    "file": (64, 158, 759, 201),
    "latMax": (64, 238, 461, 278),
    "latMin": (487, 238, 896, 278),
    "lonMin": (64, 308, 461, 348),
    "lonMax": (487, 308, 896, 348),
}
BUTTONS = {
    "close": (776, 23, 896, 68),
    "team": (348, 23, 459, 68),
    "network": (472, 23, 760, 68),
    "browse": (775, 158, 896, 201),
    "apply": (64, 364, 236, 405),
    "connect": (64, 550, 227, 593),
    "openPhone": (240, 550, 470, 593),
    "disconnect": (483, 550, 652, 593),
}
TEAM_BUTTONS = {"blue": (64, 264, 468, 386), "red": (492, 264, 896, 386)}
TEAM_COLORS = {"blue": "#245eaa", "red": "#b43f42"}
NETWORK_FIELDS = {
    "host": (64, 172, 679, 218),
    "port": (699, 172, 896, 218),
}
NETWORK_BUTTONS = {
    "close": BUTTONS["close"],
    "broker.connect": (64, 238, 247, 283),
    "broker.disconnect": (263, 238, 438, 283),
}
STATUS_COLORS = {"disabled": MUTED, "connecting": "#2363a3", "connected": ACCENT, "retrying": "#a45012"}
PARENT = (64, 90, 215, 132)
PREVIOUS = (64, 565, 206, 609)
NEXT = (223, 565, 364, 609)
ROW_Y, ROW_H, PAGE = 162, 42, 9


@lru_cache(maxsize=16)
def font(size, bold=False):
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    return ImageFont.truetype(name, size * SCALE)


def width(text, size=16, bold=False):
    return font(size, bold).getlength(text) / SCALE


def inside(box, x, y):
    left, top, right, bottom = box
    return left <= x < right and top <= y < bottom


def fit_count(text, available, size=16, from_end=False):
    low, high = 0, len(text)
    while low < high:
        n = (low + high + 1) // 2
        part = text[len(text) - n:] if from_end else text[:n]
        if width(part, size) <= available:
            low = n
        else:
            high = n - 1
    return low


def clipped(text, available, size=16, from_end=False):
    if width(text, size) <= available:
        return text
    n = fit_count(text, available - width("…", size), size, from_end)
    return "…" + text[len(text) - n:] if from_end else text[:n] + "…"


class SettingsPanel:
    def __init__(self, path, bounds):
        labels_path = Path(__file__).with_name("assets") / "settings-ru.json"
        self.labels = json.loads(labels_path.read_text(encoding="utf-8"))
        self.values = {"file": path, **{key: str(bounds[key]) for key in FIELDS if key != "file"}}
        self.values.update(host="", port="8080")
        self.network = False
        self.picking_team = False
        self.team_color = None
        self.broker_address = None
        self.broker_status = "disabled"
        self.focus = None
        self.cursor = 0
        self.selected = False
        self.directory = None
        self.entries = []
        self.page_start = 0
        self.phone_status = "disconnected"
        self.phone_url = ""
        self.feedback = ""
        self.failed = False
        self.dirty = True

    def show_message(self, message, *, failed=False):
        self.feedback, self.failed = message, failed
        self.dirty = True

    def team(self, color):
        self.team_color = color
        self.picking_team = color is None
        self.dirty = True

    def phone(self, status, url):
        if (self.phone_status, self.phone_url) != (status, url):
            self.phone_status, self.phone_url = status, url
            self.dirty = True

    def broker(self, host, port, status):
        address = (host, str(port))
        if (self.broker_address, self.broker_status) == (address, status):
            return
        # A retry can finish while the operator is editing another address.
        if self.broker_address is None or self.broker_address == (self.values["host"], self.values["port"]):
            self.values.update(host=host, port=str(port))
        self.broker_address, self.broker_status = address, status
        self.dirty = True

    @property
    def fields(self):
        return NETWORK_FIELDS if self.network else FIELDS

    def enabled(self, name):
        if name == "broker.disconnect":
            return self.broker_status != "disabled"
        if name == "connect":
            return not self.phone_url
        if name in ("openPhone", "disconnect"):
            return bool(self.phone_url)
        return True

    def select_directory(self, directory):
        try:
            entries = []
            for path in directory.iterdir():
                if path.is_dir():
                    entries.append((True, path))
                elif path.suffix.casefold() in (".png", ".jpg", ".jpeg") and path.is_file():
                    entries.append((False, path))
            entries.sort(key=lambda item: (not item[0], item[1].name.casefold()))
        except (OSError, ValueError) as error:
            self.show_message(str(error), failed=True)
            return
        self.directory, self.entries = directory, entries
        self.page_start = 0
        self.focus = "row:0" if entries else "parent"
        self.show_message("")

    def buttons(self):
        if self.picking_team:
            return [*TEAM_BUTTONS, "close"] if self.team_color else list(TEAM_BUTTONS)
        if self.directory is not None:
            rows = [f"row:{n}" for n in range(min(PAGE, len(self.entries) - self.page_start))]
            nav = (["previous"] if self.page_start else []) + (["next"] if self.page_start + PAGE < len(self.entries) else [])
            return ["close", "parent", *rows, *nav]
        if self.network:
            order = ("host", "port", "broker.connect", "broker.disconnect", "close")
        else:
            order = ("file", "browse", "latMax", "latMin", "lonMin", "lonMax", "apply",
                     "connect", "openPhone", "disconnect", "team", "network", "close")
        return [key for key in order if self.enabled(key)]

    def activate(self, name):
        self.dirty = True
        if self.picking_team:
            if name in TEAM_BUTTONS:
                return {"action": "team.select", "teamColor": name}
            if name == "close" and self.team_color:
                self.picking_team = False
                self.focus = "team"
                self.show_message("")
            return None
        if self.directory is not None:
            if name == "close":
                self.directory = None
                self.focus = "browse"
                self.show_message("")
            elif name == "parent":
                self.select_directory(self.directory.parent)
            elif name in ("previous", "next"):
                self.page_start += -PAGE if name == "previous" else PAGE
                self.focus = "row:0"
            elif name.startswith("row:"):
                directory, item = self.entries[self.page_start + int(name[4:])]
                if directory:
                    self.select_directory(item)
                else:
                    self.values["file"] = str(item)
                    self.directory = None
                    self.focus_field("file")
                    self.show_message("")
            return None
        if self.network:
            if name == "close":
                self.network = False
                self.focus = "network"
                self.show_message("")
            elif name == "broker.connect":
                return {"action": name, "host": self.values["host"].strip(), "port": self.values["port"].strip()}
            elif name == "broker.disconnect" and self.enabled(name):
                return {"action": name}
            return None
        if name == "team":
            self.picking_team = True
            self.focus = self.team_color
            self.show_message("")
        elif name == "network":
            self.network = True
            self.focus_field("host")
            self.selected = True
            self.show_message("")
        elif name == "browse":
            source = Path(self.values["file"]).expanduser()
            directory = source if source.is_dir() else source.parent
            self.select_directory(directory.resolve() if directory.is_dir() else Path.home())
        elif name == "apply":
            path = self.values["file"].strip()
            if not path:
                self.show_message(self.labels["needFile"], failed=True)
                return None
            try:
                bounds = {key: float(self.values[key].replace(",", ".")) for key in FIELDS if key != "file"}
                if not (-90 <= bounds["latMin"] < bounds["latMax"] <= 90 and
                        -180 <= bounds["lonMin"] < bounds["lonMax"] <= 180):
                    raise ValueError
            except ValueError:
                self.show_message(self.labels["badBounds"], failed=True)
                return None
            return {"action": "apply", "file": path, **bounds}
        elif name in BUTTONS and self.enabled(name):
            return {"action": name}
        return None

    def focus_field(self, name):
        self.focus = name
        self.cursor = len(self.values[name])
        self.selected = False
        self.dirty = True

    def text_range(self, name):
        text = self.values[name]
        available = self.fields[name][2] - self.fields[name][0] - 25
        if name != self.focus:
            return clipped(text, available, from_end=name == "file"), 0
        start = self.cursor - fit_count(text[:self.cursor], available, from_end=True)
        return text[start:start + fit_count(text[start:], available)], start

    def click(self, x, y):
        if self.picking_team:
            for key, rect in TEAM_BUTTONS.items():
                if inside(rect, x, y):
                    self.focus = key
                    return self.activate(key)
            if inside(BUTTONS["close"], x, y):
                return self.activate("close")
            return None
        if self.directory is not None:
            for name, box in (("close", BUTTONS["close"]), ("parent", PARENT), ("previous", PREVIOUS), ("next", NEXT)):
                if inside(box, x, y) and name in self.buttons():
                    return self.activate(name)
            n = (y - ROW_Y) // ROW_H
            if 64 <= x < 896 and 0 <= n < min(PAGE, len(self.entries) - self.page_start):
                return self.activate(f"row:{n}")
            return None
        for key, box in self.fields.items():
            if inside(box, x, y):
                if self.focus != key:
                    self.focus_field(key)
                else:
                    text, start = self.text_range(key)
                    self.cursor = start + fit_count(text, max(0, x - box[0] - 12))
                    self.selected = False
                    self.dirty = True
                return None
        buttons = NETWORK_BUTTONS if self.network else BUTTONS
        for key, box in buttons.items():
            if inside(box, x, y) and self.enabled(key):
                self.focus = key
                return self.activate(key)
        return None

    def edit(self, text):
        current = self.values[self.focus]
        start, end = (0, len(current)) if self.selected else (self.cursor, self.cursor)
        limit = 4096 if self.focus == "file" else 48
        insert = "".join(ch for ch in text if ch.isprintable())[:limit - (len(current) - end + start)]
        self.values[self.focus] = current[:start] + insert + current[end:]
        self.cursor = start + len(insert)
        self.selected = False
        self.show_message("")

    def event(self, event):
        kind = event.get("event")
        if kind == "pointer_click" and type(event.get("x")) is int and type(event.get("y")) is int:
            return self.click(event["x"], event["y"])
        if kind == "text_input" and self.focus in self.fields and isinstance(event.get("text"), str):
            self.edit(event["text"])
            return None
        if kind != "key_press":
            return None
        key = event.get("key")
        if key == "escape":
            return self.activate("close")
        if self.picking_team and key in ("left", "right"):
            self.focus = "blue" if key == "left" else "red"
            self.dirty = True
            return None
        if key in ("tab", "shift_tab"):
            order = self.buttons()
            offset = 1 if key == "tab" else -1
            index = order.index(self.focus) if self.focus in order else (-1 if offset > 0 else 0)
            self.focus = order[(index + offset) % len(order)]
            if self.focus in self.fields:
                self.focus_field(self.focus)
                self.selected = True
            self.dirty = True
        elif key == "enter":
            if self.focus in self.fields:
                return self.activate("broker.connect" if self.network else "apply")
            if self.focus in self.buttons():
                return self.activate(self.focus)
        elif self.focus in self.fields:
            value = self.values[self.focus]
            if key == "select_all":
                self.selected, self.cursor = True, len(value)
            elif key in ("left", "right", "home", "end"):
                if key == "home" or (key == "left" and self.selected):
                    self.cursor = 0
                elif key == "end" or (key == "right" and self.selected):
                    self.cursor = len(value)
                else:
                    self.cursor = max(0, min(len(value), self.cursor + (1 if key == "right" else -1)))
                self.selected = False
            elif key in ("backspace", "delete"):
                if self.selected:
                    self.edit("")
                elif key == "backspace" and self.cursor:
                    self.values[self.focus] = value[:self.cursor - 1] + value[self.cursor:]
                    self.cursor -= 1
                elif key == "delete":
                    self.values[self.focus] = value[:self.cursor] + value[self.cursor + 1:]
                self.show_message("")
            self.dirty = True
        return None

    def render(self, destination):
        image = Image.new("RGB", (WIDTH * SCALE, HEIGHT * SCALE), BACKDROP)
        canvas = ImageDraw.Draw(image)

        def box(rect, fill, outline=None, radius=6):
            canvas.rounded_rectangle(tuple(v * SCALE for v in rect), radius * SCALE, fill,
                                     outline=outline, width=SCALE)
        def label(x, y, text, size=16, color=INK, bold=False):
            canvas.text((x * SCALE, y * SCALE), text, fill=color, font=font(size, bold), anchor="lt")
        status_color = STATUS_COLORS[self.broker_status]
        status = self.labels["brokerStatus"][self.broker_status]
        def dot(x, y, color=status_color):
            canvas.ellipse(((x - 6) * SCALE, (y - 6) * SCALE, (x + 6) * SCALE, (y + 6) * SCALE), fill=color)
        def button(key, rect, caption=None, primary=False, enabled=True):
            left, top, right, bottom = rect
            active = self.focus == key
            box(rect, ACCENT if primary else PAPER if enabled else BACKDROP, ACCENT if active else LINE)
            if key == "team" and self.team_color:
                dot(364, 45, TEAM_COLORS[self.team_color])
                label(378, 39, self.labels["team"], 15)
            elif key == "network":
                dot(493, 45)
                label(510, 39, self.labels[key], 15, bold=True)
                label(567, 39, status, 15, status_color)
                canvas.line([(738 * SCALE, 40 * SCALE), (743 * SCALE, 45 * SCALE), (738 * SCALE, 50 * SCALE)],
                            fill=MUTED, width=2 * SCALE)
            else:
                text = self.labels[caption or key]
                color = PAPER if primary else INK if enabled else MUTED
                canvas.text(((left + right) * SCALE // 2, (top + bottom) * SCALE // 2), text,
                            fill=color, font=font(15, primary), anchor="mm")
            if active:
                box((left + 3, top + 3, right - 3, bottom - 3), None, PAPER if primary else ACCENT)
        def message(top):
            remaining = self.feedback.strip()
            for index in range(3):
                if not remaining:
                    break
                n = fit_count(remaining, 825, 14)
                if n < len(remaining) and " " in remaining[:n]:
                    n = remaining.rfind(" ", 0, n) + 1
                line, remaining = remaining[:n].rstrip(), remaining[n:].lstrip()
                if index == 2 and remaining:
                    line = clipped(line + "…", 825, 14)
                label(64, top + index * 17, line, 14, "#9d312d" if self.failed else ACCENT)

        canvas.rectangle((0, 0, WIDTH * SCALE, 84 * SCALE), fill=PAPER)
        if self.picking_team:
            title, close = "teamTitle", "previous" if self.team_color else None
        elif self.directory is not None:
            title, close = "chooseImage", "cancel"
        elif self.network:
            title, close = "networkTitle", "previous"
        else:
            title, close = "title", "close"
            button("team", BUTTONS["team"])
            button("network", BUTTONS["network"])
        label(64, 35, self.labels[title], 27, bold=True)
        if close:
            button("close", BUTTONS["close"], close)
        if self.picking_team:
            label(64, 147, self.labels["chooseTeam"], 24, bold=True)
            label(64, 196, self.labels["teamHint"], color=MUTED)
            for key, rect in TEAM_BUTTONS.items():
                left, top, right, bottom = rect
                box(rect, TEAM_COLORS[key], radius=12)
                if self.focus == key:
                    box((left + 5, top + 5, right - 5, bottom - 5), None, PAPER, radius=8)
                canvas.text(((left + right) * SCALE // 2, (top + bottom) * SCALE // 2), self.labels[key],
                            fill=PAPER, font=font(24, True), anchor="mm")
                if self.team_color == key:
                    canvas.text(((left + right) * SCALE // 2, 360 * SCALE), self.labels["teamCurrent"],
                                fill=PAPER, font=font(14), anchor="mm")
            label(64, 438, self.labels["teamPrivate"], color=MUTED)
            message(491)
        elif self.directory is not None:
            button("parent", PARENT)
            label(235, 103, clipped(str(self.directory), 660, from_end=True))
            for n, (is_dir, path) in enumerate(self.entries[self.page_start:self.page_start + PAGE]):
                y = ROW_Y + n * ROW_H
                box((64, y, 896, y + ROW_H - 2), PAPER, ACCENT if self.focus == f"row:{n}" else LINE)
                label(79, y + 12, clipped(path.name + ("/" if is_dir else ""), 780))
            if not self.entries:
                label(64, ROW_Y + 12, self.labels["empty"], color=MUTED)
            if self.page_start:
                button("previous", PREVIOUS)
            if self.page_start + PAGE < len(self.entries):
                button("next", NEXT)
            message(617)
        else:
            label(64, 99, self.labels["brokerTitle" if self.network else "background"], 21, bold=True)
            for key, rect in self.fields.items():
                left, top, right, bottom = rect
                label(left, top - 21, self.labels[key], 14, MUTED)
                box(rect, PAPER, ACCENT if self.focus == key else LINE)
                text, start = self.text_range(key)
                if self.focus == key and self.selected and text:
                    box((left + 10, top + 5, left + 14 + width(text), bottom - 5), "#c7e9dd", radius=1)
                label(left + 12, top + 12, text)
                if self.focus == key and not self.selected:
                    cursor = (left + 12 + width(text[:self.cursor - start])) * SCALE
                    canvas.line((cursor, (top + 8) * SCALE, cursor, (bottom - 8) * SCALE), fill=ACCENT, width=SCALE)

        if self.network:
            button("broker.connect", NETWORK_BUTTONS["broker.connect"], "connect", primary=True)
            button("broker.disconnect", NETWORK_BUTTONS["broker.disconnect"], "disconnect",
                   enabled=self.enabled("broker.disconnect"))
            box((64, 321, 896, 420), PAPER, LINE, radius=10)
            dot(94, 358)
            label(115, 349, self.labels["broker"], 17, bold=True)
            label(205, 349, status, 17, status_color, bold=True)
            if self.broker_address and self.broker_address[0]:
                host, port = self.broker_address
                endpoint = clipped(f"{host}:{port}", 335, 15)
                label(873 - width(endpoint, 15), 350, endpoint, 15, MUTED)
            label(115, 383, self.labels["noRetry" if self.broker_status == "disabled" else "autoRetry"], 15, MUTED)
            label(64, 456, self.labels["saveAddress"], color=MUTED)
            label(64, 487, self.labels["stopRetry"], color=MUTED)
            canvas.line((64 * SCALE, 535 * SCALE, 896 * SCALE, 535 * SCALE), fill=LINE, width=SCALE)
            label(64, 561, self.labels["privacy"], color=ACCENT, bold=True)
            message(606)
        elif self.directory is None and not self.picking_team:
            button("browse", BUTTONS["browse"])
            button("apply", BUTTONS["apply"], primary=True)
            canvas.line((64 * SCALE, 425 * SCALE, 896 * SCALE, 425 * SCALE), fill=LINE, width=SCALE)
            label(64, 449, self.labels["phone"], 21, bold=True)
            label(64, 491, self.labels.get(self.phone_status, self.phone_status), color=MUTED)
            if self.phone_url:
                label(64, 518, self.phone_url, 15, ACCENT)
            for action in ("connect", "openPhone", "disconnect"):
                button(action, BUTTONS[action], enabled=self.enabled(action))
            message(606)

        staged = destination.with_suffix(".tmp")
        image.save(staged, format="PNG", compress_level=1)
        staged.replace(destination)
        self.dirty = False
