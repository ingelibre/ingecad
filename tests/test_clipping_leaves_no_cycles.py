"""A clipped block reference's regen leaves no garbage for the cycle
collector: ezdxf's Greiner-Hormann clip drops a ring of nodes per clipped
primitive, and the collection after a regen of a cadastral plan froze the
window 1.5 s after every undo."""
from __future__ import annotations

import gc

from ezdxf.math import Vec2, clipping

import core.document  # noqa: F401 - applies the ezdxf patches

CLIPPER = Vec2.list([(0, 0), (10, 0), (10, 10), (5, 4), (0, 10)])   # concave
SUBJECTS = [
    Vec2.list([(2, -2), (8, -2), (8, 12), (2, 12)]),     # top bitten by the notch
    Vec2.list([(1, 1), (3, 1), (3, 2), (1, 2)]),         # inside
    Vec2.list([(20, 20), (30, 20), (30, 30)]),           # outside
    Vec2.list([(-5, 5), (15, 5), (15, 6), (-5, 6)]),
]


def _ghost_nodes() -> int:
    gc.collect()
    gc.disable()
    try:
        poly = clipping.ConcaveClippingPolygon2d(CLIPPER)
        for subject in SUBJECTS * 50:
            poly.clip_polygon(subject)
        gc.set_debug(gc.DEBUG_SAVEALL)
        gc.collect()
        return sum(isinstance(o, clipping._Node) for o in gc.garbage)
    finally:
        gc.set_debug(0)
        gc.garbage.clear()
        gc.enable()


def test_a_concave_clip_leaves_no_node_rings_for_the_collector():
    assert _ghost_nodes() == 0


def test_the_clip_gives_the_same_parts_as_before():
    poly = clipping.ConcaveClippingPolygon2d(CLIPPER)
    for subject in SUBJECTS:
        gh_c = clipping.GHPolygon.from_vec2(CLIPPER)
        gh_s = clipping.GHPolygon.from_vec2(subject)
        expected = gh_c.intersection(gh_s)
        got = clipping.clip_arbitrary_polygons(CLIPPER, subject)
        assert [list(p) for p in got] == [list(p) for p in expected]
        poly.clip_polygon(subject)            # the drawing's own path runs
    parts = poly.clip_polygon(SUBJECTS[3])     # the notch cuts the strip
    assert len(parts) == 2
