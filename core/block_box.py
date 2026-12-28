# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The rectangle a block insert covers in plan, without expanding it.

ezdxf's answer (``bbox.extents(fast=True)``) copies and transforms every
object of the definition for every insert: 857 inserts of a building plan
took 4.3 s. Here a definition is walked once, reduced to the outline of its
points, and an insert only moves that outline. The answer is ezdxf's: what
cannot be moved as points -- a circle that becomes an ellipse, a leader
whose arrow keeps its size -- returns None, and the caller asks ezdxf as
before. (An arc of exactly a quarter turn may differ by a few hundredths of
its radius: ezdxf boxes its Bezier handles, and cuts it in one or two pieces
as the last decimal falls.)
"""
from __future__ import annotations

import copy
import math
import struct

import numpy as np
from ezdxf import bbox as ezbbox
from ezdxf.disassemble import make_primitive, recursive_decompose
from ezdxf.entities import LWPolyline
from ezdxf.protocols import SupportsVirtualEntities
from ezdxf.proxygraphic import ProxyGraphic

from core import ocs

#: points of these are carried by any plan transform
_AFFINE = frozenset({"LINE", "POINT", "SOLID", "TRACE", "3DFACE"})
#: by a move, a turn, a mirror and one scale
_SIMILAR = frozenset({"ARC", "ELLIPSE", "LWPOLYLINE", "POLYLINE", "HATCH",
                      "SPLINE", "TEXT", "MTEXT", "ATTRIB", "IMAGE",
                      "WIPEOUT"})
#: nothing to see: ezdxf gives them no box either
_NOTHING = frozenset({"ATTDEF", "SHAPE", "RAY", "XLINE"})
_DEPTH = 8

#: by a move, a turn and a mirror: the arrow of a leader keeps its size in any block
_STIFF = frozenset({"LEADER", "DIMENSION", "MULTILEADER", "MLEADER", "MLINE"})

AFFINE, SIMILAR, STIFF, TILTED = 0, 1, 2, 3


class _Unsure(Exception):
    """This one has to be asked to ezdxf."""


def shared_cache(document, name: str, also=0) -> dict:
    """What was learnt of the document's block definitions, for as long as
    none of them changes: ``blocks_revision`` is bumped by History.
    ``also``: another revision it depends on."""
    revision = getattr(document, "blocks_revision", 0), also
    found = getattr(document, name, None)
    if found is None or found[0] != revision:
        found = (revision, {})
        try:
            setattr(document, name, found)
        except Exception:
            pass
    return found[1]


def _outline(points: np.ndarray) -> np.ndarray:
    """The convex hull: the only points a box can lean on, however turned."""
    if len(points) < 9:
        return points
    angles = np.arange(16) * (math.tau / 16)
    ways = np.stack((np.cos(angles), np.sin(angles)))
    centre = points.mean(axis=0)
    ring = points[np.argmax((points - centre) @ ways, axis=0)]
    edges = np.roll(ring, -1, axis=0) - ring
    size = float(np.abs(points - centre).max())
    inside = np.ones(len(points), dtype=bool)
    for (x, y), (dx, dy) in zip(ring.tolist(), edges.tolist()):
        if dx or dy:
            cross = dx * (points[:, 1] - y) - dy * (points[:, 0] - x)
            inside &= cross > 1e-9 * size * math.hypot(dx, dy)
    left = sorted(set(map(tuple, points[~inside].tolist())))

    def half(row):
        out = []
        for p in row:
            while len(out) > 1 and (
                    (out[-1][0] - out[-2][0]) * (p[1] - out[-2][1])
                    - (out[-1][1] - out[-2][1]) * (p[0] - out[-2][0])) < 0:
                out.pop()
            out.append(p)
        return out

    return np.array(half(left) + half(left[::-1]))


def _points_of(e) -> tuple:
    """(kind of transform its points follow, points) of a plain object."""
    kind = e.dxftype()
    if kind == "LINE":
        a, b = e.dxf.start, e.dxf.end
        return AFFINE, ((a.x, a.y), (b.x, b.y))
    tilted = ocs.kind(e) == "tilted"
    if type(e) is LWPolyline and not e.has_width and not tilted:
        values = e.lwpoints.values
        if len(values) and not values[:, 4].any():
            xy = np.array(values[:, :2])
            if ocs.kind(e) == "flipped":
                xy[:, 0] *= -1.0
            return AFFINE, xy.tolist()
    if kind in _AFFINE:
        follows = AFFINE
    elif kind in _SIMILAR or (tilted and kind == "CIRCLE"):
        follows = SIMILAR
    else:
        raise _Unsure
    if tilted:
        follows = TILTED
    primitive = make_primitive(e)
    if primitive.is_empty:
        return AFFINE, ()
    if kind == "POINT":
        vertices = (e.dxf.location,)
    elif primitive.mesh:
        vertices = primitive.vertices()
    elif primitive.path:
        vertices = primitive.path.control_vertices()
    else:
        return AFFINE, ()
    return follows, [(v.x, v.y) for v in vertices]


class _Local:
    """A definition in its own coordinates."""

    def __init__(self) -> None:
        self.points: list = [[], [], [], []]        # by what they follow
        self.arrays: list = []
        self.circles: list = []                 # (x, y, r)

    def close(self) -> "_Local":
        for i, rows in enumerate(self.points):
            chunks = [np.array(rows, dtype=np.float64).reshape(-1, 2)]
            chunks += [a for follows, a in self.arrays if follows == i]
            self.points[i] = _outline(np.vstack(chunks))
        self.arrays = []
        self.circles = np.unique(
            np.array(self.circles, dtype=np.float64).reshape(-1, 3), axis=0)
        return self

    def placed(self, m) -> tuple:
        """[(kind, points)], circles, through the insert matrix ``m``."""
        a, b, c, d, dx, dy, even, sz = m
        if len(self.points[TILTED]) and (
                abs(math.hypot(a, b) - sz) > 1e-9 * sz):
            raise _Unsure                       # its height shows in plan
        if len(self.points[STIFF]) and abs(math.hypot(a, b) - 1.0) > 1e-9:
            raise _Unsure
        if not even and (len(self.circles)
                         or any(map(len, self.points[SIMILAR:]))):
            raise _Unsure
        turn, shift = np.array(((a, b), (c, d))), (dx, dy)
        points = [(i, p @ turn + shift)
                  for i, p in enumerate(self.points) if len(p)]
        circles = self.circles
        if len(circles):
            circles = np.column_stack((circles[:, :2] @ turn + shift,
                                       circles[:, 2] * math.hypot(a, b)))
        return points, circles


def _matrix(insert) -> tuple:
    m = tuple(insert.matrix44())
    a, b, c, d = m[0], m[1], m[4], m[5]
    xx, yy = a * a + b * b, c * c + d * d
    size = max(xx, yy)
    if not size or max(abs(m[8]), abs(m[9])) > 1e-12 * max(1.0, size):
        raise _Unsure                           # flat, or seen from the side
    even = abs(xx - yy) <= 1e-9 * size and abs(a * c + b * d) <= 1e-9 * size
    return a, b, c, d, m[12], m[13], even, abs(m[10])


def _expanded(out: _Local, e, at_least: int = AFFINE) -> None:
    """The simple objects ezdxf makes of ``e``, which nothing here moves."""
    for part in recursive_decompose([e]):
        kind = part.dxftype()
        if kind in _NOTHING:
            continue
        if kind == "CIRCLE" and ocs.is_planar(part):
            out.circles.append(ocs.circle_wcs(part))
            continue
        follows, points = _points_of(part)
        if at_least == STIFF and follows == TILTED:
            raise _Unsure
        out.points[max(follows, at_least)].extend(points)


def _local(block, cache: dict, walking: tuple):
    name = block.name
    if name in cache:
        found = cache[name]
        if found is None:
            raise _Unsure
        return found
    if name in walking or len(walking) > _DEPTH:
        raise _Unsure
    out = _Local()
    try:
        for e in block:
            kind = e.dxftype()
            if kind in _NOTHING:
                continue
            if kind == "CIRCLE" and ocs.is_planar(e):
                out.circles.append(ocs.circle_wcs(e))
            elif kind == "INSERT":
                try:
                    points, circles = _insert(e, cache, walking + (name,))
                except _Unsure:
                    if e.mcount > 1:
                        raise
                    # a stretched door: that one is expanded, here and once
                    _expanded(out, e)
                    continue
                out.arrays.extend(points)
                out.circles.extend(map(tuple, circles.tolist()))
            elif kind in _STIFF:
                _expanded(out, e, STIFF)
            elif isinstance(e, SupportsVirtualEntities) \
                    and kind not in _SIMILAR:
                raise _Unsure
            else:
                follows, points = _points_of(e)
                out.points[follows].extend(points)
        cache[name] = out.close()
    except Exception:
        cache[name] = None
        raise _Unsure from None
    return out


def _insert(insert, cache: dict, walking: tuple = ()) -> tuple:
    block = insert.block()
    if block is None or insert.mcount > 1:
        raise _Unsure
    points, circles = _local(block, cache, walking).placed(_matrix(insert))
    for attrib in insert.attribs:
        follows, more = _points_of(attrib)
        if len(more):
            points.append((follows, np.array(more)))
    return points, circles


def insert_extents(insert):
    """(x0, y0, x1, y1) of what ``insert`` draws, or None: ask ezdxf."""
    host = getattr(insert.doc, "_ingecad_document", None)
    if host is None:
        return None
    try:
        points, circles = _insert(insert, shared_cache(host, "_block_boxes"))
    except Exception:
        return None
    lows = [p.min(axis=0) for _k, p in points]
    highs = [p.max(axis=0) for _k, p in points]
    if len(circles):
        lows.append((circles[:, :2] - circles[:, 2:]).min(axis=0))
        highs.append((circles[:, :2] + circles[:, 2:]).max(axis=0))
    if not lows:
        return None
    box = (*np.min(lows, axis=0).tolist(), *np.max(highs, axis=0).tolist())
    return box if all(map(math.isfinite, box)) else None


def stroke_extents(entity):
    """(x0, y0, x1, y1) of a LINE or an LWPOLYLINE, or None: ask ezdxf."""
    try:
        _follows, points = _points_of(entity)
        xs, ys = zip(*points)
    except Exception:
        return None
    box = min(xs), min(ys), max(xs), max(ys)
    return box if all(map(math.isfinite, box)) else None


class _ProxyWalk(ProxyGraphic):
    """An object of another program carries its own picture, mostly lines:
    their points are kept as they are read, no entity is made of them."""

    def start(self, data: bytes) -> "_ProxyWalk":
        walk = copy.copy(self)
        walk._buffer, walk.matrices, walk.points = data, [], []
        return walk

    def _keep(self, data: bytes, again) -> object:
        count = struct.unpack_from("<L", data)[0]
        if self.matrices or not count or len(data) < 4 + 24 * count:
            return again(data)
        self.points.append(data[4:4 + 24 * count])
        self.fill = False
        return None

    def polyline(self, data: bytes):
        return self._keep(data, super().polyline)

    def polyline_with_normals(self, data: bytes):
        return self._keep(data, super().polyline_with_normals)

    def polygon(self, data: bytes):
        return self._keep(data, super().polygon)


def proxy_extents(entity):
    """(x0, y0, x1, y1) of an ACAD_PROXY_ENTITY's picture, or None."""
    host = getattr(entity.doc, "_ingecad_document", None)
    if host is None or not entity.proxy_graphic:
        return None
    try:
        cache = shared_cache(host, "_block_boxes")
        reader = cache.get(_ProxyWalk)
        if reader is None:
            # (its lists of layers and styles are the same for all of them)
            reader = cache[_ProxyWalk] = _ProxyWalk(b"", entity.doc)
        walk = reader.start(entity.proxy_graphic)
        others = ezbbox.extents(walk.virtual_entities(), fast=True)
    except Exception:
        return None
    corners = []
    if walk.points:
        points = np.frombuffer(b"".join(walk.points)).reshape(-1, 3)[:, :2]
        corners = [points.min(axis=0).tolist(), points.max(axis=0).tolist()]
    if others.has_data:
        corners += [(others.extmin.x, others.extmin.y),
                    (others.extmax.x, others.extmax.y)]
    if not corners:
        return None
    xs, ys = zip(*corners)
    return min(xs), min(ys), max(xs), max(ys)
