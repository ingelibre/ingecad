# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The two short cuts of the regen draw what the long way draws.

Pattern dashes come from the native library (core.native.hatch_dashes) and
the plain lines of a block from their stored points (backend._PlainStrokes).
Both promise the same numbers to the last bit, so nothing here is "close".
"""
from __future__ import annotations

import random

import numpy as np
import pytest

from core import native
from core.document import Document
from render import backend

needs_library = pytest.mark.skipif(native.library() is None,
                                   reason="native library not built")


@pytest.fixture(autouse=True)
def one_process(monkeypatch):
    monkeypatch.setenv("INGECAD_SERIAL_REGEN", "1")


def _scene(document):
    random.seed(7)                  # ezdxf shifts a pattern's origin at random
    scene = backend.build_scene(document, "Model")
    return ([getattr(scene, k).data.tobytes() for k in ("lines", "triangles", "points")],
            scene.handle_ranges)


def _hatches() -> Document:
    document = Document.new()
    msp = document.doc.modelspace()
    names = ["ANSI31", "ANSI37", "AR-CONC", "DOTS", "BRICK", "HONEY"]
    for i, name in enumerate(names):
        x, y = 500_000.0 + 30 * i, 8_200_000.0
        h = msp.add_hatch(color=i + 1)
        h.set_pattern_fill(name, scale=0.1, angle=i * 17.0)
        h.paths.add_polyline_path(
            [(x, y), (x + 20, y, 0.4), (x + 22, y + 15), (x + 3, y + 18, -0.2)],
            is_closed=True, flags=1)
        h.paths.add_polyline_path([(x + 5, y + 5), (x + 9, y + 5), (x + 7, y + 9)],
                                  is_closed=True, flags=16)
        edges = h.paths.add_edge_path(flags=16)
        edges.add_ellipse((x + 13, y + 9), major_axis=(3, 1), ratio=0.5)
    tilted = msp.add_hatch(color=1, dxfattribs={"extrusion": (0, 0, -1)})
    tilted.set_pattern_fill("ANSI31", scale=0.5)
    tilted.paths.add_polyline_path([(0, 0), (9, 0), (9, 9)], is_closed=True)
    return document


@needs_library
def test_every_dash_is_the_one_ezdxf_draws():
    from ezdxf.render import hatching

    dashes = curves = 0
    for hatch in _hatches().doc.modelspace().query("HATCH"):
        paths = hatching.hatch_boundary_paths(hatch)
        boundary = native.HatchBoundary(paths)
        curves += 4 in boundary.kinds
        for baseline in hatching.pattern_baselines(hatch, jiggle_origin=True):
            expected = [(s.x, s.y, e.x, e.y)
                        for line in hatching.hatch_paths(baseline, paths)
                        for s, e in baseline.pattern_renderer(line.distance).render(
                            line.start, line.end)]
            found, late = native.hatch_dashes(baseline, boundary, 60.0)
            assert not late
            assert found.tolist() == [list(row) for row in expected]
            dashes += len(expected)
    assert dashes > 1000 and curves


@needs_library
def test_a_drawing_with_patterns_is_the_same_without_the_library(monkeypatch):
    document = _hatches()
    fast = _scene(document)
    monkeypatch.setattr(native, "library", lambda: None)
    assert _scene(document) == fast
    assert len(fast[0][0]) and len(fast[0][2])          # dashes, and DOTS' dots


@needs_library
def test_a_family_the_library_declines_is_drawn_by_ezdxf(monkeypatch):
    document = _hatches()
    fast = _scene(document)
    monkeypatch.setattr(native, "hatch_dashes", lambda *a: None)
    assert _scene(document) == fast


@needs_library
def test_time_running_out_stops_a_pattern():
    from ezdxf.render import hatching

    hatch = _hatches().doc.modelspace().query("HATCH").first
    baseline = next(iter(hatching.pattern_baselines(hatch)))
    boundary = native.HatchBoundary(hatching.hatch_boundary_paths(hatch))
    found, late = native.hatch_dashes(baseline, boundary, 0.0)
    assert late and len(found) == 0


@needs_library
def test_odd_numbers_are_left_to_python():
    from ezdxf.math import Vec2
    from ezdxf.render.hatching import HatchBaseLine

    boundary = native.HatchBoundary([])
    boundary.kinds = b"\x02"
    boundary.coords.extend((0.0, 0.0, float("nan"), 5.0))
    line = HatchBaseLine(Vec2(0, 0), Vec2(1, 0), Vec2(0, 1))
    assert native.hatch_dashes(line, boundary, 1.0) is None


def _blocks() -> Document:
    document = Document.new()
    doc = document.doc
    msp = doc.modelspace()
    doc.linetypes.add("RAYAS", [1.0, 0.7, -0.3])
    doc.layers.add("A", color=1)
    doc.layers.add("OCULTA", color=2).off()
    b = doc.blocks.new("PIEZA", base_point=(0.3, 0.7))
    b.add_line((0, 0), (3.1, 0.2), dxfattribs={"layer": "A"})
    b.add_line((1, 1, 5), (2, 1.7, 9), dxfattribs={"color": 0})
    b.add_line((1, 1), (1, 1))                                      # a dot
    b.add_line((0, 0), (9, 9), dxfattribs={"layer": "OCULTA"})
    b.add_line((0, 0), (9, 8), dxfattribs={"invisible": 1})
    b.add_line((0, 0), (9, 7), dxfattribs={"linetype": "RAYAS"})
    b.add_line((0, 0), (5, 7), dxfattribs={"true_color": 0x102030})
    b.add_lwpolyline([(0, 0), (1.1, 0), (1.1, 0), (1.3, 2)], close=True)
    b.add_lwpolyline([(0, 0), (1.1, 0), (0, 0)], close=True)
    b.add_lwpolyline([(4, 4)])
    b.add_lwpolyline([(0, 0), (2, 0, 0, 0, 0.5), (3, 1)])            # an arc
    b.add_lwpolyline([(0, 0), (2, 1)], dxfattribs={"const_width": 0.2})
    b.add_lwpolyline([(0, 0, 0.1, 0.3), (2, 2)])
    b.add_lwpolyline([(0, 0), (2, 5)], dxfattribs={"extrusion": (0, 0, -1)})
    b.add_lwpolyline([(0, 0), (4, 5)], dxfattribs={"elevation": 12.0,
                                                    "linetype": "RAYAS"})
    b.add_circle((1, 1), 0.5)
    b.add_line((0, 5), (3, 5), dxfattribs={"layer": "A"})
    outer = doc.blocks.new("CONJUNTO")
    outer.add_line((0, 0), (0, 4))
    outer.add_blockref("PIEZA", (2, 1), dxfattribs={"rotation": 30, "color": 5})
    for i, look in enumerate((
            {}, {"rotation": 33.0}, {"xscale": -1.0}, {"xscale": 2.0, "yscale": 0.7},
            {"layer": "A", "color": 3}, {"extrusion": (0, 0, -1)}, {"zscale": -1.0})):
        for name in ("PIEZA", "CONJUNTO"):
            msp.add_blockref(name, (500_000.0 + 20 * i, 8_200_000.0), dxfattribs=look)
    return document


def test_a_block_is_the_same_as_when_ezdxf_copies_every_line(monkeypatch):
    document = _blocks()
    taken = []
    for name in ("_line", "_polyline"):
        real = getattr(backend._PlainStrokes, name)

        def spy(self, entity, real=real):
            taken.append(real(self, entity))
            return taken[-1]

        monkeypatch.setattr(backend._PlainStrokes, name, spy)
    fast = _scene(document)
    assert True in taken and False in taken      # both ways were travelled
    monkeypatch.setattr(backend._PlainStrokes, "of", lambda *a: None)
    assert _scene(document) == fast


def test_blocks_record_without_a_failure(caplog):
    """A failed recording falls back to drawing in place: the picture is
    right and only the time is lost, so nothing else would tell."""
    _scene(_blocks())
    assert "not recorded" not in caplog.text


def test_the_longest_share_goes_first(monkeypatch):
    """A long one left for last kept every other worker waiting."""
    from render import parallel

    monkeypatch.delenv("INGECAD_SERIAL_REGEN")
    if not parallel.available():
        pytest.skip("no fork here")
    monkeypatch.setattr(parallel, "workers", lambda: 4)
    monkeypatch.setattr(parallel, "entity_costs", lambda layout: [
        (e.dxf.handle, 1000 if i < 399 else 10**6) for i, e in enumerate(layout)])
    asked = []

    class Pool:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def shutdown(self, *a, **k): pass

        def map(self, work, jobs, **k):
            asked.extend(jobs)
            raise RuntimeError("enough")

    monkeypatch.setattr(parallel, "ProcessPoolExecutor", Pool, raising=False)
    monkeypatch.setattr("concurrent.futures.ProcessPoolExecutor", Pool)
    document = Document.new()
    for i in range(400):
        document.doc.modelspace().add_line((i, 0), (i, 1))
    backend.build_scene(document, "Model")
    assert len(asked) > 1 and sorted(asked) == list(range(len(asked)))
    assert asked[0] == max(asked)               # the heavy one is the last run
