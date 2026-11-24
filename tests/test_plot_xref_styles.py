# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""An external reference is plotted through the plot's style table.

With monochrome.ctb the host's lines came out black and the xref's in their
own colours, and the layers of the xref that do not plot were plotted.
"""
from __future__ import annotations

import ezdxf
import pytest
from ezdxf import xref as ezxref

from core import plotstyles
from core.document import Document


@pytest.fixture
def styles_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path))   # Windows
    return plotstyles.folder()


def _topo(folder):
    doc = ezdxf.new("R2018")
    doc.layers.add("MUROS", color=1)
    doc.layers.add("AUXILIAR", color=2).dxf.plot = 0
    msp = doc.modelspace()
    msp.add_line((0, 0), (100, 0), dxfattribs={"layer": "MUROS"})
    msp.add_line((0, 10), (100, 10), dxfattribs={"color": 5})
    msp.add_line((0, 20), (100, 20), dxfattribs={"true_color": 0x00FF00})
    msp.add_line((0, 30), (100, 30), dxfattribs={"layer": "AUXILIAR"})
    doc.saveas(folder / "topo.dxf")


def _host(folder, where):
    """The xref placed straight in the model, inside a block of the host's,
    or seen through a viewport."""
    _topo(folder)
    document = Document.new()
    doc = document.doc
    document.path = folder / "host.dxf"
    ezxref.define(doc, "topo", "topo.dxf")
    space = doc.blocks.new("CAJETIN") if where == "block" else doc.modelspace()
    space.add_blockref("topo", (0, 0))
    if where == "block":
        doc.modelspace().add_blockref("CAJETIN", (0, 0))
    if where == "viewport":
        from core.layouts import AddViewportCommand

        AddViewportCommand("Layout1", (20, 20), (220, 120), (50, 15), 100
                           ).do(document)
    return document


def _colours(document, where, ctb):
    from formats import pdf_out

    name = "Layout1" if where == "viewport" else "Model"
    scene = pdf_out.build_graphics_scene(document, name, ctb=ctb)
    return {i.pen().color().name() for i in scene.items() if hasattr(i, "pen")}


@pytest.mark.parametrize("where", ["model", "block", "viewport"])
def test_the_table_reaches_the_xref(qapp, styles_dir, tmp_path, where):
    document = _host(tmp_path, where)
    # none: its own colours -- and not the layer that does not plot
    assert _colours(document, where, "") == {"#ff0000", "#0000ff", "#00ff00"}
    assert _colours(document, where, "monochrome.ctb") == {"#000000"}


def test_the_pdf_is_black(qapp, styles_dir, tmp_path):
    from PySide6.QtCore import QSize
    from PySide6.QtPdf import QPdfDocument

    from formats import pdf_out

    path = str(tmp_path / "plot.pdf")
    pdf_out.plot(_host(tmp_path, "model"), pdf_out.make_pdf_printer(path),
                 layout_name="Model", ctb="monochrome.ctb")
    pdf = QPdfDocument()
    pdf.load(path)
    page = pdf.render(0, QSize(600, 424))
    seen = [c for x in range(0, 600, 5) for y in range(424)
            if (c := page.pixelColor(x, y)).alpha() > 60]
    assert len(seen) > 100
    assert all(c.saturation() < 30 for c in seen)
