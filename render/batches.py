# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""CPU-side scene data: primitive buckets packed into GPU-ready arrays.

Coordinates arrive in world units as float64 (UTM drawings live near
E=500 000 — architectural principle #3). ``pack`` subtracts the scene origin
(the drawing's center) *in float64* and only then casts to float32, so the
precision loss lands in coordinates that are small by construction. The
viewport adds the origin back when building its matrix.

Vertex formats (colors as normalized uint8 — half the memory of floats):
- standard: [x f32, y f32, rgba u8x4]                     -> 12 bytes
- thick:    [x f32, y f32, nx f32, ny f32, rgba u8x4]     -> 20 bytes

Primitives are reordered by a coarse spatial grid inside each (layer, color,
lineweight, kind) bucket, and draw ranges carry world bounds so the viewport
can cull to the visible rect and skip illegible text (a cadastre's 43 M
glyph vertices are 90 % of the scene but invisible below a few pixels).
"""
from __future__ import annotations

import math
from array import array
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

VERTEX_DTYPE = np.dtype([("pos", "<f4", 2), ("rgba", "u1", 4)])          # 12 B
THICK_DTYPE = np.dtype([("pos", "<f4", 2), ("normal", "<f4", 2),
                        ("rgba", "u1", 4)])                              # 20 B

# AutoCAD LWT displays weights up to 0.25 mm as one pixel; above that the
# line grows with the weight. Same split here: thin -> GL_LINES, thick ->
# screen-constant quads expanded in the shader.
THIN_MAX_MM = 0.25

# Spatial grid resolution per axis for view culling.
GRID_DIV = 16


def parse_color(color: str) -> tuple[float, float, float, float]:
    """``#rrggbb`` or ``#rrggbbaa`` (ezdxf backend format) -> RGBA floats."""
    h = color.lstrip("#")
    r = int(h[0:2], 16) / 255.0
    g = int(h[2:4], 16) / 255.0
    b = int(h[4:6], 16) / 255.0
    a = int(h[6:8], 16) / 255.0 if len(h) >= 8 else 1.0
    return r, g, b, a


def _color_u8(color: str) -> np.ndarray:
    h = color.lstrip("#")
    r = int(h[0:2], 16)
    g = int(h[2:4], 16)
    b = int(h[4:6], 16)
    a = int(h[6:8], 16) if len(h) >= 8 else 255
    return np.array([r, g, b, a], dtype=np.uint8)


def _doubles() -> array:
    return array("d")


@dataclass
class Bucket:
    """Primitives of one (layer, color, lineweight, kind) group, float64."""

    layer: str
    color: str
    lineweight: float = 0.25                              # mm, resolved
    kind: str = ""          # "T" text glyphs, "TM" their masks, "X" XLINE, "R" RAY
    # DRAWORDER group: -1 sent to back, +1 brought to front, 0 default. The
    # packer sorts buckets by their dict key, and the backend puts this group
    # FIRST in that key, so back draws under everything and front over.
    group: int = 0
    # Coordinates as doubles in a row: a list of floats was four times that,
    # and a big plan has a hundred million of them.
    lines: array = field(default_factory=_doubles)        # x,y per endpoint
    triangles: array = field(default_factory=_doubles)    # x,y per corner
    points: array = field(default_factory=_doubles)       # x,y per point
    # Owner handle per PRIMITIVE (one entry per line/triangle/point). Survives
    # the grid sort and lets pack() build a handle -> vertex-runs map so the
    # viewport can hide an edited entity instantly, without a regen (the
    # surgical-display building block).
    lines_owner: list = field(default_factory=list)
    triangles_owner: list = field(default_factory=list)
    points_owner: list = field(default_factory=list)
    text_height_sum: float = 0.0                          # glyph extents, world
    text_count: int = 0

    @property
    def avg_text_height(self) -> float:
        return self.text_height_sum / self.text_count if self.text_count else 0.0


@dataclass
class DrawRange:
    """A contiguous vertex run inside a packed array."""

    layer: str
    first: int  # vertex index (not byte index)
    count: int
    lineweight: float = 0.25  # mm; drives u_half_world for thick ranges
    group: int = 0            # DRAWORDER group: -1 back, 0, +1 front


class Batch:
    """One primitive type packed: interleaved array + culling metadata."""

    def __init__(self, data: np.ndarray, ranges: list[DrawRange],
                 bounds: Optional[np.ndarray] = None,
                 is_text: Optional[np.ndarray] = None,
                 text_height: Optional[np.ndarray] = None) -> None:
        self.data = data                    # structured array
        self.ranges = ranges
        # Parallel arrays for vectorized culling (one row per range):
        n = len(ranges)
        self.firsts = np.fromiter((r.first for r in ranges), np.int64, n)
        self.counts = np.fromiter((r.count for r in ranges), np.int64, n)
        self.groups = np.fromiter((r.group for r in ranges), np.int8, n)
        self.bounds = bounds                # (n, 4) world min_x,min_y,max_x,max_y
        self.is_text = is_text              # (n,) bool
        self.text_height = text_height      # (n,) avg glyph height, world units

    @property
    def vertex_count(self) -> int:
        return len(self.data)

    def positions(self) -> np.ndarray:
        """(N, 2) float32 view of the vertex positions (tests, picking)."""
        return self.data["pos"]

    def group_set(self) -> set:
        """The DRAWORDER groups this batch has ranges in."""
        return set(np.unique(self.groups).tolist()) if len(self.groups) else set()

    def group_runs(self, group: Optional[int]) -> list[tuple[int, int]]:
        """Merged (first, count) vertex runs of one DRAWORDER group, or of
        all with None."""
        if group is None:
            return [(0, self.vertex_count)] if self.vertex_count else []
        idx = np.flatnonzero(self.groups == group)
        if not len(idx):
            return []
        firsts, ends = self.firsts[idx], (self.firsts + self.counts)[idx]
        cut = np.flatnonzero(firsts[1:] != ends[:-1]) + 1
        starts = np.concatenate(([0], cut))
        stops = np.concatenate((cut, [len(idx)])) - 1
        return [(int(firsts[a]), int(ends[b] - firsts[a]))
                for a, b in zip(starts, stops)]

    def visible_runs(self, view_rect, px_per_unit: float,
                     min_text_px: float,
                     group: Optional[int] = None) -> list[tuple[int, int]]:
        """Merged (first, count) vertex runs to draw for this view; only
        those of DRAWORDER ``group`` when given."""
        if not len(self.ranges):
            return []
        if self.bounds is None:
            if group is None or (self.groups == group).all():
                return [(0, self.vertex_count)]
            vis = self.groups == group
        else:
            x0, y0, x1, y1 = view_rect
            vis = (
                (self.bounds[:, 0] <= x1) & (self.bounds[:, 2] >= x0)
                & (self.bounds[:, 1] <= y1) & (self.bounds[:, 3] >= y0)
            )
            if group is not None:
                vis &= self.groups == group
        if self.is_text is not None and min_text_px > 0.0:
            # A zero height means the metric was never fed for that range —
            # an MTEXT's background-mask quad arrives through a path that
            # carries no glyph height. Culling must act only where the
            # metric exists, or the mask vanishes at EVERY zoom while its
            # text draws.
            legible = ((self.text_height <= 0.0)
                       | (self.text_height * px_per_unit >= min_text_px))
            vis &= ~self.is_text | legible
        idx = np.nonzero(vis)[0]
        if len(idx) == 0:
            return []
        firsts = self.firsts[idx]
        counts = self.counts[idx]
        # Merge runs that are contiguous in the buffer into single draws.
        breaks = np.nonzero(firsts[1:] != firsts[:-1] + counts[:-1])[0] + 1
        starts = np.concatenate(([0], breaks))
        ends = np.concatenate((breaks, [len(idx)]))
        return [
            (int(firsts[s]), int(firsts[e - 1] + counts[e - 1] - firsts[s]))
        for s, e in zip(starts, ends)]


def _empty_batch(dtype=VERTEX_DTYPE) -> Batch:
    return Batch(np.empty(0, dtype=dtype), [])


def part_of(scene: "Scene", handles) -> "Optional[Scene]":
    """The picture of ``handles`` alone, cut out of a packed scene: what
    tessellating them again would give, without doing it. None if the scene
    shows none of them. For drawing whole (no culling data, no owners);
    raster images stay behind."""
    runs: dict[str, list] = {}
    for handle in handles:
        for name, first, count in scene.handle_ranges.get(handle, ()):
            runs.setdefault(name, []).append((first, count))
    if not runs:
        return None
    parts, corners = {}, []
    for name in ("lines", "thick", "triangles", "points"):
        batch = getattr(scene, name)
        if name not in runs:
            parts[name] = _empty_batch(batch.data.dtype)
            continue
        run = np.array(sorted(runs[name]), dtype=np.int64)      # drawing order
        firsts, counts = run[:, 0], run[:, 1]
        starts = np.concatenate(([0], np.cumsum(counts)))
        total = int(starts[-1])
        data = batch.data[np.repeat(firsts - starts[:-1], counts)
                          + np.arange(total)]
        corners.append(data["pos"].min(axis=0))
        corners.append(data["pos"].max(axis=0))
        # one draw per run of a DRAWORDER group and lineweight; a run of an
        # owner may cross cells of the grid, never a bucket, so its first
        # vertex names both
        own = np.searchsorted(batch.firsts, firsts, side="right") - 1
        weights = np.array([r.lineweight for r in batch.ranges])[own]
        groups = batch.groups[own]
        new = np.concatenate(([True], (weights[1:] != weights[:-1])
                              | (groups[1:] != groups[:-1])))
        begin = np.flatnonzero(new)
        end = np.concatenate((begin[1:], [len(run)]))
        parts[name] = Batch(data, [
            DrawRange("", int(starts[b]), int(starts[e] - starts[b]),
                      float(weights[b]), int(groups[b])) for b, e in zip(begin, end)])
    ox, oy = scene.origin
    low, high = np.min(corners, axis=0), np.max(corners, axis=0)
    return Scene(origin=scene.origin,
                 extents=(ox + float(low[0]), oy + float(low[1]),
                          ox + float(high[0]), oy + float(high[1])),
                 flatten=scene.flatten, **parts)


@dataclass
class SceneImage:
    """One raster IMAGE: a textured quad, positioned like everything else
    (float64 corners minus the scene origin, stored float32)."""

    pixels: "np.ndarray"          # (H, W, 4) uint8 RGBA, row 0 = top
    corners: "np.ndarray"         # (4, 2) float32, origin-relative, CCW from
                                  # the image's top-left pixel corner
    handle: str | None = None
    group: int = 0                # DRAWORDER group, like Bucket.group


@dataclass
class Scene:
    """Everything the viewport needs to draw one document."""

    origin: tuple[float, float]                    # float64 world center
    extents: tuple[float, float, float, float]     # world min_x, min_y, max_x, max_y
    lines: Batch                                   # thin lines
    thick: Batch                                   # lineweight quads
    triangles: Batch
    points: Batch
    # Entities the tolerant frontend could not draw ("TYPE(#handle): why").
    skipped: list[str] = field(default_factory=list)
    # Paperspace layout shown instead of an empty modelspace, if any.
    layout_name: Optional[str] = None
    # Canvas color for that layout (RGBA floats); None = viewport default.
    background: Optional[tuple[float, float, float, float]] = None
    # Paper sheet of a paperspace layout, from core.layouts.paper_frame():
    # {"sheet": (x0, y0, x1, y1), "printable": (...) | None} in layout units.
    paper: Optional[dict] = None
    # Flattening distance used for the build (reused by overlay regens).
    flatten: float = 0.01
    # handle -> [(batch_name, first_vertex, count)] for surgical hiding.
    handle_ranges: dict = field(default_factory=dict)
    # Handles currently hidden (edited entities awaiting the next regen).
    hidden: set = field(default_factory=set)
    # Raster IMAGE entities, drawn as textured quads (under the vectors for
    # group <= 0, over them for group > 0 — the DRAWORDER split).
    images: list = field(default_factory=list)
    # XLINEs and RAYs: [ConstructionLine], so the viewport can carry them on
    # past their baked ends to the edge of any view (#104).
    construction: list = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return (
            self.lines.vertex_count == 0
            and self.thick.vertex_count == 0
            and self.triangles.vertex_count == 0
            and self.points.vertex_count == 0
        )


#: Bucket kinds of the construction lines: XLINE both ways, RAY one way.
CONSTRUCTION_KINDS = ("X", "R")


@dataclass
class ConstructionLine:
    """One XLINE or RAY as baked: the segment from ``lo`` to ``hi`` (world,
    float64), with ``hi`` the far end of a RAY. Past it the line goes on."""

    handle: Optional[str]
    lo: tuple[float, float]
    hi: tuple[float, float]
    ray: bool
    rgba: tuple[int, int, int, int]


def construction_lines(buckets) -> list[ConstructionLine]:
    """The construction lines among ``buckets``, one per entity.

    ezdxf bakes an XLINE as a segment of a fixed length (#98 made it ten
    drawing diagonals), so zooming out far enough showed its ends (#104).
    The baked segment stays -- it carries the linetype, the selection and
    the surgical hiding -- and the viewport draws the rest from these.
    A dashed line arrives as many collinear dashes of one owner, in order
    from the line's start; they fold into one entry."""
    out: list[ConstructionLine] = []
    for bucket in buckets:
        if bucket.kind not in CONSTRUCTION_KINDS or not bucket.lines:
            continue
        xy = np.asarray(bucket.lines, dtype=np.float64).reshape(-1, 2, 2)
        owners = bucket.lines_owner
        rgba = tuple(int(c) for c in _color_u8(bucket.color))
        start = 0
        while start < len(xy):
            p0, p1 = xy[start]
            d = p1 - p0
            length = float(np.hypot(*d))
            end = start + 1
            if length <= 0.0 or not np.isfinite(length):
                start = end
                continue
            d /= length
            owner = owners[start] if start < len(owners) else None
            # the following dashes of the same line: same owner, on the line
            while end < len(xy):
                if (end < len(owners) and owners[end] != owner):
                    break
                q = xy[end] - p0
                if (abs(q[:, 0] * d[1] - q[:, 1] * d[0]) > 1e-9 * (
                        length + np.abs(q).max())).any():
                    break
                end += 1
            t = (xy[start:end].reshape(-1, 2) - p0) @ d
            lo, hi = p0 + d * t.min(), p0 + d * t.max()
            out.append(ConstructionLine(
                owner, (float(lo[0]), float(lo[1])),
                (float(hi[0]), float(hi[1])), bucket.kind == "R", rgba))
            start = end
    return out


def construction_extensions(lines, rect, skip=()) -> list[tuple]:
    """What lies past the baked ends of ``lines`` inside the world ``rect``
    (x0, y0, x1, y1): [(x0, y0, x1, y1, rgba)], ready to draw. The pieces
    are clipped to the rect, so their coordinates stay as small as the view
    and float32 holds them at any zoom. ``skip``: handles to leave out
    (hidden while edited)."""
    rx0, ry0, rx1, ry1 = rect
    out = []
    for line in lines:
        if line.handle is not None and line.handle in skip:
            continue
        (ax, ay), (bx, by) = line.lo, line.hi
        dx, dy = bx - ax, by - ay
        length = math.hypot(dx, dy)
        if length <= 0.0:
            continue
        dx, dy = dx / length, dy / length
        # Liang-Barsky: the parameter span of the line inside the rect
        t0, t1 = -math.inf, math.inf
        for p, q0, q1 in ((dx, rx0 - ax, rx1 - ax), (dy, ry0 - ay, ry1 - ay)):
            if abs(p) < 1e-15:
                if q0 > 0.0 or q1 < 0.0:
                    break
                continue
            a, b = sorted((q0 / p, q1 / p))
            t0, t1 = max(t0, a), min(t1, b)
        else:
            if t0 >= t1:
                continue
            spans = [(length, math.inf)] if line.ray else [
                (-math.inf, 0.0), (length, math.inf)]
            for s0, s1 in spans:
                u0, u1 = max(t0, s0), min(t1, s1)
                if u0 < u1:
                    out.append((ax + dx * u0, ay + dy * u0,
                                ax + dx * u1, ay + dy * u1, line.rgba))
    return out


def _grid_cells(prims_xy: np.ndarray, extents, verts_per_prim: int) -> np.ndarray:
    """Cell id per primitive from its first vertex (cheap, good enough)."""
    min_x, min_y, max_x, max_y = extents
    w = max(max_x - min_x, 1e-12)
    h = max(max_y - min_y, 1e-12)
    p0 = prims_xy[::verts_per_prim]
    cx = np.clip(((p0[:, 0] - min_x) / w * GRID_DIV).astype(np.int32), 0, GRID_DIV - 1)
    cy = np.clip(((p0[:, 1] - min_y) / h * GRID_DIV).astype(np.int32), 0, GRID_DIV - 1)
    return cy * GRID_DIV + cx


def _by_cell(xy: np.ndarray, extents, per: int) -> tuple[np.ndarray, np.ndarray]:
    """(cells, order): the primitives sorted by cell, as they came inside it."""
    from core import native

    found = native.grid_order(xy, per, extents, GRID_DIV)
    if found is not None:
        return found
    cells = _grid_cells(xy, extents, per)
    order = np.argsort(cells, kind="stable")
    return cells[order], order


def _owner_runs(owners: list, order: np.ndarray) -> list:
    """[(owner, first, count)]: who the primitives are of, in that order."""
    from core import native

    found = native.owner_runs(owners, order)
    if found is not None:
        return found
    runs, i, n = [], 0, len(order)
    mine = [owners[k] for k in order.tolist()]
    while i < n:
        j = i
        while j < n and mine[j] == mine[i]:
            j += 1
        if mine[i] is not None:
            runs.append((mine[i], i, j - i))
        i = j
    return runs


def _pack_standard(
    buckets: list[Bucket], attr: str, verts_per_prim: int,
    origin: tuple[float, float], extents,
    batch_name: str = "", handle_ranges: Optional[dict] = None,
) -> Batch:
    ox, oy = origin
    chunks: list[np.ndarray] = []
    ranges: list[DrawRange] = []
    bounds: list[np.ndarray] = []
    is_text: list[bool] = []
    text_h: list[float] = []
    first = 0
    for bucket in buckets:
        coords = getattr(bucket, attr)
        if not coords:
            continue
        if attr == "lines" and bucket.lineweight > THIN_MAX_MM:
            continue  # packed as quads by _pack_thick
        xy = np.asarray(coords, dtype=np.float64).reshape(-1, 2)
        n_prims = len(xy) // verts_per_prim
        # Spatial order inside the bucket, so cell ranges are contiguous.
        cells, order = _by_cell(xy, extents, verts_per_prim)
        xy = xy.reshape(n_prims, verts_per_prim, 2)[order]

        verts = np.empty(n_prims * verts_per_prim, dtype=VERTEX_DTYPE)
        flat = xy.reshape(-1, 2)
        verts["pos"][:, 0] = flat[:, 0] - ox  # float64 math, float32 store
        verts["pos"][:, 1] = flat[:, 1] - oy
        verts["rgba"] = _color_u8(bucket.color)
        chunks.append(verts)

        # Record which vertex runs belong to each entity handle (for the
        # viewport's surgical hide). Owners follow the same grid permutation.
        owners = getattr(bucket, attr + "_owner")
        if owners and handle_ranges is not None:
            for h, i, count in _owner_runs(owners, order):
                handle_ranges.setdefault(h, []).append(
                    (batch_name, first + i * verts_per_prim, count * verts_per_prim))

        # One range per occupied cell.
        cell_breaks = np.nonzero(cells[1:] != cells[:-1])[0] + 1
        starts = np.concatenate(([0], cell_breaks))
        ends = np.concatenate((cell_breaks, [n_prims]))
        for s, e in zip(starts, ends):
            block = xy[s:e].reshape(-1, 2)
            ranges.append(DrawRange(
                bucket.layer,
                first + s * verts_per_prim,
                (e - s) * verts_per_prim,
                bucket.lineweight,
                bucket.group,
            ))
            bounds.append(np.array([
                block[:, 0].min(), block[:, 1].min(),
                block[:, 0].max(), block[:, 1].max(),
            ]))
            is_text.append(bucket.kind == "T")
            text_h.append(bucket.avg_text_height)
        first += n_prims * verts_per_prim
    if not chunks:
        return _empty_batch()
    return Batch(
        np.concatenate(chunks),
        ranges,
        np.vstack(bounds),
        np.asarray(is_text, dtype=bool),
        np.asarray(text_h, dtype=np.float64),
    )


#: The six corner offsets of a thick dot, in the triangle order of a segment
_DOT_CORNERS = np.array([(-1, 1), (-1, -1), (1, 1), (1, 1), (-1, -1), (1, -1)],
                        dtype=np.float32)


#: Longest miter, in half widths: past it (a corner narrower than about 29
#: degrees) the corner keeps its notch rather than grow a long spike.
_MITER_LIMIT = 4.0


def _mitered_normals(seg: np.ndarray, normal: np.ndarray, dot: np.ndarray,
                     owners) -> tuple[np.ndarray, np.ndarray]:
    """Start and end offset vectors of each thick segment, mitered where it
    continues the one before it (same owner, same point).

    Each segment was a rectangle ending square at the vertex, so a polyline
    with a lineweight showed a notch at every corner. Where two segments
    meet, both now end on the miter vector (n1 + n2) / (1 + n1.n2), which
    the shader scales by the half width like any normal: the two quads
    become trapezoids that close the corner, with no vertex added. A
    closed polyline's last segment joins its first.
    """
    start_n = normal.copy()
    end_n = normal.copy()
    n = len(seg)
    if n < 2:
        return start_n, end_n
    joint = ((seg[:-1, 1] == seg[1:, 0]).all(axis=1)
             & ~dot[:-1] & ~dot[1:])
    if owners is not None:
        joint &= owners[:-1] == owners[1:]
    a = np.flatnonzero(joint)                     # segment a joins a + 1
    b = a + 1
    # closed chains: a run of joined segments whose end is its start
    first = np.flatnonzero(np.concatenate(([True], ~joint)))
    last = np.flatnonzero(np.concatenate((~joint, [True])))
    closed = ((seg[last, 1] == seg[first, 0]).all(axis=1)
              & (last > first) & ~dot[first] & ~dot[last])
    if owners is not None:
        closed &= owners[last] == owners[first]
    a = np.concatenate((a, last[closed]))
    b = np.concatenate((b, first[closed]))
    if not len(a):
        return start_n, end_n
    na, nb = normal[a], normal[b]
    denom = 1.0 + (na * nb).sum(axis=1)
    ok = denom > 2.0 / (_MITER_LIMIT * _MITER_LIMIT)
    miter = (na[ok] + nb[ok]) / denom[ok, None]
    end_n[a[ok]] = miter
    start_n[b[ok]] = miter
    return start_n, end_n


def _pack_thick(
    buckets: list[Bucket], origin: tuple[float, float], extents,
    batch_name: str = "", handle_ranges: Optional[dict] = None,
) -> Batch:
    """Thick line segments -> quads (2 triangles, 6 vertices) per segment.

    Each vertex stores the segment point plus a unit perpendicular; the
    shader expands it by the half lineweight in world units, so thickness
    stays constant in pixels at any zoom (AutoCAD LWT display).

    Records owner runs like :func:`_pack_standard` does. Skipping that was a
    real bug: this batch holds every entity whose lineweight is above
    ``THIN_MAX_MM``, and ``Viewport.hide_handles`` silently ignores a handle it
    cannot find, so erasing left thick strokes on screen until the next regen.
    """
    ox, oy = origin
    chunks: list[np.ndarray] = []
    ranges: list[DrawRange] = []
    bounds: list[np.ndarray] = []
    first = 0
    for bucket in buckets:
        if not bucket.lines or bucket.lineweight <= THIN_MAX_MM:
            continue
        seg = np.asarray(bucket.lines, dtype=np.float64).reshape(-1, 2, 2)
        d = seg[:, 1] - seg[:, 0]
        length = np.hypot(d[:, 0], d[:, 1])
        owners = bucket.lines_owner
        owner_arr = (np.asarray(owners, dtype=object)
                     if owners and len(owners) == len(seg) else None)
        dot = length == 0.0
        normal = np.column_stack((-d[:, 1], d[:, 0])) / np.where(
            dot, 1.0, length)[:, None]
        # in drawing order, before the grid sort scatters a polyline
        start_n, end_n = _mitered_normals(seg, normal, dot, owner_arr)
        if handle_ranges is None:
            owner_arr = None
        cells, order = _by_cell(seg.reshape(-1, 2), extents, 2)
        seg, dot = seg[order], dot[order]
        start_n, end_n = start_n[order], end_n[order]

        p0 = seg[:, 0] - (ox, oy)
        p1 = seg[:, 1] - (ox, oy)
        n_seg = len(seg)
        verts = np.empty((n_seg, 6), dtype=THICK_DTYPE)
        # Triangle pair: (p0,+n) (p0,-n) (p1,+n) / (p1,+n) (p0,-n) (p1,-n)
        corners = ((p0, start_n, 1), (p0, start_n, -1), (p1, end_n, 1),
                   (p1, end_n, 1), (p0, start_n, -1), (p1, end_n, -1))
        for i, (p, n, sign) in enumerate(corners):
            verts["pos"][:, i] = p
            verts["normal"][:, i] = n * sign
        if dot.any():
            # A zero-length segment is a linetype's dot (#87): a square as
            # wide as the pen, its corners pushed out diagonally by the
            # same half width the shader gives a line.
            verts["normal"][dot] = _DOT_CORNERS
        verts["rgba"] = _color_u8(bucket.color)
        chunks.append(verts.reshape(-1))

        # Six vertices per segment, so a run of k segments is 6k vertices.
        if owner_arr is not None:
            for h, i, count in _owner_runs(owners, order):
                handle_ranges.setdefault(h, []).append(
                    (batch_name, first + i * 6, count * 6))

        cell_breaks = np.nonzero(cells[1:] != cells[:-1])[0] + 1
        starts = np.concatenate(([0], cell_breaks))
        ends = np.concatenate((cell_breaks, [n_seg]))
        for s, e in zip(starts, ends):
            block = seg[s:e].reshape(-1, 2)
            ranges.append(DrawRange(
                bucket.layer, first + s * 6, (e - s) * 6, bucket.lineweight,
                bucket.group))
            bounds.append(np.array([
                block[:, 0].min(), block[:, 1].min(),
                block[:, 0].max(), block[:, 1].max(),
            ]))
        first += n_seg * 6
    if not chunks:
        return _empty_batch(THICK_DTYPE)
    return Batch(np.concatenate(chunks), ranges, np.vstack(bounds))


#: Coordinates at or beyond this magnitude cannot be geometry: AutoCAD writes
#: ±1e20 into $EXTMIN/$EXTMAX to mean "no extents recorded", and no physical
#: drawing reaches 1e15 (the Earth in micrometres is 4e13).
_COORD_LIMIT = 1e15

#: How far outside the drawing's own declared extents a vertex may still sit,
#: as a multiple of that box's span. Generous, because $EXTMIN/$EXTMAX can lag
#: behind the geometry — it only has to be tighter than the corruption.
_HINT_MARGIN = 1.0

#: Fraction of vertices the declared box must accept before we believe it.
_HINT_MIN_KEPT = 0.95


def _world_extents(
    buckets: list[Bucket],
    hint: Optional[tuple[float, float, float, float]] = None,
) -> tuple[float, float, float, float]:
    """World bounds, robust against corrupt coordinates.

    One bad vertex used to swallow the drawing. Two real cases:
    PTL-026-COFOPRI-01-OJAMOQ.dwg arrived with LAYOUT extents at 6.7e301 and
    polyline vertices at 8.9e21, PLANTA Y PERFIL SEDAPAR.dwg with vertices at
    7.6e19 and more around 1e9. Raw min/max framed a box astronomically wide,
    Zoom Extents fitted *that*, and thousands of entities collapsed below one
    pixel: a blank canvas holding a complete drawing.

    Neither a magnitude cut nor a statistical one is enough on its own. The
    corruption overlaps plausible values (1e5 in a UTM drawing), and clipping by
    how far a vertex sits from the bulk throws away legitimate far-off details.
    So the drawing's own ``$EXTMIN``/``$EXTMAX`` is the reference when it is
    usable — the CAD application recorded it, and on every real file checked here
    it matched ODA File Converter exactly. Without it, only the impossible
    magnitudes go.

    NaN and inf are always dropped; they poison min/max on contact.
    """
    lo_hi = None
    if hint is not None and all(np.isfinite(hint)):
        hx0, hy0, hx1, hy1 = hint
        if hx1 > hx0 and hy1 > hy0 and max(abs(hx1 - hx0), abs(hy1 - hy0)) < _COORD_LIMIT:
            mx = _HINT_MARGIN * (hx1 - hx0)
            my = _HINT_MARGIN * (hy1 - hy0)
            lo_hi = (hx0 - mx, hy0 - my, hx1 + mx, hy1 + my)

    # Construction lines reach far past the drawing on purpose and are no
    # part of its extents (AutoCAD's Zoom Extents leaves them out too) --
    # unless they are all there is.
    finite = [b for b in buckets if b.kind not in CONSTRUCTION_KINDS]
    if any(b.lines or b.triangles or b.points for b in finite):
        buckets = finite
    for use_hint in (lo_hi is not None, False):
        min_x = min_y = np.inf
        max_x = max_y = -np.inf
        kept = total = 0
        for bucket in buckets:
            for coords in (bucket.lines, bucket.triangles, bucket.points):
                if not coords:
                    continue
                xy = np.asarray(coords, dtype=np.float64).reshape(-1, 2)
                keep = np.isfinite(xy).all(axis=1)
                if use_hint:
                    keep &= ((xy[:, 0] >= lo_hi[0]) & (xy[:, 0] <= lo_hi[2])
                             & (xy[:, 1] >= lo_hi[1]) & (xy[:, 1] <= lo_hi[3]))
                else:
                    keep &= (np.abs(xy) < _COORD_LIMIT).all(axis=1)
                total += len(xy)
                n = int(keep.sum())
                if not n:
                    continue
                kept += n
                good = xy[keep]
                min_x = min(min_x, good[:, 0].min())
                min_y = min(min_y, good[:, 1].min())
                max_x = max(max_x, good[:, 0].max())
                max_y = max(max_y, good[:, 1].max())
        # A declared box that rejects a real slice of the drawing is stale or
        # wrong, not a filter: distrust it and fall back to magnitude only.
        if not use_hint or (total and kept >= _HINT_MIN_KEPT * total):
            break

    if min_x > max_x:  # nothing drawable
        return (0.0, 0.0, 0.0, 0.0)
    return (float(min_x), float(min_y), float(max_x), float(max_y))


def pack(buckets: dict[tuple, Bucket],
         extents_hint: Optional[tuple[float, float, float, float]] = None,
         images: Optional[list] = None) -> Scene:
    """Pack backend buckets into a Scene, origin at the drawing's center.

    ``extents_hint`` is the drawing's declared ``$EXTMIN``/``$EXTMAX``, used to
    tell corrupt coordinates from far-off geometry. See :func:`_world_extents`.
    """
    # Stable order: by layer then color, so ranges group per layer for the
    # future visibility toggle. Within each DRAWORDER group: ordinary fills
    # first, then text background masks (kind "TM"), then glyphs (kind "T")
    # LAST. Batching by (layer, color) destroys the file's entity order, and
    # both halves of that order matter on a real sheet: the title block's
    # WIPEOUT (layer "0", paper white) sorted after the labels of layer
    # "-Textos" and erased them, and a leader label's own background mask
    # (white on a sheet) sorted after its black glyphs and erased itself.
    _KIND_RANK = {"": 0, "TM": 1, "T": 2}
    ordered = [buckets[k]
               for k in sorted(buckets,
                               key=lambda k: (k[0],
                                              _KIND_RANK.get(k[-1], 0),
                                              k[1:]))]
    extents = _world_extents(ordered, extents_hint)
    if images:
        # Image corners count as geometry: zoom extents must include them
        # even in a drawing that is nothing but the scanned sheet.
        xs = [c[0] for im in images for c in im["corners"]]
        ys = [c[1] for im in images for c in im["corners"]]
        if not ordered:
            extents = (min(xs), min(ys), max(xs), max(ys))
        else:
            extents = (min(extents[0], *xs), min(extents[1], *ys),
                       max(extents[2], *xs), max(extents[3], *ys))
    origin = ((extents[0] + extents[2]) / 2.0, (extents[1] + extents[3]) / 2.0)
    hr: dict = {}
    scene = Scene(
        origin=origin,
        extents=extents,
        lines=_pack_standard(ordered, "lines", 2, origin, extents, "lines", hr),
        thick=_pack_thick(ordered, origin, extents, "thick", hr),
        triangles=_pack_standard(ordered, "triangles", 3, origin, extents,
                                 "triangles", hr),
        points=_pack_standard(ordered, "points", 1, origin, extents, "points", hr),
    )
    scene.handle_ranges = hr
    scene.construction = construction_lines(ordered)
    for im in images or []:
        corners = np.asarray(im["corners"], dtype=np.float64)
        corners[:, 0] -= origin[0]
        corners[:, 1] -= origin[1]
        scene.images.append(SceneImage(
            pixels=im["pixels"], corners=corners.astype(np.float32),
            handle=im.get("handle"), group=im.get("group", 0)))
    return scene
