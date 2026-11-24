# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The selection rectangle of a text is where the text is drawn.

A user: the rectangle does not match the text. An MTEXT without a column
width got a narrow, tall one (broken at every space), one with a wide column
a rectangle out to the column's edge, and inline heights, fonts and widths
were not known. A mirrored turned text got its rectangle somewhere else, and
an annotative one at another scale its own size.

Measured against the vertices the canvas draws, in the rectangle's frame.
"""
from __future__ import annotations

import numpy as np
import pytest
from ezdxf.enums import TextEntityAlignment as Align

from core.document import Document
from core.select import GeometryIndex

H = 5.0
WORDS = "Agpj MUROS 12"


def _drawn(scene, handle):
    return np.vstack([
        getattr(scene, batch).data["pos"][first:first + n].astype(float)
        + np.asarray(scene.origin)[:2]
        for batch, first, n in scene.handle_ranges[handle]])


def _outline(index, handle):
    """The rectangle's corners, as the highlight draws it."""
    segs, _circles, boxes = index.highlight_of([handle])
    if len(boxes):
        x0, y0, x1, y1 = boxes[0]
        return np.array([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])
    assert len(segs) == 4
    return segs[:, :2]


def _gaps(document, entity):
    """How far the drawn text stays inside each side of its rectangle
    (left, bottom, right, top), in text heights; negative is outside."""
    from render.backend import build_scene

    handle = entity.dxf.handle
    corners = _outline(GeometryIndex(document), handle)
    glyphs = _drawn(build_scene(document, "Model"), handle)
    along = corners[1] - corners[0]
    along /= np.linalg.norm(along)
    axes = np.column_stack((along, (-along[1], along[0])))
    box, text = corners @ axes, glyphs @ axes
    return np.concatenate((text.min(axis=0) - box.min(axis=0),
                           box.max(axis=0) - text.max(axis=0))) / H


def _matches(gaps, side=0.25, high=0.45):
    left, bottom, right, top = gaps
    assert -0.1 < left < side and -0.1 < right < side, gaps
    assert -0.1 < bottom < high and -0.1 < top < high, gaps


def _document():
    document = Document.new()
    document.doc.styles.add("ANGOSTA", font="arial.ttf").dxf.width = 0.6
    return document


@pytest.mark.parametrize("attachment", range(1, 10))
@pytest.mark.parametrize("rotation", [0, 30])
@pytest.mark.parametrize("text, more", [
    (WORDS, {}),                                        # no column width
    (WORDS, {"width": 100.0}),                          # a column far wider
    (WORDS + " largo texto que dobla\\Psegunda", {"width": 40.0}),
    (WORDS, {"style": "ANGOSTA"}),
    ("{\\W2;" + WORDS + "}", {}),
    ("uno dos\\P{\\H15;TRES}\\Pcuatro", {}),
    ("{\\H2.5;" + WORDS + "}", {}),
    ("Agpj {\\S1/2;} MUROS", {}),
], ids=["plain", "wide", "wrapped", "narrow-style", "W", "H-mixed", "H-all",
        "stack"])
def test_an_mtext(attachment, rotation, text, more):
    document = _document()
    mtext = document.doc.modelspace().add_mtext(text, dxfattribs={
        "char_height": H, "insert": (500000, 8200000), "rotation": rotation,
        "attachment_point": attachment, **more})
    # inserted at UTM size on purpose: float32 only in the render
    left, bottom, right, top = _gaps(document, mtext)
    _matches((left, bottom, right, top), side=0.35, high=0.6)


@pytest.mark.parametrize("rotation", [0, 30, 120])
@pytest.mark.parametrize("align", [Align.LEFT, Align.MIDDLE_CENTER,
                                   Align.TOP_RIGHT])
@pytest.mark.parametrize("more", [
    {}, {"width": 0.5}, {"extrusion": (0, 0, -1)},
    {"text_generation_flag": 2}, {"text_generation_flag": 4},
], ids=["plain", "width", "mirrored", "backward", "upside-down"])
def test_a_text(rotation, align, more):
    document = _document()
    text = document.doc.modelspace().add_text(
        WORDS, dxfattribs={"height": H, **more})
    text.set_placement((200, 100), align=align)
    text.dxf.rotation = rotation
    _matches(_gaps(document, text))


@pytest.mark.parametrize("align", [Align.ALIGNED, Align.FIT])
@pytest.mark.parametrize("end", [(60, 0), (40, 30), (-40, 25)])
def test_a_text_between_two_points_lies_along_them(align, end):
    document = _document()
    text = document.doc.modelspace().add_text(WORDS, dxfattribs={"height": H})
    text.set_placement((200, 100), (200 + end[0], 100 + end[1]), align=align)
    # the rectangle runs from point to point, not along the sheet
    corners = _outline(GeometryIndex(document), text.dxf.handle)
    along = corners[1] - corners[0]
    assert np.linalg.norm(along) == pytest.approx(np.hypot(*end), rel=0.05)
    _matches(_gaps(document, text), high=0.9)


@pytest.mark.parametrize("kind", ["TEXT", "MTEXT"])
@pytest.mark.parametrize("rotation", [0, 30])
def test_an_annotative_text_at_another_scale(kind, rotation):
    from core import annotative as A

    document = _document()
    doc = document.doc
    msp = doc.modelspace()
    if kind == "TEXT":
        text = msp.add_text(WORDS, dxfattribs={
            "height": H, "rotation": rotation, "insert": (20, 10)})
    else:
        text = msp.add_mtext(WORDS, dxfattribs={
            "char_height": H, "rotation": rotation, "insert": (20, 10)})
    A.AnnotativePropertyCommand([text], True).do(document)
    scale = A.standard_scale(doc, "1:10")
    A.ObjectScaleCommand([text], "1:10", True).do(document)
    before = _outline(GeometryIndex(document), text.dxf.handle)
    A.set_current_scale(doc, scale)
    after = _outline(GeometryIndex(document), text.dxf.handle)

    def width(corners):
        return np.linalg.norm(corners[1] - corners[0])

    assert width(after) == pytest.approx(10 * width(before), rel=0.02)
    gaps = _gaps(document, text) / 10                 # drawn ten times bigger
    _matches(gaps)


def test_the_index_follows_the_annotation_scale_in_the_window(qapp, clean_settings):
    from core import annotative as A
    from views.main_window import MainWindow

    win = MainWindow()
    try:
        win.show()
        win.new_document()
        doc = win.document.doc
        text = doc.modelspace().add_mtext(WORDS, dxfattribs={
            "char_height": H, "insert": (0, 0)})
        win.tools._execute(A.AnnotativePropertyCommand([text], True))
        scale = A.standard_scale(doc, "1:10")
        win.tools._execute(A.ObjectScaleCommand([text], "1:10", True))
        index = win.tools.index
        inside = (40.0 * H, -0.5 * H)        # on the text at 1:10 only
        assert index.pick(inside, 0.1) is None
        win._on_command_submitted("CANNOSCALE")
        win._on_command_submitted("1:10")
        assert win.tools.index.pick(inside, 0.1) == text.dxf.handle
    finally:
        win.document.dirty = False
        win.close()


def test_a_click_past_the_words_of_a_wide_column_misses():
    document = _document()
    mtext = document.doc.modelspace().add_mtext(WORDS, dxfattribs={
        "char_height": H, "insert": (0, 0), "width": 500.0})
    index = GeometryIndex(document)
    assert index.pick((300.0, -0.5 * H), 0.1) is None
    assert index.pick((4 * H, -0.5 * H), 0.1) == mtext.dxf.handle
