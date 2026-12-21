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


def _original_clip(clipper, subject):
    poly = clipping.ConcaveClippingPolygon2d(clipper)
    return clipping.ConcaveClippingPolygon2d.clip_polygon._ingecad_original(
        poly, subject)


def test_a_glyph_far_from_the_clip_edge_skips_the_full_pass(monkeypatch):
    """A sheet whose viewport has a polygonal boundary clipped every glyph
    of the model's text against it: 6.7 s of a 7.5 s regen on a cadastral
    plan, though nearly every glyph lay well inside."""
    passes = []
    real = clipping.clip_arbitrary_polygons
    monkeypatch.setattr(clipping, "clip_arbitrary_polygons",
                        lambda c, s: passes.append(1) or real(c, s))
    poly = clipping.ConcaveClippingPolygon2d(CLIPPER)
    inside = Vec2.list([(1, 1), (2, 1), (2, 2), (1, 2)])
    assert [list(p) for p in poly.clip_polygon(inside)] == [inside]
    assert passes == []
    poly.clip_polygon(SUBJECTS[3])               # crosses the edge
    assert passes == [1]


def test_the_shortcut_gives_what_the_full_pass_gives():
    import random

    rnd = random.Random(7)
    star = Vec2.list([(10 + (9 if i % 2 else 4) * __import__("math").cos(i * 0.4488),
                       10 + (9 if i % 2 else 4) * __import__("math").sin(i * 0.4488))
                      for i in range(14)])
    for clipper in (CLIPPER, star):
        poly = clipping.ConcaveClippingPolygon2d(clipper)
        for _ in range(400):
            x, y = rnd.uniform(-3, 21), rnd.uniform(-3, 21)
            r = rnd.choice((0.05, 0.3, 1.0, 4.0))
            n = rnd.randint(3, 7)
            subject = Vec2.list([(x + r * rnd.uniform(-1, 1), y + r * rnd.uniform(-1, 1))
                                 for _ in range(n)])
            if rnd.random() < 0.3:
                subject.append(subject[0])           # closed, as glyphs come
            got = [list(p) for p in poly.clip_polygon(subject)]
            want = [list(p) for p in _original_clip(clipper, subject)]
            assert got == want, (clipper is star, subject)
