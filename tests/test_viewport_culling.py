# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""A sheet must not redraw the model it does not show.

Measured on a real sheet with ten viewports: rebuilding it cost 4 742 ms, of
which 4 264 ms were the ten viewport passes — every pass the same price,
because nothing cached. Yet each viewport shows between 0.5% and 18% of the
model: **94% of that work was on entities no viewport displays**, processed in
full and then clipped away.

Culling them is exact by construction — what falls outside the rectangle is
what the clipper discards — but only if every doubt resolves towards drawing.
That is what these tests pin: the rectangle carries a margin, a twisted
viewport gets the larger circumscribed rectangle, and anything unmeasurable
is never skipped.
"""
from __future__ import annotations

import sys
from pathlib import Path

import ezdxf
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from render.backend import (VIEWPORT_CULL_MARGIN,  # noqa: E402
                            _viewport_model_rect)


class _Fake:
    """The handful of DXF attributes the rectangle is read from."""

    def __init__(self, **attrs):
        self._attrs = attrs

    def __getattr__(self, name):
        try:
            return self._attrs[name]
        except KeyError as exc:
            raise AttributeError(name) from exc

    def get(self, name, default=None):
        return self._attrs.get(name, default)


def _vp(**attrs):
    base = dict(view_center_point=(0.0, 0.0), view_height=100.0,
                width=200.0, height=100.0)
    base.update(attrs)
    return type("VP", (), {"dxf": _Fake(**base)})()


def test_the_rectangle_is_the_view_plus_a_margin() -> None:
    x0, y0, x1, y1 = _viewport_model_rect(_vp())
    # view is 200 x 100 in model units (aspect 2), centred on the origin
    assert (x1 - x0) == pytest.approx(200.0 * (1 + 2 * VIEWPORT_CULL_MARGIN))
    assert (y1 - y0) == pytest.approx(100.0 * (1 + 2 * VIEWPORT_CULL_MARGIN))
    assert x0 < -100.0 and x1 > 100.0        # strictly bigger than the view


def test_a_twisted_viewport_gets_a_bigger_rectangle() -> None:
    """Circumscribing the rotated view is safe; inscribing it would clip."""
    plain = _viewport_model_rect(_vp())
    turned = _viewport_model_rect(_vp(view_twist_angle=45.0))
    assert (turned[2] - turned[0]) > (plain[2] - plain[0])
    assert (turned[3] - turned[1]) > (plain[3] - plain[1])


def test_anything_unstatable_culls_nothing() -> None:
    assert _viewport_model_rect(_vp(view_height=0.0)) is None
    assert _viewport_model_rect(_vp(view_height=float("inf"))) is None
    assert _viewport_model_rect(_vp(view_height=float("nan"))) is None
    assert _viewport_model_rect(
        _vp(view_center_point=(float("nan"), 0.0))) is None
    assert _viewport_model_rect(type("VP", (), {"dxf": _Fake()})()) is None


def test_a_broken_aspect_falls_back_to_square_not_to_nothing() -> None:
    rect = _viewport_model_rect(_vp(height=0.0))
    assert rect is not None
    assert (rect[2] - rect[0]) == (rect[3] - rect[1])


def test_an_entity_outside_the_view_is_skipped_and_one_inside_is_not() -> None:
    from render.backend import (TolerantFrontend, TolerantRenderContext,
                                VertexBackend, frontend_config)

    doc = ezdxf.new(setup=True)
    msp = doc.modelspace()
    inside = msp.add_line((0, 0), (10, 10))
    outside = msp.add_line((10_000, 10_000), (10_010, 10_010))

    backend = VertexBackend(0.01)
    frontend = TolerantFrontend(TolerantRenderContext(doc), backend,
                                frontend_config(0.01))
    assert frontend._outside_viewport(outside) is False   # no viewport active

    frontend._vp_rect = _viewport_model_rect(_vp())
    assert frontend._outside_viewport(inside) is False
    assert frontend._outside_viewport(outside) is True


def test_an_unmeasurable_entity_is_never_skipped() -> None:
    from render.backend import (TolerantFrontend, TolerantRenderContext,
                                VertexBackend, frontend_config)

    doc = ezdxf.new(setup=True)
    backend = VertexBackend(0.01)
    frontend = TolerantFrontend(TolerantRenderContext(doc), backend,
                                frontend_config(0.01))
    frontend._vp_rect = _viewport_model_rect(_vp())

    class Unmeasurable:
        def __getattr__(self, name):
            raise RuntimeError("no bounding box for you")

    assert frontend._outside_viewport(Unmeasurable()) is False


def test_a_viewport_showing_everything_measures_nothing() -> None:
    """Culling that can skip nothing must not be paid for.

    A one-viewport sheet is exactly this: the rectangle already contains the
    drawing, so measuring every entity to discover that is pure loss.
    """
    from render.backend import _rect_covers_model

    doc = ezdxf.new(setup=True)
    doc.header["$EXTMIN"] = (0, 0, 0)
    doc.header["$EXTMAX"] = (50, 50, 0)
    vp = _vp()
    vp.doc = doc

    assert _rect_covers_model((-1, -1, 100, 100), vp) is True
    assert _rect_covers_model((10, 10, 40, 40), vp) is False   # shows a part
    assert _rect_covers_model((-1, -1, 49, 100), vp) is False  # misses a strip


def test_unknown_extents_keep_the_culling() -> None:
    """Doubt resolves towards culling here: it is never wrong, only slower."""
    from render.backend import _rect_covers_model

    doc = ezdxf.new(setup=True)
    doc.header["$EXTMIN"] = (1e20, 1e20, 0)      # never regenerated
    doc.header["$EXTMAX"] = (-1e20, -1e20, 0)
    vp = _vp()
    vp.doc = doc
    assert _rect_covers_model((-1e30, -1e30, 1e30, 1e30), vp) is False

    orphan = _vp()                               # no document at all
    assert _rect_covers_model((-1, -1, 1, 1), orphan) is False


def test_a_viewport_with_a_view_target_still_shows_the_model():
    """Plaza Yanque's Layout1 (Marco, 2026-09-27): the viewport carries a
    UTM view target and a small view centre RELATIVE to it. Read raw, the
    culling rectangle sat near the origin and cut the whole model away --
    the sheet drew the viewport empty, in v0.6.4 too. The centre is the
    WCS one, as core.layouts.view_centre_wcs computes it."""
    from core.document import Document
    from core import layouts as layout_ops
    from render.backend import _viewport_model_rect, build_scene

    document = Document.new()
    doc = document.doc
    msp = doc.modelspace()
    for i in range(20):
        msp.add_line((720000 + i * 10, 8289800), (720000 + i * 10, 8289900))
    psp = doc.layouts.get("Layout1")
    vp = psp.add_viewport(center=(150, 100), size=(200, 120),
                          view_center_point=(-9.6, -8.3), view_height=300)
    vp.dxf.view_target_point = (720100, 8289850, 0)
    vp.dxf.view_twist_angle = 331.4559528600544
    rect = _viewport_model_rect(vp)
    wx, wy = layout_ops.view_centre_wcs(vp)
    assert rect[0] < wx < rect[2] and rect[1] < wy < rect[3]
    scene = build_scene(document, "Layout1")
    model = {e.dxf.handle for e in msp}
    drawn = sum(n for h, runs in scene.handle_ranges.items() if h in model
                for _kind, _first, n in runs)
    assert drawn > 0, "the sheet drew the viewport empty"


def test_zoom_extents_fits_a_twisted_viewport_too():
    """The fit used the extents' plain box; turned by the twist it is
    wider, and the model spilled out of the frame (a third over, on Plaza
    Yanque's 331° viewport)."""
    from core.commands import History
    from core.document import Document
    from core import layouts as layout_ops

    document = Document.new()
    doc = document.doc
    msp = doc.modelspace()
    msp.add_lwpolyline([(0, 0), (400, 0), (400, 100), (0, 100)], close=True)
    psp = doc.layouts.get("Layout1")
    corners = [(0, 0), (400, 0), (400, 100), (0, 100)]
    for twist in (0.0, 45.0, 331.4559528600544):
        vp = psp.add_viewport(center=(150, 100), size=(200, 120),
                              view_center_point=(0, 0), view_height=50)
        vp.dxf.view_twist_angle = twist
        History(document).execute(layout_ops.viewport_fit_command(document, vp))
        x0, y0, x1, y1 = layout_ops.viewport_rect(vp)
        for x, y in corners:
            px, py = layout_ops.model_to_paper(vp, x, y)
            assert x0 - 1e-6 <= px <= x1 + 1e-6 and y0 - 1e-6 <= py <= y1 + 1e-6, \
                f"twist {twist}: corner {(x, y)} lands at {(px, py)} outside {(x0, y0, x1, y1)}"


def _sheet_of_blocks():
    """A row of blocks, a nested one and a text, seen by two viewports that
    show the two ends of it."""
    from core.document import Document

    document = Document.new()
    doc = document.doc
    leaf = doc.blocks.new("LEAF")
    leaf.add_line((0, 0), (4, 3))
    leaf.add_circle((2, 2), 1)
    tree = doc.blocks.new("TREE")
    tree.add_blockref("LEAF", (1, 1), dxfattribs={"rotation": 30})
    tree.add_lwpolyline([(0, 0), (5, 0, 0.4), (5, 5)], format="xyb")
    msp = doc.modelspace()
    for i in range(60):
        msp.add_blockref("TREE" if i % 2 else "LEAF", (i * 20, 0),
                         dxfattribs={"xscale": 1 + i % 3,
                                     "yscale": 1 + i % 3, "rotation": i * 7})
        msp.add_line((i * 20, 10), (i * 20 + 5, 12))
    msp.add_text("END", height=3).set_placement((1180, 12))
    sheet = doc.layouts.get("Layout1")
    for x, centre in ((60, 20), (200, 1170)):
        sheet.add_viewport(center=(x, 100), size=(100, 80),
                           view_center_point=(centre, 5), view_height=60)
    return document


def _picture(scene) -> tuple:
    return tuple((kind.data.tobytes(), len(kind.ranges)) for kind in
                 (scene.lines, scene.thick, scene.triangles, scene.points))


def test_what_is_out_of_view_is_dropped_before_anything_is_worked_out(
        monkeypatch) -> None:
    """A building plan of 11 000 objects and fourteen viewports: resolving
    colour, layer and linetype of each object fourteen times, to drop nearly
    all, and ezdxf expanding every block to measure it, were 5.4 of the 7.5
    seconds of its sheet."""
    from render import backend

    document = _sheet_of_blocks()
    model = {id(e) for e in document.doc.modelspace()}
    resolved, measured = [], []
    resolve = backend.TolerantRenderContext.resolve_all
    monkeypatch.setattr(
        backend.TolerantRenderContext, "resolve_all",
        lambda self, e: resolved.append(id(e)) or resolve(self, e))
    extents = backend.bbox.extents
    monkeypatch.setattr(
        backend.bbox, "extents",
        lambda es, **k: measured.extend(
            e.dxftype() for e in es) or extents(es, **k))
    culled = _picture(backend.build_scene(document, "Layout1"))
    assert 0 < sum(i in model for i in resolved) < 30     # of 121, twice
    assert not {"INSERT", "LINE"} & set(measured)

    # ... and the picture is the one of drawing it all and clipping
    monkeypatch.setattr(backend, "_viewport_model_rect", lambda vp: None)
    assert _picture(backend.build_scene(document, "Layout1")) == culled


def test_an_annotative_object_out_of_view_is_left_to_the_drawing(
        monkeypatch) -> None:
    """Its size for the viewport's scale may lie where its own box is not."""
    from core import annotative
    from render import backend

    document = _sheet_of_blocks()
    text = document.doc.modelspace().query("TEXT").first
    text.set_placement((600, 12))                         # seen by neither
    monkeypatch.setattr(annotative, "is_annotative", lambda e: e is text)
    resolved = []
    resolve = backend.TolerantRenderContext.resolve_all
    monkeypatch.setattr(
        backend.TolerantRenderContext, "resolve_all",
        lambda self, e: resolved.append(e) or resolve(self, e))
    backend.build_scene(document, "Layout1")
    assert resolved.count(text) == 2                      # one per viewport
