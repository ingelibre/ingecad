# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Windows metafiles (WMF, EMF) painted into a picture.

An object embedded in a drawing -- a spreadsheet table, a paragraph, a
pasted figure -- carries a metafile of itself: the list of drawing calls
that shows it without the program that made it (core.ole). This plays the
calls such objects are made of; a call it does not know is passed over.
"""
from __future__ import annotations

import logging
import math
import struct
from io import BytesIO
from typing import Optional

logger = logging.getLogger(__name__)

#: Longest side of a painted metafile, in pixels, and how much finer it is
#: painted before being reduced (Pillow's lines have no smoothing).
LONG_SIDE = 2000
FINER = 2
#: A bitmap beyond this is not an illustration but an accident.
MAX_PIXELS = 100_000_000

SRCCOPY, SRCAND, SRCPAINT = 0x00CC0020, 0x008800C6, 0x00EE0086
PATCOPY, BLACKNESS, WHITENESS = 0x00F00021, 0x00000042, 0x00FF0062

_CODEPAGES = {128: "cp932", 129: "cp949", 134: "gb18030", 136: "cp950",
              161: "cp1253", 162: "cp1254", 163: "cp1258", 177: "cp1255",
              178: "cp1256", 186: "cp1257", 204: "cp1251", 222: "cp874",
              238: "cp1250"}


def _color(value: int) -> tuple[int, int, int]:
    return value & 255, value >> 8 & 255, value >> 16 & 255


def dib_image(data: bytes, bits: Optional[bytes] = None):
    """The Pillow image of a DIB: its header with the colours, and its
    pixels right after or apart. None if it cannot be read."""
    from PIL import Image

    if len(data) < 16:
        return None
    size = struct.unpack_from("<I", data)[0]
    if size == 12:                                   # BITMAPCOREHEADER
        width, height, _planes, depth = struct.unpack_from("<4H", data, 4)
        colors = (1 << depth) * 3 if depth <= 8 else 0
    elif 40 <= size <= len(data):
        width, height, _planes, depth, packing, _size, _x, _y, used = \
            struct.unpack_from("<iiHHIIiiI", data, 4)
        if depth <= 8:
            colors = 4 * (used if 0 < used <= 1 << depth else 1 << depth)
        else:
            colors = 4 * used if used <= 256 else 0
            if packing == 3 and size == 40:
                colors += 12
    else:
        return None
    if not 0 < width * abs(height) <= MAX_PIXELS:
        return None
    head = data[:size + colors]
    body = data[size + colors:] if bits is None else bits
    whole = 14 + len(head) + len(body)
    file = b"BM" + struct.pack("<IHHI", whole, 0, 0, 14 + len(head)) + head + body
    try:
        return Image.open(BytesIO(file)).convert("RGB")
    except Exception as exc:                 # noqa: BLE001 - truncated, odd
        logger.info("bitmap not readable: %s", exc)
        return None


class _Pen:
    def __init__(self, style=0, width=0.0, color=(0, 0, 0)):
        self.style, self.width, self.color = style & 0xF, width, color


class _Brush:
    def __init__(self, color=(255, 255, 255), hollow=False):
        self.color, self.hollow = color, hollow


class _Font:
    def __init__(self, height=0, turn=0.0, weight=400, italic=False,
                 charset=0, family=""):
        self.height, self.turn, self.weight = height, turn, weight
        self.italic, self.charset, self.family = italic, charset, family


class _State:
    """What SAVEDC keeps."""

    def __init__(self) -> None:
        self.world = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
        self.window = (0.0, 0.0, 1.0, 1.0)           # origin, extent
        self.view = (0.0, 0.0, 1.0, 1.0)
        self.pen, self.brush, self.font = _Pen(), _Brush(), _Font()
        self.text, self.back, self.opaque = (0, 0, 0), (255, 255, 255), True
        self.align = 0
        self.at = (0.0, 0.0)
        self.clip = None                             # a box in pixels


class _Canvas:
    """A device context over a Pillow image."""

    def __init__(self, device: tuple[float, float, float, float],
                 pixels: int = 0) -> None:
        """``device``: the box of device units that is the picture.
        ``pixels``: the longest side of the bitmaps it is only made of --
        no line nor letter to smooth -- or 0."""
        from PIL import Image

        x0, y0, x1, y1 = device
        wide, high = abs(x1 - x0), abs(y1 - y0)
        if not (wide and high and math.isfinite(wide * high)):
            raise ValueError("a metafile without a size")
        self.finer = 1 if pixels else FINER
        side = min(max(pixels, 200), 2 * LONG_SIDE) if pixels else LONG_SIDE * FINER
        k = side / max(wide, high)
        self.size = max(FINER, round(wide * k)), max(FINER, round(high * k))
        self.base = (x0, y0, self.size[0] / (x1 - x0), self.size[1] / (y1 - y0))
        self.image = Image.new("RGB", self.size, (255, 255, 255))
        self.now = _State()
        self.saved: list[_State] = []
        #: the only thing painted so far: a bitmap over the whole picture
        self.alone = None
        self.painted = 0

    def result(self):
        if self.painted == 1 and self.alone is not None:
            return self.alone                        # as it is, pixel by pixel
        return self.image.reduce(FINER) if self.finer > 1 else self.image

    # -- state -----------------------------------------------------------------
    def save(self) -> None:
        import copy

        if len(self.saved) < 256:
            self.saved.append(copy.copy(self.now))

    def restore(self, which: int) -> None:
        n = -which if which < 0 else len(self.saved) - which + 1
        while n > 0 and self.saved:
            self.now = self.saved.pop()
            n -= 1

    # -- coordinates -------------------------------------------------------------
    def px(self, x: float, y: float) -> tuple[float, float]:
        a, b, c, d, e, f = self.now.world
        x, y = a * x + c * y + e, b * x + d * y + f
        wx, wy, ww, wh = self.now.window
        vx, vy, vw, vh = self.now.view
        x, y = (x - wx) / ww * vw + vx, (y - wy) / wh * vh + vy
        bx, by, kx, ky = self.base
        return (x - bx) * kx, (y - by) * ky

    def span(self, length: float) -> float:
        """A length drawn upright, in pixels."""
        (x0, y0), (x1, y1) = self.px(0, 0), self.px(0, length)
        return math.hypot(x1 - x0, y1 - y0)

    def box(self, x0, y0, x1, y1):
        a, b = self.px(x0, y0), self.px(x1, y1)
        return min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])

    def clip_to(self, box) -> None:
        old = self.now.clip
        if old is not None:
            box = (max(box[0], old[0]), max(box[1], old[1]),
                   min(box[2], old[2]), min(box[3], old[3]))
        self.now.clip = box

    # -- painting ----------------------------------------------------------------
    def _paint(self, box, how) -> None:
        """``how(draw, image, dx, dy)`` paints what covers ``box``: straight
        on the picture, or on the clipped part of it."""
        from PIL import ImageDraw

        self.painted += 1
        clip = self.now.clip
        # of what falls on the picture, is all of it inside?
        if clip is None or (
                clip[0] <= max(box[0], 0) and clip[1] <= max(box[1], 0)
                and clip[2] >= min(box[2], self.size[0])
                and clip[3] >= min(box[3], self.size[1])):
            how(ImageDraw.Draw(self.image), self.image, 0, 0)
            return
        x0 = max(0, math.floor(max(clip[0], box[0])))
        y0 = max(0, math.floor(max(clip[1], box[1])))
        x1 = min(self.size[0], math.ceil(min(clip[2], box[2])))
        y1 = min(self.size[1], math.ceil(min(clip[3], box[3])))
        if x1 <= x0 or y1 <= y0:
            return
        part = self.image.crop((x0, y0, x1, y1))
        how(ImageDraw.Draw(part), part, -x0, -y0)
        self.image.paste(part, (x0, y0))

    @staticmethod
    def _around(points, more=0.0):
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        return (min(xs) - more, min(ys) - more, max(xs) + more, max(ys) + more)

    def pen_width(self) -> int:
        return min(max(FINER, round(self.span(self.now.pen.width))),
                   max(self.size) // 4)

    def stroke(self, points) -> None:
        """A chain of points in pixels, with the pen."""
        pen = self.now.pen
        if pen.style == 5 or len(points) < 2:
            return
        width = self.pen_width()
        chains = [points]
        if 1 <= pen.style <= 4:
            unit = max(width, FINER)
            chains = _dashes(points, {1: (6, 3), 2: (2, 2), 3: (6, 3, 2, 3),
                                      4: (6, 2, 2, 2, 2, 2)}[pen.style], unit)

        def how(draw, _image, dx, dy):
            for chain in chains:
                draw.line([(x + dx, y + dy) for x, y in chain], fill=pen.color,
                          width=width, joint="curve" if len(chain) > 2 else None)
        self._paint(self._around(points, width), how)

    def fill(self, rings, color) -> None:
        """Closed rings in pixels; a ring inside another is a hole."""
        from PIL import Image, ImageChops, ImageDraw

        rings = [r for r in rings if len(r) > 2]
        if not rings:
            return
        box = self._around([p for r in rings for p in r], 1)

        def how(draw, image, dx, dy):
            if len(rings) == 1:
                draw.polygon([(x + dx, y + dy) for x, y in rings[0]], fill=color)
                return
            mask = Image.new("1", image.size)
            for ring in rings:
                one = Image.new("1", image.size)
                ImageDraw.Draw(one).polygon(
                    [(x + dx, y + dy) for x, y in ring], fill=1)
                mask = ImageChops.logical_xor(mask, one)
            image.paste(color, (0, 0), mask)
        self._paint(box, how)

    def shape(self, rings, closed=True) -> None:
        """Rings in logical units, with the brush and the pen."""
        rings = [[self.px(*p) for p in r] for r in rings if r]
        if closed and not self.now.brush.hollow:
            self.fill(rings, self.now.brush.color)
        for ring in rings:
            self.stroke(ring + ring[:1] if closed else ring)

    def rectangle(self, x0, y0, x1, y1) -> None:
        self.shape([[(x0, y0), (x1, y0), (x1, y1), (x0, y1)]])

    def ellipse(self, x0, y0, x1, y1) -> None:
        cx, cy, rx, ry = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2
        self.shape([[(cx + rx * math.cos(a), cy + ry * math.sin(a))
                     for a in (math.tau * i / 72 for i in range(72))]])

    def patch(self, x, y, w, h, color) -> None:
        box = self.box(x, y, x + w, y + h)
        self._paint(box, lambda draw, _i, dx, dy: draw.rectangle(
            (box[0] + dx, box[1] + dy, box[2] + dx - 1, box[3] + dy - 1), fill=color)
            if box[2] - box[0] >= 1 and box[3] - box[1] >= 1 else None)

    def pattern(self, x, y, w, h, rop) -> None:
        """A PATBLT, or a blit without a bitmap."""
        if rop == PATCOPY:
            if not self.now.brush.hollow:
                self.patch(x, y, w, h, self.now.brush.color)
        elif rop in (BLACKNESS, WHITENESS):
            self.patch(x, y, w, h, (0, 0, 0) if rop == BLACKNESS else (255,) * 3)

    def bitmap(self, source, x, y, w, h, rop=SRCCOPY) -> None:
        from PIL import Image, ImageOps

        if source is None or rop not in (SRCCOPY, SRCAND, SRCPAINT):
            return
        a, b = self.px(x, y), self.px(x + w, y + h)
        if a[0] > b[0]:
            source = ImageOps.mirror(source)
        if a[1] > b[1]:
            source = ImageOps.flip(source)
        box = self.box(x, y, x + w, y + h)
        x0, y0 = round(box[0]), round(box[1])
        wide, high = round(box[2]) - x0, round(box[3]) - y0
        if wide < 1 or high < 1 or wide * high > 4 * MAX_PIXELS:
            return
        if rop == SRCCOPY and not self.painted and wide * high >= 0.97 \
                * self.size[0] * self.size[1] and x0 <= 4 and y0 <= 4:
            self.alone = source
        shrinks = wide < source.width or high < source.height

        def how(_draw, image, dx, dy):
            size = (wide, high)
            piece = source.resize(size, Image.BOX if shrinks and rop == SRCCOPY
                                  else Image.BILINEAR if rop == SRCCOPY
                                  else Image.NEAREST)
            if rop != SRCCOPY:
                import numpy as np

                at = (x0 + dx, y0 + dy, x0 + dx + wide, y0 + dy + high)
                under, over = np.asarray(image.crop(at)), np.asarray(piece)
                piece = Image.fromarray(under & over if rop == SRCAND
                                        else under | over)
            image.paste(piece, (x0 + dx, y0 + dy))
        self._paint(box, how)

    def write(self, text: str, x: float, y: float, steps=None,
              opaque_box=None, clip_box=None) -> None:
        """A line of text at a point; ``steps``: each character's advance."""
        from PIL import Image, ImageDraw

        now = self.now
        if opaque_box is not None:
            x0, y0, x1, y1 = opaque_box
            self.patch(x0, y0, x1 - x0, y1 - y0, now.back)
        if now.align & 1:                            # TA_UPDATECP
            x, y = now.at
        if not text.strip():
            return
        font, em = _load(now.font, self.span(abs(now.font.height) or 12))
        if font is None:
            return
        # along the line, in pixels
        if steps:
            (ox, oy), (ux, uy) = self.px(0, 0), self.px(1, 0)
            unit = math.hypot(ux - ox, uy - oy)
            starts, at = [], 0.0
            for step in steps[:len(text)]:
                starts.append(at)
                at += step * unit
            total = at
        else:
            starts, total = None, font.getlength(text)
        ascent, descent = font.getmetrics()
        side = now.align & 6
        left = 0.0 if side == 0 else -total if side == 2 else -total / 2
        level = now.align & 24
        top = 0.0 if level == 0 else -(ascent + descent) if level == 8 else -ascent
        px, py = self.px(x, y)
        color, keep = now.text, now.clip
        if clip_box is not None:
            self.clip_to(self.box(*clip_box))
        turn = now.font.turn % 360.0
        if turn:
            pad = 2
            mask = Image.new("L", (math.ceil(total + em) + 2 * pad,
                                   ascent + descent + 2 * pad))
            _letters(ImageDraw.Draw(mask), text, starts, pad, pad, font, 255)
            mask = mask.rotate(turn, Image.BICUBIC, expand=True)
            # where the point falls once the strip has been turned
            wide, high = math.ceil(total + em) + 2 * pad, ascent + descent + 2 * pad
            rx, ry = -left + pad - wide / 2, -top + pad - high / 2
            c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
            ax = mask.width / 2 + rx * c + ry * s
            ay = mask.height / 2 - rx * s + ry * c
            gx, gy = round(px - ax), round(py - ay)
            self._paint((gx, gy, gx + mask.width, gy + mask.height),
                        lambda _d, image, dx, dy: image.paste(
                            color, (gx + dx, gy + dy), mask))
        else:
            box = (px + left - em, py + top, px + left + total + em,
                   py + top + ascent + descent)
            self._paint(box, lambda draw, _i, dx, dy: _letters(
                draw, text, starts, px + left + dx, py + top + dy, font, color))
        now.clip = keep


def _letters(draw, text, starts, x, y, font, fill) -> None:
    if starts is None:
        draw.text((x, y), text, font=font, fill=fill)
        return
    for char, start in zip(text, starts):
        if not char.isspace():
            draw.text((x + start, y), char, font=font, fill=fill)


def _dashes(points, pattern, unit) -> list:
    """The strokes of a dashed chain."""
    out, piece, k, left = [], [points[0]], 0, pattern[0] * unit
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        length = math.hypot(x1 - x0, y1 - y0)
        done = 0.0
        while length - done > left and len(out) < 20000:
            done += left
            at = (x0 + (x1 - x0) * done / length, y0 + (y1 - y0) * done / length)
            if k % 2 == 0:
                out.append(piece + [at])
            piece = [at]
            k += 1
            left = pattern[k % len(pattern)] * unit
        left -= length - done
        piece.append((x1, y1))
    if k % 2 == 0 and len(piece) > 1:
        out.append(piece)
    return out


#: The files of the families Windows programs write by default: the ones
#: core.ezdxf_patches has a stand-in of the same widths for.
_FILES = {"arial": ("arial", "arialbd", "ariali", "arialbi"),
          "arial narrow": ("arialn", "arialnb", "arialni", "arialnbi"),
          "times new roman": ("times", "timesbd", "timesi", "timesbi"),
          "courier new": ("cour", "courbd", "couri", "courbi"),
          "calibri": ("calibri", "calibrib", "calibrii", "calibriz"),
          "cambria": ("cambria", "cambriab", "cambriai", "cambriaz")}
_loaded: dict = {}


def _font_file(font: _Font) -> Optional[str]:
    from ezdxf.fonts import fonts

    manager = fonts.font_manager
    bold = font.weight >= 600
    slot = bold + 2 * font.italic
    family = font.family.strip().lower()
    name = None
    if family in _FILES:
        name = _FILES[family][slot] + ".ttf"
        if not manager.has_font(name):
            name = None
    if name is None and family:
        face = manager.find_best_match(
            font.family.strip(), "Italic" if font.italic else "Regular",
            700 if bold else 400)
        name = face.filename if face is not None else None
    if name is None or not name.lower().endswith((".ttf", ".otf", ".ttc")):
        name = _FILES["arial"][slot] + ".ttf"
    return str(manager._font_cache.get(name, manager.fallback_font_name()).file_path)


def _load(font: _Font, height: float):
    """(Pillow font, its em in pixels), or (None, 0)."""
    from PIL import ImageFont

    height = min(max(height, 1.0), 4000.0)
    key = (font.family, font.weight >= 600, font.italic, round(height, 1),
           font.height > 0)
    if key not in _loaded:
        if len(_loaded) > 200:
            _loaded.clear()
        try:
            file = _font_file(font)
            em = height
            made = ImageFont.truetype(file, max(1, round(em)))
            if font.height > 0:              # the cell's height, not the em's
                em = height * height / max(sum(made.getmetrics()), 1)
                made = ImageFont.truetype(file, max(1, round(em)))
            _loaded[key] = made, em
        except Exception as exc:             # noqa: BLE001 - no such font
            logger.info("font %r not usable: %s", font.family, exc)
            _loaded[key] = None, 0.0
    return _loaded[key]


class _Objects:
    """The table CREATE... fills and SELECTOBJECT picks from."""

    def __init__(self) -> None:
        self.slots: dict[int, object] = {}

    def add(self, thing) -> None:            # WMF: the lowest free one
        n = 0
        while n in self.slots:
            n += 1
        self.slots[n] = thing

    def select(self, canvas, n) -> None:
        thing = self.slots.get(n)
        if isinstance(thing, _Pen):
            canvas.now.pen = thing
        elif isinstance(thing, _Brush):
            canvas.now.brush = thing
        elif isinstance(thing, _Font):
            canvas.now.font = thing


def _source(image, sx, sy, sw, sh):
    """The part of a bitmap a blit takes."""
    if image is None:
        return None
    if (sx, sy) == (0, 0) and (abs(sw), abs(sh)) == image.size or not sw or not sh:
        return image
    x0, x1 = sorted((sx, sx + sw))
    y0, y1 = sorted((sy, sy + sh))
    x0, y0, x1, y1 = max(x0, 0), max(y0, 0), min(x1, image.width), min(y1, image.height)
    return image.crop((x0, y0, x1, y1)) if x1 > x0 and y1 > y0 else None


# -- WMF ---------------------------------------------------------------------------

def _wmf_records(data: bytes):
    at = 22 if data[:4] == b"\xd7\xcd\xc6\x9a" else 0
    at += struct.unpack_from("<H", data, at + 2)[0] * 2
    while at + 6 <= len(data):
        words, kind = struct.unpack_from("<IH", data, at)
        if words < 3 or kind == 0:
            return
        yield kind, data[at + 6:at + 2 * words]
        at += 2 * words


#: What draws something other than a bitmap.
_WMF_DRAWS = {0x0213, 0x0324, 0x0325, 0x0538, 0x041B, 0x0418, 0x041F, 0x0521,
              0x0A32}


def play_wmf(data: bytes):
    """The picture a WMF paints: a Pillow image, or None."""
    records = list(_wmf_records(data))
    # the first window is the picture; the placeable header's box if none
    origin, extent = (0, 0), None
    for kind, d in records:
        if kind == 0x020B:
            origin = struct.unpack_from("<hh", d)[::-1]
        elif kind == 0x020C and extent is None:
            extent = struct.unpack_from("<hh", d)[::-1]
        elif extent is not None and kind not in (0x0103, 0x001E, 0x0626):
            break
    if not extent or not all(extent):
        if data[:4] != b"\xd7\xcd\xc6\x9a":
            return None
        x0, y0, x1, y1 = struct.unpack_from("<4h", data, 6)
        origin, extent = (x0, y0), (x1 - x0, y1 - y0)
    sides, drawn = [], False
    for kind, d in records:
        if kind in (0x0940, 0x0B41, 0x0F43) and len(d) > 30:
            at = {0x0940: 16, 0x0B41: 20, 0x0F43: 22}[kind]
            sides.append(max(map(abs, struct.unpack_from("<ii", d, at + 4))))
        elif kind in _WMF_DRAWS:
            drawn = True
    canvas = _Canvas((0, 0, abs(extent[0]), abs(extent[1])),
                     0 if drawn or not sides else max(sides))
    canvas.now.window = (*origin, *extent)
    canvas.now.view = (0, 0, abs(extent[0]), abs(extent[1]))
    objects = _Objects()
    for kind, d in records:
        try:
            _wmf(canvas, objects, kind, d)
        except (struct.error, ZeroDivisionError, ValueError, OverflowError) as exc:
            logger.debug("WMF record %#x: %s", kind, exc)
    return canvas.result()


def _wmf(c: _Canvas, objects: _Objects, kind: int, d: bytes) -> None:
    now = c.now

    def short(n, at=0):
        return struct.unpack_from(f"<{n}h", d, at)

    def long(at):
        return struct.unpack_from("<I", d, at)[0]

    if kind == 0x020B:
        y, x = short(2)
        now.window = (x, y, *now.window[2:])
    elif kind == 0x020C:
        y, x = short(2)
        if x and y:
            now.window = (*now.window[:2], x, y)
    elif kind == 0x001E:
        c.save()
    elif kind == 0x0127:
        c.restore(short(1)[0])
    elif kind == 0x012D:
        objects.select(c, short(1)[0])
    elif kind == 0x01F0:
        objects.slots.pop(short(1)[0], None)
    elif kind == 0x02FA:
        objects.add(_Pen(short(1)[0], abs(short(1, 2)[0]), _color(long(6))))
    elif kind == 0x02FC:
        objects.add(_Brush(_color(long(2)), short(1)[0] == 1))
    elif kind == 0x02FB:
        height, _w, turn, _o, weight, italic, _u, _s, charset = \
            struct.unpack_from("<5h4B", d)
        family = d[18:50].split(b"\0")[0].decode(
            _CODEPAGES.get(charset, "cp1252"), "replace")
        objects.add(_Font(height, turn / 10.0, weight, bool(italic), charset, family))
    elif kind in (0x0142, 0x00F7, 0x06FF, 0x01F9):    # a slot all the same
        objects.add(_Brush((192, 192, 192)) if kind == 0x0142 else None)
    elif kind == 0x0201:
        now.back = _color(long(0))
    elif kind == 0x0209:
        now.text = _color(long(0))
    elif kind == 0x0102:
        now.opaque = short(1)[0] == 2
    elif kind == 0x012E:
        now.align = short(1)[0]
    elif kind == 0x0416:
        y1, x1, y0, x0 = short(4)
        c.clip_to(c.box(x0, y0, x1, y1))
    elif kind == 0x012C:
        now.clip = None
    elif kind == 0x0214:
        now.at = short(2)[::-1]
    elif kind == 0x0213:
        end = short(2)[::-1]
        c.stroke([c.px(*now.at), c.px(*end)])
        now.at = end
    elif kind in (0x0324, 0x0325):
        n = short(1)[0]
        v = short(2 * n, 2)
        c.shape([list(zip(v[::2], v[1::2]))], closed=kind == 0x0324)
    elif kind == 0x0538:
        n = short(1)[0]
        counts, at, rings = short(n, 2), 2 + 2 * n, []
        for count in counts:
            v = short(2 * count, at)
            rings.append(list(zip(v[::2], v[1::2])))
            at += 4 * count
        c.shape(rings)
    elif kind in (0x041B, 0x0418):
        y1, x1, y0, x0 = short(4)
        (c.rectangle if kind == 0x041B else c.ellipse)(x0, y0, x1, y1)
    elif kind == 0x041F:
        y, x = short(2, 4)
        c.patch(x, y, 1, 1, _color(long(0)))
    elif kind == 0x061D:
        h, w, y, x = short(4, 4)
        c.pattern(x, y, w, h, long(0))
    elif kind == 0x0940:                                # DIBBITBLT
        rop = long(0)
        if len(d) <= 18:
            _none, h, w, y, x = short(5, 8)
            c.pattern(x, y, w, h, rop)
        else:
            sy, sx, h, w, y, x = short(6, 4)
            c.bitmap(_source(dib_image(d[16:]), sx, sy, w, h), x, y, w, h, rop)
    elif kind in (0x0B41, 0x0F43):                      # (DIB)STRETCHBLT, STRETCHDIB
        at = 4 if kind == 0x0B41 else 6
        sh, sw, sy, sx, h, w, y, x = short(8, at)
        if len(d) > at + 16 + 12:
            c.bitmap(_source(dib_image(d[at + 16:]), sx, sy, sw, sh),
                     x, y, w, h, long(0))
    elif kind == 0x0521:
        n = short(1)[0]
        y, x = short(2, 2 + n + n % 2)
        c.write(_bytes_text(d[2:2 + n], now.font), x, y)
    elif kind == 0x0A32:
        y, x, n, options = short(4)
        at, box = 8, None
        if options & 6:
            box, at = short(4, 8), 16
        text = d[at:at + n]
        at += n + n % 2
        steps = short(n, at) if n and len(d) >= at + 2 * n else None
        c.write(_bytes_text(text, now.font), x, y, steps,
                box if options & 2 else None, box if options & 4 else None)


def _bytes_text(raw: bytes, font: _Font) -> str:
    return raw.decode(_CODEPAGES.get(font.charset, "cp1252"), "replace")


# -- EMF ---------------------------------------------------------------------------

def play_emf(data: bytes):
    """The picture an EMF paints: a Pillow image, or None."""
    bounds = struct.unpack_from("<4i", data, 8)
    frame = struct.unpack_from("<4i", data, 24)
    device, mm = struct.unpack_from("<2i", data, 72), struct.unpack_from("<2i", data, 80)
    if all(device) and all(mm) and frame[2] > frame[0] and frame[3] > frame[1]:
        kx, ky = device[0] / mm[0] / 100.0, device[1] / mm[1] / 100.0
        box = (frame[0] * kx, frame[1] * ky, frame[2] * kx, frame[3] * ky)
    else:
        box = (bounds[0], bounds[1], bounds[2] + 1, bounds[3] + 1)
    canvas, objects = _Canvas(box), _Objects()
    path: Optional[list] = None              # the rings of an open path
    at = 0
    while at + 8 <= len(data):
        kind, size = struct.unpack_from("<II", data, at)
        if size < 8 or kind == 14:
            break
        try:
            path = _emf(canvas, objects, kind, data[at:at + size], path)
        except (struct.error, ZeroDivisionError, ValueError, OverflowError) as exc:
            logger.debug("EMF record %d: %s", kind, exc)
        at += size
    return canvas.result()


_STOCK = {0: _Brush((255, 255, 255)), 1: _Brush((192, 192, 192)),
          2: _Brush((128, 128, 128)), 3: _Brush((64, 64, 64)),
          4: _Brush((0, 0, 0)), 5: _Brush(hollow=True),
          6: _Pen(color=(255, 255, 255)), 7: _Pen(), 8: _Pen(5),
          **{n: _Font(12) for n in range(10, 18)}}


def _bezier(points) -> list:
    """A chain of cubic curves, flattened."""
    out = [points[0]]
    for i in range(0, len(points) - 3, 3):
        p = points[i:i + 4]
        for k in range(1, 17):
            t = k / 16.0
            w = ((1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t ** 3)
            out.append(tuple(sum(a * q[j] for a, q in zip(w, p)) for j in (0, 1)))
    return out


def _emf(c: _Canvas, objects: _Objects, kind: int, d: bytes, path):
    now = c.now

    def longs(n, at=8):
        return struct.unpack_from(f"<{n}i", d, at)

    def uint(at=8):
        return struct.unpack_from("<I", d, at)[0]

    def draw(rings, closed):
        if path is not None:
            path.extend(rings)
        else:
            c.shape(rings, closed)

    if kind == 9:
        if all(longs(2)):
            now.window = (*now.window[:2], *longs(2))
    elif kind == 10:
        now.window = (*longs(2), *now.window[2:])
    elif kind == 11:
        if all(longs(2)):
            now.view = (*now.view[:2], *longs(2))
    elif kind == 12:
        now.view = (*longs(2), *now.view[2:])
    elif kind == 17 and uint() == 1:                    # MM_TEXT
        now.window, now.view = (0, 0, 1, 1), (0, 0, 1, 1)
    elif kind == 18:
        now.opaque = uint() == 2
    elif kind == 22:
        now.align = uint()
    elif kind == 24:
        now.text = _color(uint())
    elif kind == 25:
        now.back = _color(uint())
    elif kind == 27:
        now.at = longs(2)
        if path is not None:
            path.append([now.at])
    elif kind == 30:
        c.clip_to(c.box(*longs(4)))
    elif kind == 33:
        c.save()
    elif kind == 34:
        c.restore(longs(1)[0])
    elif kind in (35, 36):
        m = struct.unpack_from("<6f", d, 8)
        mode = uint(32) if kind == 36 else 4
        if mode == 1:
            m = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
        elif mode in (2, 3):                            # left, right multiply
            a, b = (m, now.world) if mode == 2 else (now.world, m)
            m = (a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3],
                 a[2] * b[0] + a[3] * b[2], a[2] * b[1] + a[3] * b[3],
                 a[4] * b[0] + a[5] * b[2] + b[4], a[4] * b[1] + a[5] * b[3] + b[5])
        now.world = m
    elif kind == 37:
        n = uint()
        if n & 0x80000000:
            objects.slots[-1] = _STOCK.get(n & 0xFFFF)
            objects.select(c, -1)
        else:
            objects.select(c, n)
    elif kind == 38:
        n, style, width = struct.unpack_from("<IIi", d, 8)
        objects.slots[n] = _Pen(style, abs(width), _color(uint(24)))
    elif kind == 95:
        n = uint()
        style, width, brush, color = struct.unpack_from("<4I", d, 28)
        objects.slots[n] = _Pen(5 if brush == 1 else style, width, _color(color))
    elif kind == 39:
        n, style, color = struct.unpack_from("<3I", d, 8)
        objects.slots[n] = _Brush(_color(color), style == 1)
    elif kind in (93, 94):
        objects.slots[uint()] = _Brush((192, 192, 192))
    elif kind == 82:
        height, _w, turn, _o, weight = longs(5, 12)
        italic, charset = d[32], d[35]
        family = d[40:104].decode("utf-16-le", "replace").split("\0")[0]
        objects.slots[uint()] = _Font(height, turn / 10.0, weight, bool(italic),
                                      charset, family)
    elif kind == 40:
        objects.slots.pop(uint(), None)
    elif kind in (2, 3, 4, 5, 6, 85, 86, 87, 88, 89):
        n = uint(24)
        v = longs(2 * n, 28) if kind < 10 else struct.unpack_from(f"<{2 * n}h", d, 28)
        points = list(zip(v[::2], v[1::2]))
        what = kind if kind < 10 else kind - 83
        if what in (5, 6):                              # from where the pen is
            points = [now.at, *points]
        if points:
            now.at = points[-1]
            if what in (2, 5):
                points = _bezier(points)
            if path and what in (5, 6) and path[-1]:
                path[-1].extend(points[1:])
            else:
                draw([points], what == 3)
    elif kind in (7, 8, 90, 91):
        rings, count = uint(24), uint(28)
        counts = struct.unpack_from(f"<{rings}I", d, 32)
        at, chains = 32 + 4 * rings, []
        v = longs(2 * count, at) if kind < 10 \
            else struct.unpack_from(f"<{2 * count}h", d, at)
        points, start = list(zip(v[::2], v[1::2])), 0
        for n in counts:
            chains.append(points[start:start + n])
            start += n
        draw(chains, kind in (8, 91))
    elif kind in (42, 43):
        (c.ellipse if kind == 42 else c.rectangle)(*longs(4))
    elif kind == 54:
        end = longs(2)
        if path:
            path[-1].append(end)
        elif path is not None:
            path.append([now.at, end])
        else:
            c.stroke([c.px(*now.at), c.px(*end)])
        now.at = end
    elif kind == 59:
        return []
    elif kind in (62, 63, 64) and path:
        pen, brush = now.pen, now.brush
        if kind == 62:
            now.pen = _Pen(5)
        if kind == 64:
            now.brush = _Brush(hollow=True)
        c.shape([r for r in path if len(r) > 1], closed=kind != 64)
        now.pen, now.brush = pen, brush
        return None
    elif kind in (67, 68):                              # clip to the path, abort
        return None
    elif kind == 75:
        length, mode = struct.unpack_from("<II", d, 8)
        if not length:
            now.clip = None
        elif mode in (1, 5):                            # AND, COPY
            if mode == 5:
                now.clip = None
            box = longs(4, 32)                          # its bounds, device units
            bx, by, kx, ky = c.base
            c.clip_to(((box[0] - bx) * kx, (box[1] - by) * ky,
                       (box[2] - bx) * kx, (box[3] - by) * ky))
    elif kind in (76, 77, 114, 116):
        x, y, w, h = longs(4, 24)
        rop = uint(40) if kind in (76, 77) else SRCCOPY
        sx, sy = longs(2, 44)
        info, ninfo, bits, nbits = struct.unpack_from("<4I", d, 84)
        if not ninfo:
            c.pattern(x, y, w, h, rop)
        else:
            sw, sh = (w, h) if kind == 76 else longs(2, 100)
            image = dib_image(d[info:info + ninfo], d[bits:bits + nbits])
            c.bitmap(_source(image, sx, sy, sw, sh), x, y, w, h, rop)
    elif kind == 81:
        x, y, sx, sy, sw, sh = longs(6, 24)
        info, ninfo, bits, nbits, _usage, rop = struct.unpack_from("<6I", d, 48)
        w, h = longs(2, 72)
        image = dib_image(d[info:info + ninfo], d[bits:bits + nbits])
        if image is not None:                           # counted from the bottom
            sy = image.height - sy - sh
        c.bitmap(_source(image, sx, sy, sw, sh), x, y, w, h, rop)
    elif kind in (83, 84):
        x, y = longs(2, 36)
        n, off, options = struct.unpack_from("<3I", d, 44)
        box, steps_at = longs(4, 56), uint(72)
        if options & 0x10:                              # glyph numbers, no text
            return path
        text = d[off:off + 2 * n].decode("utf-16-le", "replace") if kind == 84 \
            else _bytes_text(d[off:off + n], now.font)
        steps = longs(n, steps_at) if n and steps_at \
            and steps_at + 4 * n <= len(d) else None
        c.write(text, x, y, steps, box if options & 2 else None,
                box if options & 4 else None)
    return path
