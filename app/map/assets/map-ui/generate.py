"""Regenerate Map's bitmap labels and local camera controls."""
from pathlib import Path
import json
import math
import struct
import zlib

from PIL import Image, ImageDraw, ImageFont

# Five columns, seven rows. Assets are rendered by WM's existing DRAW_IMAGE.
FONT = {
    '0': ['01110','10001','10011','10101','11001','10001','01110'],
    '1': ['00100','01100','00100','00100','00100','00100','01110'],
    '2': ['01110','10001','00001','00010','00100','01000','11111'],
    '3': ['11110','00001','00001','01110','00001','00001','11110'],
    '4': ['00010','00110','01010','10010','11111','00010','00010'],
    '5': ['11111','10000','10000','11110','00001','00001','11110'],
    '6': ['01110','10000','10000','11110','10001','10001','01110'],
    '7': ['11111','00001','00010','00100','01000','01000','01000'],
    '8': ['01110','10001','10001','01110','10001','10001','01110'],
    '9': ['01110','10001','10001','01111','00001','00001','01110'],
    'A': ['01110','10001','10001','11111','10001','10001','10001'],
    'B': ['11110','10001','10001','11110','10001','10001','11110'],
    'C': ['01111','10000','10000','10000','10000','10000','01111'],
    'D': ['11110','10001','10001','10001','10001','10001','11110'],
    'E': ['11111','10000','10000','11110','10000','10000','11111'],
    'F': ['11111','10000','10000','11110','10000','10000','10000'],
    'G': ['01111','10000','10000','10111','10001','10001','01111'],
    'H': ['10001','10001','10001','11111','10001','10001','10001'],
    'I': ['01110','00100','00100','00100','00100','00100','01110'],
    'K': ['10001','10010','10100','11000','10100','10010','10001'],
    'L': ['10000','10000','10000','10000','10000','10000','11111'],
    'M': ['10001','11011','10101','10101','10001','10001','10001'],
    'N': ['10001','11001','10101','10011','10001','10001','10001'],
    'O': ['01110','10001','10001','10001','10001','10001','01110'],
    'P': ['11110','10001','10001','11110','10000','10000','10000'],
    'R': ['11110','10001','10001','11110','10100','10010','10001'],
    'S': ['01111','10000','10000','01110','00001','00001','11110'],
    'T': ['11111','00100','00100','00100','00100','00100','00100'],
    'U': ['10001','10001','10001','10001','10001','10001','01110'],
    'V': ['10001','10001','10001','10001','10001','01010','00100'],
    'W': ['10001','10001','10001','10101','10101','10101','01010'],
    'X': ['10001','10001','01010','00100','01010','10001','10001'],
    'Y': ['10001','10001','01010','00100','00100','00100','00100'],
    '%': ['11001','11010','00010','00100','01000','01011','10011'],
    '+': ['00000','00100','00100','11111','00100','00100','00000'],
    '=': ['00000','00000','11111','00000','11111','00000','00000'],
    '?': ['01110','10001','00001','00010','00100','00000','00100'],
    ' ': ['00000'] * 7,
}


def png(path, lines, background=(250, 250, 246), foreground=(25, 32, 38)):
    width = max(len(s) for s in lines) * 12 + 4
    height = len(lines) * 18 + 4
    rows = [bytearray(background * width) for _ in range(height)]
    for line, text in enumerate(lines):
        for col, char in enumerate(text):
            for y, row in enumerate(FONT[char]):
                for x, bit in enumerate(row):
                    if bit == '1':
                        for dy in range(2):
                            for dx in range(2):
                                px, py = 2 + col * 12 + x * 2 + dx, 2 + line * 18 + y * 2 + dy
                                rows[py][px * 3:px * 3 + 3] = bytes(foreground)
    write_png(path, width, height, rows, 2)


def write_png(path, width, height, rows, color_type):
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    raw = b''.join(b'\0' + row for row in rows)
    path.write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, color_type, 0, 0, 0))
                     + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))


def settings_gear(path):
    # Supersample the rounded tile and eight beveled teeth so the glyph
    # remains legible over both streets and satellite imagery.
    def sample(x, y):
        corner = math.hypot(max(abs(x) - 14, 0), max(abs(y) - 14, 0))
        if corner > 8:
            return (0, 0, 0, 0)
        if corner > 6.5:
            return (188, 202, 211, 255)
        phase = abs((math.atan2(y, x) * 4 / math.pi + 0.5) % 1 - 0.5)
        tooth = min(1, max(0, (0.34 - phase) / 0.13))
        if 4.5 <= math.hypot(x, y) <= 9.5 + 3 * tooth:
            return (255, 255, 255, 255)
        return (33, 47, 60, 255)

    rows = []
    for y in range(44):
        row = bytearray()
        for x in range(44):
            samples = [sample(x - 22 + (i + 0.5) / 4, y - 22 + (j + 0.5) / 4)
                       for i in range(4) for j in range(4)]
            opaque = [s for s in samples if s[3]]
            row.extend(round(sum(s[c] for s in opaque) / len(opaque)) if opaque else 0 for c in range(3))
            row.append(round(255 * len(opaque) / 16))
        rows.append(row)
    write_png(path, 44, 44, rows, 6)


def map_controls(directory):
    labels = json.loads((directory.parent / 'settings-ru.json').read_text(encoding='utf-8'))
    surface, ink, border = '#212f3c', '#f6f9fa', '#bccad3'
    face = ImageFont.truetype('DejaVuSans-Bold.ttf', 26)
    for team, color in [('blue', '#62acf8'), ('red', '#ff7975')]:
        badge = Image.new('RGBA', (240, 88))
        draw = ImageDraw.Draw(badge)
        draw.rounded_rectangle((0, 0, 239, 87), 16, fill=surface, outline=border, width=2)
        draw.ellipse((23, 33, 45, 55), fill=color)
        draw.text((60, 43), labels[team], font=face, anchor='lm', fill=ink)
        badge.save(directory / f'team-{team}.png')

    nav = Image.new('RGBA', (88, 264))
    draw = ImageDraw.Draw(nav)
    draw.rounded_rectangle((0, 0, 87, 263), 16, fill=surface, outline=border, width=2)
    for y in (88, 176):
        draw.line((14, y, 74, y), fill='#586776', width=2)
    for y in (44, 132):
        draw.line((26, y, 62, y), fill=ink, width=5)
    draw.line((44, 26, 44, 62), fill=ink, width=5)
    for dx in (-1, 1):
        for dy in (-1, 1):
            x, y = 44 + dx * 19, 220 + dy * 16
            draw.line([(x - dx * 12, y), (x, y), (x, y - dy * 11)], fill=ink, width=5)
    nav.save(directory / 'navigation.png')

    area = Image.new('RGBA', (384, 384))
    ImageDraw.Draw(area).ellipse((0, 0, 383, 383), fill=(51, 117, 230, 34),
                                outline=(36, 90, 180, 155), width=5)
    area.save(directory / 'accuracy.png')
    tag = Image.new('RGB', (350, 44), '#ffffff')
    ImageDraw.Draw(tag).text((2, 21), labels['offscreen'], font=face, anchor='lm', fill=surface)
    tag.save(directory / 'offscreen.png')


def broker_badges(directory):
    labels = json.loads((directory.parent / 'settings-ru.json').read_text(encoding='utf-8'))
    face = ImageFont.truetype('DejaVuSans-Bold.ttf', 26)
    colors = {'disabled': '#49616a', 'connecting': '#2363a3', 'connected': '#006858', 'retrying': '#a45012'}
    for state, color in colors.items():
        image = Image.new('RGB', (384, 48), '#ffffff')
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((0, 0, 383, 47), radius=16, fill='#f1f5f5')
        draw.ellipse((14, 14, 34, 34), fill=color)
        caption = labels['network'] + ' · ' + labels['brokerStatus'][state]
        if draw.textlength(caption, font=face) > 324:
            caption = labels['brokerStatus'][state]
        draw.text((50, 23), caption, fill=color, font=face, anchor='lm')
        image.save(directory / f'broker-{state}.png')


def camera_controls(directory):
    labels = json.loads((directory.parent / 'camera-ru.json').read_text(encoding='utf-8'))
    scale = 2
    ink, border, surface, accent = '#f6f9fa', '#bccad3', '#212f3c', '#006858'

    def canvas(width, height):
        image = Image.new('RGBA', (width * scale, height * scale))
        return image, ImageDraw.Draw(image)

    def box(points):
        return tuple(v * scale for v in points)

    def label(draw, point, key, size, bold=False, anchor='lm', fill=ink):
        face = 'DejaVuSans-Bold.ttf' if bold else 'DejaVuSans.ttf'
        draw.text(box(point), labels[key], font=ImageFont.truetype(face, size * scale),
                  fill=fill, anchor=anchor)

    for mode in ('open', 'close'):
        image, draw = canvas(136, 44)
        draw.rounded_rectangle(box((0, 0, 135, 43)), 8 * scale, fill=surface,
                               outline=border, width=scale)
        draw.rounded_rectangle(box((12, 16, 26, 28)), 2 * scale, outline=ink, width=2 * scale)
        draw.line([box(p) for p in ((26, 20), (32, 16), (32, 28), (26, 24))],
                  fill=ink, width=2 * scale)
        label(draw, (40, 22), mode, 13 if mode == 'close' else 14, True)
        image.save(directory / f'camera-{mode}.png')

    for state in ('starting', 'error', 'live'):
        image, draw = canvas(336, 220)
        draw.rounded_rectangle(box((0, 0, 335, 219)), 8 * scale, fill=surface,
                               outline=border, width=scale)
        label(draw, (12, 16), 'title', 14, True)
        draw.ellipse(box((313, 12, 321, 20)), fill={
            'starting': '#ffd087', 'error': '#f19a81', 'live': '#72d9ab',
        }[state])
        draw.rectangle(box((8, 32, 327, 211)), fill='#131f29')
        if state == 'starting':
            label(draw, (168, 122), 'starting', 16, anchor='mm')
        elif state == 'error':
            label(draw, (168, 79), 'error', 17, True, 'mm')
            label(draw, (168, 106), 'help', 14, anchor='mm', fill='#bdcbd3')
            draw.rounded_rectangle(box((103, 139, 232, 174)), 6 * scale, fill=accent)
            label(draw, (168, 157), 'retry', 14, True, 'mm')
        image.save(directory / f'camera-{state}.png')

    # Sticky team buttons (#199): the pressed one is filled with the team color.
    for team, key, color in (('red', 'tagRed', '#c44830'), ('blue', 'tagBlue', '#2f6fd0')):
        for pressed in (False, True):
            image, draw = canvas(108, 44)
            draw.rounded_rectangle(box((0, 0, 107, 43)), 8 * scale, fill=color if pressed else surface,
                                   outline=ink if pressed else border, width=(3 if pressed else 1) * scale)
            draw.ellipse(box((12, 16, 24, 28)), fill=ink if pressed else color)
            label(draw, (32, 22), key, 14, True)
            image.save(directory / f"tag-{team}{'-on' if pressed else ''}.png")


if __name__ == '__main__':
    directory = Path(__file__).parent
    for char in '0123456789PCA%S+?':
        name = {'%': 'percent', '+': 'plus', '?': 'question'}.get(char, char)
        png(directory / (name + '.png'), [char])
    png(directory / 'legend.png', ['GREEN OWN   RED OPPONENT', 'GRAY ? UNKNOWN TEAM', 'BLUE RING LOCAL',
                                   'P SERVER %   C LOCAL %', 'A AGE IN SECONDS'])
    png(directory / 'online.png', ['SERVER ONLINE'], (225, 245, 230))
    png(directory / 'stale.png', ['STALE SERVER OFFLINE', 'LAST KNOWN TARGETS'], (255, 222, 150))
    # Session Map keeps phone status below the 960x640 geographic image.
    png(directory / 'phone-footer.png', [' '], (255, 255, 255))
    for state, label in {
        'waiting': 'WAITING FOR PHONE',
        'fix': 'RADIUS IN METERS',
        'outside': 'OUTSIDE MAP  RADIUS IN M',
        'stale': 'POSITION STALE',
        'stopped': 'SHARING STOPPED',
        'denied': 'LOCATION DENIED',
        'unavailable': 'LOCATION UNAVAILABLE',
    }.items():
        png(directory / ('phone-' + state + '.png'), [label.ljust(24)])
    settings_gear(directory / 'settings-gear.png')
    map_controls(directory)
    broker_badges(directory)
    camera_controls(directory)
    for source, label in {
        'manual': 'MANUAL POSITION',
        'test': 'TEST POSITION',
        'phone': 'PHONE FIX  RADIUS IN M',
        'ip': 'IP ESTIMATE RADIUS IN KM',
        'ip-unknown': 'IP ESTIMATE RADIUS UNKNOWN',
        'outside': 'OUTSIDE MAP',
    }.items():
        png(directory / ('view-' + source + '.png'), [label.ljust(24)])
