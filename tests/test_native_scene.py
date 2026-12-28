# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The picture the native library helps to make is the one Python makes."""
import math
import random

import ezdxf
import numpy as np
import pytest

from core import native
from core.document import Document
from render import backend, batches, parallel
from render.backend import build_scene

compiled = pytest.mark.skipif(native.library() is None,
                              reason="native/build.sh has not been run")
HELP = ("path_segments", "fill_paths", "grid_order", "owner_runs")


def _drawing():
    rnd = random.Random(3)
    doc = ezdxf.new("R2018", setup=True)
    msp = doc.modelspace()
    doc.layers.add("OFF").off()
    for i in range(40):
        x = i * 3.0
        style = {"layer": f"L{i % 3}", "color": 256 if i % 4 else 1,
                 "lineweight": 50 if i % 5 == 0 else -1}
        msp.add_line((x, 0, 7), (x + 2, 5), dxfattribs=style)
        msp.add_lwpolyline([(x, 0), (x + 1, 3), (x + 2, 1)], close=bool(i % 2),
                           dxfattribs=style)
    msp.add_line((1, 1), (1, 1))                               # a dot
    msp.add_line((0, 0), (9, 9), dxfattribs={"layer": "OFF"})
    msp.add_line((0, 0), (9, 9), dxfattribs={"linetype": "DASHDOT"})
    msp.add_lwpolyline([(5, 5)])
    msp.add_lwpolyline([(0, 0, 0, 0, 1), (4, 4, 0, 0, -0.5), (8, 0)], close=True)
    msp.add_lwpolyline([(0, 0, .5, .5), (4, 4, .2, .1), (8, 0)])
    msp.add_lwpolyline([(0, 0), (4, 4), (0, 0)], close=True)   # closed already
    msp.add_lwpolyline([(0, 0), (4, 4), (8, 1)], dxfattribs={"extrusion": (0, 0, -1)})
    msp.add_circle((5, 5), 3)
    msp.add_spline([(0, 0), (3, 8), (6, 1), (9, 9)])
    msp.add_text("Baño Ø 8 %%c ñandú ÁÉ&@", height=2).set_placement((3, 30))
    msp.add_mtext("{\\fArial;Área ®}\\Ptechada", dxfattribs={"insert": (3, 50), "char_height": 3})
    # islands in islands, one that touches, one that sticks out, a crossed one
    hatch = msp.add_hatch(color=3)
    for x0, y0, size in ((0, 0, 40), (4, 4, 20), (8, 8, 5), (30, 30, 10), (35, 2, 12)):
        hatch.paths.add_polyline_path(
            [(x0, y0), (x0 + size, y0), (x0 + size, y0 + size), (x0, y0 + size)])
    hatch.paths.add_polyline_path([(1, 30), (9, 38), (9, 30), (1, 38)])
    for k in range(12):                       # more than 80 corners: z-order
        hatch = msp.add_hatch(color=4)
        ring = [(math.cos(a / 100 * math.tau) * (40 + rnd.random() * 30) + k * 90,
                 math.sin(a / 100 * math.tau) * (40 + rnd.random() * 30) + 200)
                for a in range(100)]
        rnd.shuffle(ring) if k % 6 == 5 else None
        hatch.paths.add_polyline_path(ring)
        for _ in range(k % 4):
            cx, cy = rnd.uniform(-25, 25) + k * 90, rnd.uniform(-25, 25) + 200
            hatch.paths.add_polyline_path(
                [(cx + math.cos(t) * 4, cy + math.sin(t) * 4) for t in range(6)])
    block = doc.blocks.new("B")
    block.add_line((0, 0), (1, 1))
    block.add_text("O8", height=1)
    msp.add_blockref("B", (50, 50), dxfattribs={"rotation": 30})
    msp.set_redraw_order([(e.dxf.handle, "1") for e in list(msp)[:3]])
    return Document(doc)


def _spelled(scene):
    out = {}
    for name in ("lines", "thick", "triangles", "points"):
        batch = getattr(scene, name)
        out[name] = batch.data.tobytes()
        out[name, "ranges"] = [(r.layer, int(r.first), int(r.count), r.lineweight, r.group)
                               for r in batch.ranges]
        for more in ("bounds", "text_height"):
            value = getattr(batch, more)
            out[name, more] = None if value is None else value.tobytes()
    out["owners"] = {h: [tuple(map(str, r)) for r in runs]
                     for h, runs in scene.handle_ranges.items()}
    out["extents"], out["skipped"] = scene.extents, scene.skipped
    return out


def _scene(document):
    random.seed(1)                            # ezdxf nudges the hatch patterns
    return _spelled(build_scene(document, "Model"))


@compiled
def test_the_scene_is_the_same_without_the_library(monkeypatch):
    document = _drawing()
    seen = []
    for name in HELP:
        real = getattr(native, name)
        monkeypatch.setattr(native, name, lambda *a, n=name, r=real: (
            lambda out: (out is not None and seen.append(n), out)[1])(r(*a)))
    ours = _scene(document)
    assert set(seen) == set(HELP)             # it did its part
    for name in HELP:
        monkeypatch.setattr(native, name, lambda *a: None)
    assert _scene(document) == ours


def test_the_strokes_of_the_model_are_ezdxfs(monkeypatch):
    document = _drawing()
    drawn = []
    real = backend.TolerantFrontend.draw_entity
    monkeypatch.setattr(backend.TolerantFrontend, "draw_entity",
                        lambda self, e, p: drawn.append(e.dxftype()) or real(self, e, p))
    ours = _scene(document)
    few = drawn.count("LINE")
    drawn.clear()
    monkeypatch.setattr(backend._PlainStrokes, "among", staticmethod(lambda f, es: es))
    assert _scene(document) == ours
    assert few <= 2 and drawn.count("LINE") > 40      # the dashed one, at most


def test_a_hidden_or_annotated_stroke_goes_the_long_way(monkeypatch):
    document = _drawing()
    line, other = [e for e in document.doc.modelspace() if e.dxftype() == "LINE"][:2]
    other.new_extension_dict()
    monkeypatch.setattr("core.isolate.hidden_handles", lambda d: {line.dxf.handle})
    scene = build_scene(document, "Model")
    assert line.dxf.handle not in scene.handle_ranges
    assert other.dxf.handle in scene.handle_ranges


@compiled
def test_what_the_library_is_not_sure_of_is_pythons():
    from ezdxf.npshapes import NumpyPath2d
    from ezdxf.path import Path

    path = Path((0, 0))
    path.line_to((1, 0))
    path.line_to((1, float("nan")))
    path = NumpyPath2d(path)
    assert native.fill_paths([path], 0.1, 0.0) is None
    assert native.path_segments(path, 0.1) is None
    assert native.grid_order(np.array([[0.0, np.nan]]), 1, (0, 0, 1, 1), 16) is None
    assert native.path_segments(NumpyPath2d(Path((2, 2))), 0.1) == b""


@compiled
def test_equal_owners_are_one_run_whatever_object_they_are():
    owners = ["A1", "".join(["A", "1"]), None, "B", "A1"]
    order = np.array([0, 1, 4, 2, 3])
    assert native.owner_runs(owners, order) == [("A1", 0, 3), ("B", 4, 1)] \
        == batches._owner_runs(tuple(owners), order)


def test_a_model_worth_spreading_depends_on_the_library(monkeypatch):
    seen = []
    monkeypatch.setattr(parallel, "_fork_and_merge",
                        lambda make, model, min_cost, *a, **k: seen.append(min_cost))
    lib = native.library()
    draw = parallel.draw_parallel
    for found in (None, object()):
        monkeypatch.setattr(native, "_library", found)
        draw(None, None, min_cost=None)
    monkeypatch.setattr(native, "_library", lib)
    assert seen == [parallel.MIN_COST, parallel.MIN_COST_NATIVE]
