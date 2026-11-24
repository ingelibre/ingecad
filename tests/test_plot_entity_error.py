# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""An entity that cannot be drawn is left out of the plot, as on screen.

The screen skipped it and drew the rest; the plot raised AttributeError
while skipping it and no PDF came out at all.
"""
from __future__ import annotations

import pytest

from core.document import Document


def _broken_spline(space):
    spline = space.add_spline()
    spline.control_points = [(0, 0), (1, 1)]      # a cubic needs four
    spline.dxf.degree = 3


def _broken_hatch(space):
    edges = space.add_hatch().paths.add_edge_path()
    edges.add_spline(control_points=[(0, 0), (1, 1), (2, 0)], degree=3,
                     knot_values=[0, 1])


def _document(broken, where):
    document = Document.new()
    doc = document.doc
    space = {"model": doc.modelspace, "block": lambda: doc.blocks.new("B"),
             "sheet": lambda: doc.layouts.get("Layout1")}[where]()
    space.add_line((0, 0), (50, 0), dxfattribs={"color": 1})
    broken(space)
    space.add_line((0, 5), (50, 5), dxfattribs={"color": 3})
    if where == "block":
        doc.modelspace().add_blockref("B", (0, 0))
        doc.modelspace().add_xline((0, 4), (1, 0))
    return document


@pytest.mark.parametrize("broken", [_broken_spline, _broken_hatch])
@pytest.mark.parametrize("where", ["model", "block", "sheet"])
def test_the_plot_draws_the_rest(qapp, broken, where):
    from formats import pdf_out

    document = _document(broken, where)
    name = "Layout1" if where == "sheet" else "Model"
    scene = pdf_out.build_graphics_scene(document, name)
    colours = {i.pen().color().name() for i in scene.items() if hasattr(i, "pen")}
    assert {"#ff0000", "#00ff00"} <= colours
    # what comes after is still told apart: the XLINE reaches far past the
    # drawing and is no part of its extents
    rect = pdf_out.scene_extents(scene)
    assert rect.width() == pytest.approx(50, abs=2)


def test_the_pdf_comes_out(qapp, tmp_path):
    from PySide6.QtCore import QSize
    from PySide6.QtPdf import QPdfDocument

    from formats import pdf_out

    path = str(tmp_path / "plot.pdf")
    pdf_out.plot(_document(_broken_spline, "model"),
                 pdf_out.make_pdf_printer(path), layout_name="Model")
    pdf = QPdfDocument()
    pdf.load(path)
    page = pdf.render(0, QSize(600, 424))
    seen = [page.pixelColor(x, y) for x in range(0, 600, 5) for y in range(424)]
    assert any(c.alpha() and c.red() > c.green() + 60 for c in seen)
    assert any(c.alpha() and c.green() > c.red() + 60 for c in seen)
