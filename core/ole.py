# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The picture of an embedded object (OLE2FRAME).

A photo pasted from the clipboard, a spreadsheet table, a paragraph: the
drawing keeps the object in the file format of the program that made it,
inside an OLE compound file, together with a picture of how it looks -- a
bitmap or a Windows metafile (core.metafile). That picture is what is shown;
the object itself is never opened, and is saved as it came.

Four in ten of 1657 real plans carry one, and none was drawn before
2026-12-27: ezdxf's drawing add-on fails on them, and says nothing.
"""
from __future__ import annotations

import logging
import struct
import weakref
from io import BytesIO
from typing import Optional

logger = logging.getLogger(__name__)

_CFB = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
#: What the drawing puts before the compound file: a version, the frame's
#: four corners, numbers nobody has explained, the compound file's size.
HEADER = 128
#: The objects shown as a textured quad: their pixels are moved, never
#: drawn again (views.tool_controller), and never ride the vector overlay.
RASTERS = frozenset({"IMAGE", "OLE2FRAME"})
#: Longest side shown, in pixels: what every graphics card takes.
MAX_SIDE = 8192
#: id -> the pixels of every picture in use
_kept: "weakref.WeakValueDictionary" = weakref.WeakValueDictionary()
_END = 0xFFFFFFFA                            # this and above: no sector


def streams(data: bytes) -> dict[str, bytes]:
    """The streams of an OLE compound file, by name."""
    if data[:8] != _CFB:
        return {}
    size = 1 << struct.unpack_from("<H", data, 30)[0]
    if size not in (512, 4096):
        return {}
    directory, _sig, cutoff, mini_table, _n, more, _m = \
        struct.unpack_from("<7I", data, 48)

    def sector(n: int) -> bytes:
        return data[size * (n + 1):size * (n + 2)]

    tables = [n for n in struct.unpack_from("<109I", data, 76) if n < _END]
    while more < _END and len(tables) < len(data) // size:
        block = struct.unpack(f"<{size // 4}I", sector(more).ljust(size, b"\xff"))
        tables += [n for n in block[:-1] if n < _END]
        more = block[-1]
    fat: list[int] = []
    for n in tables:
        fat += struct.unpack(f"<{size // 4}I", sector(n).ljust(size, b"\xff"))

    def chain(n: int, table, room: bytes, unit: int, first: int) -> bytes:
        """The sectors from ``n`` on, a run of consecutive ones at a time."""
        out, seen = [], 0
        while n < len(table) and seen <= len(table):
            start = n
            while True:
                seen += 1
                after = table[n]
                if after != n + 1 or after >= len(table):
                    break
                n = after
            out.append(room[unit * (start + first):unit * (n + 1 + first)])
            n = after
        return b"".join(out)

    entries, raw = [], chain(directory, fat, data, size, 1)
    for at in range(0, len(raw) - 127, 128):
        length = struct.unpack_from("<H", raw, at + 64)[0]
        entries.append((raw[at:at + max(length - 2, 0)].decode("utf-16-le", "replace"),
                        raw[at + 66], *struct.unpack_from("<II", raw, at + 116)))
    if not entries:
        return {}
    small = chain(mini_table, fat, data, size, 1)
    mini_fat = struct.unpack(f"<{len(small) // 4}I", small[:len(small) // 4 * 4])
    mini = chain(entries[0][2], fat, data, size, 1)
    found = {}
    for name, kind, start, length in entries:
        if kind == 2 and name:
            whole = chain(start, mini_fat, mini, 64, 0) \
                if length < cutoff else chain(start, fat, data, size, 1)
            found.setdefault(name, whole[:length])
    return found


def _decoded(raw: bytes):
    """The Pillow image of a file's bytes, whichever of these it is."""
    from PIL import Image

    from core import metafile

    if raw[:4] == b"\xd7\xcd\xc6\x9a" or raw[:4] in (b"\x01\0\x09\0", b"\x02\0\x09\0"):
        return metafile.play_wmf(raw)
    if raw[40:44] == b" EMF":
        return metafile.play_emf(raw)
    if raw[:2] == b"BM":
        offset = struct.unpack_from("<I", raw, 10)[0]
        head = struct.unpack_from("<I", raw, 14)[0]
        if 14 + head <= offset <= len(raw):
            return metafile.dib_image(raw[14:offset], raw[offset:])
        return metafile.dib_image(raw[14:])
    if raw[:8] == b"\x89PNG\r\n\x1a\n" or raw[:3] in (b"\xff\xd8\xff", b"GIF"):
        image = Image.open(BytesIO(raw))
        if image.width * image.height > metafile.MAX_PIXELS:
            return None
        return image.convert("RGBA" if image.mode in ("P", "LA", "RGBA") else "RGB")
    return None


def _candidates(found: dict[str, bytes]):
    """What may be the picture, the likeliest first."""
    raw = found.get("CONTENTS", b"")
    if raw[:4] == b"\x6c\0\0\0" and raw[44:48] == b" EMF":
        # the size of an EMF header, a copy of it, and the whole file
        yield raw[112:] if raw[152:156] == b" EMF" else raw[4:]
    elif raw:
        yield raw
    raw = found.get("\x01Ole10Native", b"")
    if raw:
        yield raw[4:]                                # after its length
    for name in sorted(found):
        if name.startswith("\x02OlePres"):
            raw = found[name]
            if raw[:4] != b"\xff\xff\xff\xff" or len(raw) < 48:
                continue                             # no standard format
            form, extra = struct.unpack_from("<II", raw, 4)
            # the target device, whose length counts itself; seven numbers
            at = 8 + max(extra, 4) + 28
            size = struct.unpack_from("<I", raw, at - 4)[0]
            body = raw[at:at + size] if size else raw[at:]
            if form == 8:                            # a DIB, without the "BM"
                yield b"BM" + bytes(8) + struct.pack("<I", 0) + body
            else:
                yield body


def _binary(entity, enough: float = float("inf")) -> bytes:
    """The object's bytes, or at least the first ``enough`` of them. The
    drawing keeps them in lines of 127: a photo is tens of thousands."""
    tags = entity.acdb_ole2frame
    if tags is None:
        return b""
    if enough == float("inf"):
        return b"".join([tag.value for tag in tags if tag.code == 310])
    out, size = [], 0
    for tag in tags:
        if tag.code == 310:
            out.append(tag.value)
            size += len(tag.value)
            if size >= enough:
                break
    return b"".join(out)


def picture(entity):
    """The pixels of ``entity``'s picture -- an (H, W, 4) array, the top row
    first -- or None for an object whose looks cannot be read."""
    kept = getattr(entity, "_ingecad_picture", None)
    if kept is not None:
        return kept[0]
    import numpy as np

    pixels = None
    try:
        for raw in _candidates(streams(_binary(entity)[HEADER:])):
            image = _decoded(raw)
            if image is not None:
                shrink = -(-max(image.size) // MAX_SIDE)
                if shrink > 1:
                    image = image.reduce(shrink)
                pixels = np.array(image.convert("RGBA"))
                pixels.setflags(write=False)     # shared by every scene
                _kept[id(pixels)] = pixels
                break
    except Exception as exc:                 # noqa: BLE001 - a damaged object
        logger.warning("OLE2FRAME(#%s): %s", entity.dxf.handle, exc)
    # a drawing is shown many times: read once
    entity._ingecad_picture = (pixels,)
    return pixels


def corners(entity) -> Optional[list[tuple[float, float]]]:
    """Its frame: upper left, upper right, lower right, lower left."""
    data = _binary(entity, HEADER)
    if len(data) >= HEADER:
        v = struct.unpack_from("<12d", data, 2)
        points = [(v[i], v[i + 1]) for i in (0, 3, 6, 9)]
        if all(abs(c) < 1e18 for p in points for c in p) and len(set(points)) == 4:
            return points
    tags = entity.acdb_ole2frame
    a = tags.get_first_value(10, None) if tags is not None else None
    b = tags.get_first_value(11, None) if tags is not None else None
    if a is None or b is None or a[0] == b[0] or a[1] == b[1]:
        return None
    return [(a[0], a[1]), (b[0], a[1]), (b[0], b[1]), (a[0], b[1])]


def set_corners(entity, points) -> None:
    """Put the frame at ``points`` (as :func:`corners` gives them): in the
    object's header and in the two corners the DXF repeats."""
    from ezdxf.lldxf.types import DXFBinaryTag, DXFVertex

    tags = entity.acdb_ole2frame
    data = _binary(entity, HEADER)
    head = b""
    if len(data) >= HEADER:
        zs = struct.unpack_from("<12d", data, 2)[2::3]
        head = data[:2] + struct.pack(
            "<12d", *(v for (x, y), z in zip(points, zs) for v in (x, y, z)))
    at = 0
    for i, (code, value) in enumerate(tags):
        if code == 310 and at < len(head):
            piece = head[at:at + len(value)]
            tags[i] = DXFBinaryTag(310, piece + value[len(piece):])
            at += len(value)
        elif code in (10, 11):
            x, y = points[0 if code == 10 else 2]
            tags[i] = DXFVertex(code, (x, y, *tuple(value)[2:]))


def pixel_matrix(entity, width: int, height: int):
    """From pixels to the drawing, as ezdxf places an IMAGE: (0, 0) is the
    lower left corner. None for a frame without corners."""
    from ezdxf.math import Matrix44

    points = corners(entity)
    if points is None:
        return None
    (ax, ay), _b, (cx, cy), (dx, dy) = points
    return Matrix44([(cx - dx) / width, (cy - dy) / width, 0, 0,
                     (ax - dx) / height, (ay - dy) / height, 0, 0,
                     0, 0, 1, 0,
                     dx, dy, 0, 1])


def preload(document) -> None:
    """Read every picture of the drawing not read yet. Before the regen
    forks: each worker would read its own, every time."""
    try:
        frames = [e for e in _frames(document)
                  if getattr(e, "_ingecad_picture", None) is None]
    except RuntimeError:                 # edited meanwhile: read when drawn
        return
    if len(frames) < 2:
        for entity in frames:
            picture(entity)
        return
    from concurrent.futures import ThreadPoolExecutor

    # Pillow lets go of the interpreter while it paints
    with ThreadPoolExecutor(min(4, len(frames))) as pool:
        list(pool.map(picture, frames))


def kept() -> dict:
    """The pictures read so far, by id: a forked regen names them instead
    of sending their pixels back."""
    return dict(_kept)


def _frames(document) -> list:
    return [e for e in document.doc.entitydb.values()
            if e.is_alive and e.dxftype() == "OLE2FRAME"]


def name_pictures(document, scene) -> None:
    """Put each embedded picture's object in a scene instead of its pixels,
    for a process that has read the same drawing (core.ahead)."""
    if scene.images:
        names = {id(picture(e)): e.dxf.handle for e in _frames(document)}
        for image in scene.images:
            image.pixels = names.get(id(image.pixels), image.pixels)


def find_pictures(document, scene) -> None:
    """And there, the pixels again: this process's own, which its next
    regens will show too. KeyError when it has no such object."""
    named = [image for image in scene.images if isinstance(image.pixels, str)]
    if named:
        preload(document)
    for image in named:
        image.pixels = picture(document.doc.entitydb[image.pixels])
        if image.pixels is None:
            raise KeyError("a picture this process cannot read")


# -- what ezdxf leaves out ---------------------------------------------------------

def install() -> None:
    """Teach ezdxf's OLE2FRAME to be moved, copied and measured."""
    from ezdxf.entities.dxfentity import DXFEntity
    from ezdxf.entities.oleframe import OLE2Frame
    from ezdxf import disassemble
    from ezdxf.lldxf.tags import Tags
    from ezdxf.math import Vec3
    from ezdxf.path import make_path

    def transform(self, m):
        points = corners(self)
        if points is not None:
            moved = [m.transform(Vec3(x, y, 0)) for x, y in points]
            set_corners(self, [(p.x, p.y) for p in moved])
        self.post_transform(m)
        return self

    def copy_data(self, entity, copy_strategy=None) -> None:
        if self.acdb_ole2frame is not None:
            entity.acdb_ole2frame = Tags(self.acdb_ole2frame)
        kept = getattr(self, "_ingecad_picture", None)
        if kept is not None:
            entity._ingecad_picture = kept

    def boundary_path_wcs(self):
        points = corners(self) or []
        return [Vec3(p) for p in points + points[:1]]

    OLE2Frame.copy = DXFEntity.copy
    OLE2Frame.copy_data = copy_data
    OLE2Frame.transform = transform
    OLE2Frame.boundary_path_wcs = boundary_path_wcs

    # and its box, which picking, ZOOM and the viewports ask ezdxf for
    @make_path.register(OLE2Frame)
    def _from_ole(entity, **_kwargs):
        from ezdxf.path import Path, from_vertices

        points = entity.boundary_path_wcs()
        return from_vertices(points) if points else Path()

    disassemble._PRIMITIVE_CLASSES["OLE2FRAME"] = disassemble.ImagePrimitive
