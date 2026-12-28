# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Object snap leaves out what the user cannot see.

The pick already refuses objects on a layer that is off or frozen
(``ToolController._selectable``, #97), but the snap index walked the whole
space: the cursor jumped to the intersection of two lines on a layer turned
off, and to the end of a line on a frozen one. As in the reference CAD,
objects on a layer that is off or frozen are not snapped to; turning the
layer back on brings them back at once. The layers panel turns a layer on
or off without rebuilding the caches, so the snap decides at query time.
"""
from __future__ import annotations

from core.document import Document
from core.snap import SnapEngine


def _crossing_xlines(doc, layer):
    doc.doc.layers.add(layer)
    msp = doc.doc.modelspace()
    msp.add_xline((0, 0, 0), (1, 0, 0), dxfattribs={"layer": layer})
    msp.add_xline((0, 0, 0), (0, 1, 0), dxfattribs={"layer": layer})


def _hit(doc, at=(0.05, 0.05)):
    return SnapEngine(doc).find(at, 0.5)


def test_construction_lines_on_a_layer_turned_off_do_not_snap():
    doc = Document.new()
    _crossing_xlines(doc, "GUIDES")
    assert _hit(doc).kind == "INT"
    doc.doc.layers.get("GUIDES").off()
    assert _hit(doc) is None


def test_a_frozen_layer_does_not_snap_and_thawing_brings_it_back():
    doc = Document.new()
    doc.doc.layers.add("WALLS")
    doc.doc.modelspace().add_line((0, 0), (4, 0), dxfattribs={"layer": "WALLS"})
    layer = doc.doc.layers.get("WALLS")
    layer.freeze()
    engine = SnapEngine(doc)
    assert engine.find((4.02, 0.01), 0.1) is None
    layer.thaw()                            # no rebuild: as the layers panel does
    hit = engine.find((4.02, 0.01), 0.1)
    assert hit is not None and (hit.x, hit.y) == (4.0, 0.0)


def test_objects_added_on_a_hidden_layer_do_not_snap():
    doc = Document.new()
    doc.doc.modelspace().add_line((10, 10), (12, 10))
    engine = SnapEngine(doc)
    assert engine.find((12.01, 10.0), 0.1) is not None
    doc.doc.layers.add("HIDDEN").off()
    line = doc.doc.modelspace().add_line((0, 0), (2, 0), dxfattribs={"layer": "HIDDEN"})
    engine.add_entities([line])             # the incremental path after a command
    assert engine.find((2.01, 0.0), 0.1) is None


def test_visible_layers_keep_snapping():
    doc = Document.new()
    doc.doc.layers.add("A")
    doc.doc.layers.add("B").off()
    msp = doc.doc.modelspace()
    msp.add_line((0, 0), (2, 0), dxfattribs={"layer": "A"})
    msp.add_line((0, 1), (2, 1), dxfattribs={"layer": "B"})
    engine = SnapEngine(doc)
    assert engine.find((2.01, 0.0), 0.1) is not None
    assert engine.find((2.01, 1.0), 0.1) is None


def test_turning_a_layer_off_and_on_under_a_built_cache():
    doc = Document.new()
    _crossing_xlines(doc, "GUIDES")
    engine = SnapEngine(doc)
    assert engine.find((0.05, 0.05), 0.5).kind == "INT"
    layer = doc.doc.layers.get("GUIDES")
    layer.off()
    assert engine.find((0.05, 0.05), 0.5) is None
    assert engine.line_direction((3.0, 0.01), 0.1) is None
    layer.on()
    assert engine.find((0.05, 0.05), 0.5).kind == "INT"
    assert engine.line_direction((3.0, 0.01), 0.1) == (1.0, 0.0)


def test_an_end_on_a_hidden_layer_is_no_extension_source():
    doc = Document.new()
    doc.doc.layers.add("HIDDEN")
    doc.doc.modelspace().add_line((0, 0), (2, 0), dxfattribs={"layer": "HIDDEN"})
    engine = SnapEngine(doc)
    assert engine.extension_source((2.01, 0.0), 0.1) is not None
    doc.doc.layers.get("HIDDEN").off()
    assert engine.extension_source((2.01, 0.0), 0.1) is None


def test_moving_an_object_to_a_hidden_layer_through_the_incremental_path():
    doc = Document.new()
    doc.doc.layers.add("HIDDEN").off()
    line = doc.doc.modelspace().add_line((0, 0), (2, 0))
    engine = SnapEngine(doc)
    assert engine.find((2.01, 0.0), 0.1) is not None
    line.dxf.layer = "HIDDEN"
    engine.remove_handles([line.dxf.handle])     # how a patched command updates it
    engine.add_entities([line])
    assert engine.find((2.01, 0.0), 0.1) is None
