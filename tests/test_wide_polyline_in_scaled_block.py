# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""A block scaled in X only keeps the height of what it holds (#145).

A user's block held one polyline 0.5 wide, inserted with X scale 100: the
red strip came out 50 high instead of 0.5, because ezdxf scales a width by
the larger of the two factors. A strip is an area like any other: the map
of the block takes it whole.
"""
from __future__ import annotations

import numpy as np
import pytest

from core.document import Document


def _with_block(draw, **insert):
    document = Document.new()
    draw(document.doc.blocks.new("TIRA"))
    document.doc.modelspace().add_blockref("TIRA", (0, 0), dxfattribs=insert)
    return document


def _filled(document):
    """(x0, y0, x1, y1) and the area of what the canvas fills."""
    from render.backend import build_scene

    scene = build_scene(document, "Model")
    tri = scene.triangles.data["pos"].astype(float).reshape(-1, 3, 2) \
        + np.asarray(scene.origin)[:2]
    x, y = tri[:, :, 0], tri[:, :, 1]
    area = 0.5 * np.abs((x[:, 1] - x[:, 0]) * (y[:, 2] - y[:, 0])
                        - (x[:, 2] - x[:, 0]) * (y[:, 1] - y[:, 0])).sum()
    return (x.min(), y.min(), x.max(), y.max()), area


def _lwpolyline(block):
    block.add_lwpolyline([(0, 0), (1, 0)], dxfattribs={"const_width": 0.5})


def _polyline(block):
    block.add_polyline2d([(0, 0), (1, 0)], dxfattribs={
        "default_start_width": 0.5, "default_end_width": 0.5})


@pytest.mark.parametrize("draw", [_lwpolyline, _polyline])
@pytest.mark.parametrize("plain", ["", "1"])
def test_a_strip_stretched_along_keeps_its_height(monkeypatch, draw, plain):
    monkeypatch.setenv("INGECAD_NO_INSTANCING", plain)
    box, area = _filled(_with_block(draw, xscale=100.0))
    assert box == pytest.approx((0, -0.25, 100, 0.25), abs=1e-4)
    assert area == pytest.approx(50.0, rel=1e-4)


@pytest.mark.parametrize("draw", [_lwpolyline, _polyline])
def test_a_strip_stretched_across_grows_in_height_only(draw):
    box, _area = _filled(_with_block(draw, yscale=100.0))
    assert box == pytest.approx((0, -25, 1, 25), abs=1e-3)


def test_a_uniform_scale_and_a_turned_reference():
    box, _area = _filled(_with_block(_lwpolyline, xscale=10.0, yscale=10.0,
                                     zscale=10.0))
    assert box == pytest.approx((0, -2.5, 10, 2.5), abs=1e-4)
    box, _area = _filled(_with_block(_lwpolyline, xscale=10.0, rotation=90.0))
    assert box == pytest.approx((-0.25, 0, 0.25, 10), abs=1e-4)
    box, _area = _filled(_with_block(_lwpolyline, xscale=-10.0))    # mirrored
    assert box == pytest.approx((-10, -0.25, 0, 0.25), abs=1e-4)


def test_a_frame_takes_each_sides_own_width():
    # closed, so the last side goes back to the first corner; the filled
    # area is the one of the block times what the insert does to areas
    def frame(block):
        block.add_lwpolyline([(0, 0), (10, 0), (10, 10), (0, 10)], close=True,
                             dxfattribs={"const_width": 1.0})

    _box, area = _filled(_with_block(frame, xscale=5.0))
    assert area == pytest.approx(5.0 * (11 ** 2 - 9 ** 2), rel=1e-3)


def test_a_slanted_strip_and_a_tapered_one():
    def slanted(block):
        block.add_lwpolyline([(0, 0), (3, 4)], dxfattribs={"const_width": 0.5})

    _box, area = _filled(_with_block(slanted, xscale=4.0))
    assert area == pytest.approx(4.0 * 5 * 0.5, rel=1e-4)

    def arrow(block):
        block.add_lwpolyline([(0, 0, 1.0, 0.0), (2, 0, 0, 0)], format="xyse")

    box, area = _filled(_with_block(arrow, xscale=20.0))
    assert box == pytest.approx((0, -0.5, 40, 0.5), abs=1e-4)
    assert area == pytest.approx(20.0, rel=1e-4)


def test_a_block_in_a_block_stretched_by_the_outer_one():
    document = Document.new()
    doc = document.doc
    _lwpolyline(doc.blocks.new("DENTRO"))
    doc.blocks.new("FUERA").add_blockref("DENTRO", (0, 0))
    doc.modelspace().add_blockref("FUERA", (0, 0), dxfattribs={"xscale": 30.0})
    box, _area = _filled(document)
    assert box == pytest.approx((0, -0.25, 30, 0.25), abs=1e-4)


def test_the_plot_shows_it_too(qapp):
    from formats import pdf_out

    scene = pdf_out.build_graphics_scene(_with_block(_lwpolyline, xscale=100.0))
    rect = pdf_out.scene_extents(scene)
    # the pen of the outline adds its own fraction of a unit
    assert rect.width() == pytest.approx(100.0, abs=1.5)
    assert rect.height() < 2.0
