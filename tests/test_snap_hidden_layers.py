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

import pytest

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


# -- blocks: what they draw is on layers of its own ----------------------------

def _block(doc, content, insert="I", name="B", **attribs):
    """A block with a line on layer ``content``, inserted on ``insert``."""
    for layer in ("I", "C", "N"):
        if layer not in doc.doc.layers:
            doc.doc.layers.add(layer)
    block = doc.doc.blocks.new(name)
    block.add_line((0, 0), (4, 0), dxfattribs={"layer": content})
    return doc.doc.modelspace().add_blockref(
        name, (0, 0), dxfattribs={"layer": insert, **attribs})


def _drawn(doc):
    from render.backend import build_scene

    return bool(build_scene(doc).handle_ranges)


@pytest.mark.parametrize("stretch", [{}, {"yscale": 2.0}])
@pytest.mark.parametrize("content", ["C", "0"])
@pytest.mark.parametrize("hidden", ["I", "C"])
@pytest.mark.parametrize("how", ["off", "freeze"])
def test_a_block_snaps_where_it_is_drawn(qapp, how, hidden, content, stretch):
    doc = Document.new()
    _block(doc, content, **stretch)
    engine = SnapEngine(doc)
    assert engine.find((4.01, 0.0), 0.1) is not None
    getattr(doc.doc.layers.get(hidden), how)()
    assert (engine.find((4.01, 0.0), 0.1) is not None) == _drawn(doc)


@pytest.mark.parametrize("stretch", [{}, {"yscale": 2.0}])
@pytest.mark.parametrize("nested_on", ["N", "0"])
@pytest.mark.parametrize("content", ["C", "0"])
@pytest.mark.parametrize("hidden", ["I", "N", "C"])
@pytest.mark.parametrize("how", ["off", "freeze"])
def test_a_block_in_a_block_too(qapp, how, hidden, content, nested_on, stretch):
    doc = Document.new()
    msp = doc.doc.modelspace()
    msp.delete_entity(_block(doc, content))
    outer = doc.doc.blocks.new("OUTER")
    outer.add_blockref("B", (0, 0), dxfattribs={"layer": nested_on, **stretch})
    msp.add_blockref("OUTER", (0, 0), dxfattribs={"layer": "I"})
    engine = SnapEngine(doc)
    getattr(doc.doc.layers.get(hidden), how)()
    assert (engine.find((4.01, 0.0), 0.1) is not None) == _drawn(doc)


def test_an_insert_is_one_object_whatever_its_layers():
    """Moved and erased whole, and its lines do not cross each other."""
    doc = Document.new()
    ref = _block(doc, "C")
    doc.doc.blocks.get("B").add_line((1, -1), (1, 1), dxfattribs={"layer": "N"})
    engine = SnapEngine(doc)
    hit = engine.find((1.01, 0.01), 0.1, kinds=frozenset({"INT"}))
    assert hit is None
    engine.translate_handles([ref.dxf.handle], 10.0, 0.0)
    assert engine.find((14.01, 0.0), 0.1) is not None
    assert engine.find((11.0, 1.01), 0.1) is not None
    assert engine.find((4.01, 0.0), 0.1) is None
    engine.remove_handles([ref.dxf.handle])
    assert not len(engine._segs) and not len(engine._targets)


@pytest.mark.parametrize("in_block", [False, True])
def test_renaming_a_layer_that_is_off_keeps_it_hidden(in_block):
    from core.commands import History
    from core.layers import RenameLayerCommand

    doc = Document.new()
    if in_block:
        _block(doc, "C", insert="0")
    else:
        doc.doc.layers.add("C")
        doc.doc.modelspace().add_line((0, 0), (4, 0), dxfattribs={"layer": "C"})
    engine = SnapEngine(doc)
    assert engine.find((4.01, 0.0), 0.1) is not None
    doc.doc.layers.get("C").off()
    history = History(doc)
    history.execute(RenameLayerCommand("C", "RENAMED"))
    assert engine.find((4.01, 0.0), 0.1) is None
    history.undo()
    assert engine.find((4.01, 0.0), 0.1) is None
    doc.doc.layers.get("C").on()
    assert engine.find((4.01, 0.0), 0.1) is not None


@pytest.mark.parametrize("content", ["C", "0"])
@pytest.mark.parametrize("hidden", ["I", "X|", "C"])
@pytest.mark.parametrize("how", ["off", "freeze"])
def test_an_external_reference_too(qapp, tmp_path, how, hidden, content):
    import ezdxf

    other = ezdxf.new("R2010")
    other.layers.add("C")
    other.modelspace().add_line((0, 0), (4, 0), dxfattribs={"layer": content})
    other.saveas(tmp_path / "x.dxf")
    host = ezdxf.new("R2010")
    for layer in ("I", "C", f"X|{content}"):
        host.layers.add(layer)
    block = host.blocks.new("X")
    block.block.dxf.flags = 4
    block.block.dxf.xref_path = "x.dxf"
    host.modelspace().add_blockref("X", (0, 0), dxfattribs={"layer": "I"})
    host.saveas(tmp_path / "host.dxf")
    doc = Document.load(tmp_path / "host.dxf")
    engine = SnapEngine(doc)
    assert engine.find((4.01, 0.0), 0.1) is not None
    getattr(doc.doc.layers.get(hidden + content if hidden == "X|" else hidden), how)()
    assert (engine.find((4.01, 0.0), 0.1) is not None) == _drawn(doc)
