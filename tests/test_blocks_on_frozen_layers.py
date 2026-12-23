# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Freezing a layer hides the whole of the blocks inserted on it (#182), and
a layer frozen in one viewport is frozen inside the blocks it shows too."""
from __future__ import annotations

import pytest

from core.document import Document
from formats import pdf_out
from render.backend import build_scene


def _block(document, name, layer, holds=None):
    block = document.doc.blocks.new(name)
    if holds is None:
        block.add_line((0, 0), (5, 5), dxfattribs={"layer": layer})
    else:
        block.add_blockref(holds, (0, 0), dxfattribs={"layer": layer})


def _drawing(case):
    """One block reference that layer F must hide."""
    document = Document.new()
    document.doc.layers.add("F")
    document.doc.layers.add("V")
    msp = document.doc.modelspace()
    attribs = {"layer": "F"}
    if case == "piece on another layer":
        _block(document, "A", "V")
    elif case == "piece on layer 0":
        _block(document, "A", "0")
    elif case == "nested":
        _block(document, "N", "V")
        _block(document, "A", "0", holds="N")
    elif case == "nested on it":
        _block(document, "N", "V")
        _block(document, "A", "F", holds="N")
        attribs = {"layer": "V"}
    elif case == "attribute":
        document.doc.blocks.new("A")
    elif case == "array":
        _block(document, "A", "V")
        attribs.update(column_count=3, column_spacing=9)
    elif case == "piece on it":
        _block(document, "A", "F")
        attribs = {"layer": "V"}
    ref = msp.add_blockref("A", (0, 0), dxfattribs=attribs)
    if case == "attribute":
        ref.add_attrib("T", "R401", (0, 0), dxfattribs={"layer": "V"})
    return document


CASES = ("piece on another layer", "piece on layer 0", "nested",
         "nested on it", "attribute", "array", "piece on it")


def _plotted(document, layout):
    return len(pdf_out.build_graphics_scene(document, layout, ctb="").items())


@pytest.mark.parametrize("case", CASES)
def test_a_frozen_layer_hides_its_blocks(qapp, case):
    document = _drawing(case)
    layer = document.doc.layers.get("F")
    assert build_scene(document).handle_ranges
    assert _plotted(document, "Model")
    layer.freeze()
    assert not build_scene(document).handle_ranges
    assert not _plotted(document, "Model")
    layer.thaw()
    assert build_scene(document).handle_ranges


def test_a_layer_turned_off_leaves_the_pieces_on_other_layers(qapp):
    document = _drawing("piece on another layer")
    document.doc.layers.get("F").off()
    assert build_scene(document).handle_ranges


@pytest.mark.parametrize("case", CASES)
def test_a_viewport_freezes_the_layer_inside_blocks(qapp, case):
    document = _drawing(case)
    sheet = document.doc.layouts.get("Layout1")
    views = [sheet.add_viewport((x, 100), (90, 90), (3, 3), 12)
             for x in (60, 160)]
    for number, view in enumerate(views, 2):
        view.dxf.status = number
    both = _plotted(document, "Layout1")
    views[0].frozen_layers = ["F"]
    assert _plotted(document, "Layout1") == both / 2      # only the other one
    views[1].frozen_layers = ["F"]
    assert _plotted(document, "Layout1") == 0
